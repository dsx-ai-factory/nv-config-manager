# SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Provider-neutral reconciliation for scheduled configuration backups."""

import asyncio
from collections.abc import Sequence
from datetime import timedelta
from enum import Enum, auto
from time import monotonic
from typing import Final
from uuid import uuid4

from nv_config_manager_dcim import DCIMError
from nv_config_manager_logging import LogCategory, get_logger
from temporalio.api.schedule import v1 as schedule_pb
from temporalio.api.workflowservice.v1 import (
    DeleteScheduleRequest,
    DescribeScheduleRequest,
    UpdateScheduleRequest,
)
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleSpec,
)
from temporalio.common import (
    SearchAttributeKey,
    SearchAttributePair,
    TypedSearchAttributes,
)
from temporalio.service import RPCError, RPCStatusCode

from nv_config_manager_workflows.scheduler_identity import BACKUP_SCHEDULE_PREFIX
from nv_config_manager_workflows.schedulers.runtime import (
    get_builtin_scheduler_runtime,
    get_scheduler_runtime,
)
from nv_config_manager_workflows.search_attributes import (
    EXECUTE_ROLES_SEARCH_ATTRIBUTE,
    FAILED_STAGE_SEARCH_ATTRIBUTE,
    PENDING_APPROVAL_SEARCH_ATTRIBUTE,
    READ_ROLES_SEARCH_ATTRIBUTE,
    USER_SEARCH_ATTRIBUTE,
)
from nv_config_manager_workflows.workflows.backup import (
    BackupInput,
    BackupWorkflow,
    TriggerEnum,
)

SCHEDULER_USER = "nv-config-manager-temporal"
BACKUP_TASK_QUEUE: Final = "default-task-queue"
# RPC failures that a later reconciliation can reasonably expect to clear.
_TRANSIENT_STATUSES: Final = frozenset(
    {
        RPCStatusCode.UNAVAILABLE,
        RPCStatusCode.DEADLINE_EXCEEDED,
        RPCStatusCode.RESOURCE_EXHAUSTED,
        RPCStatusCode.ABORTED,
        RPCStatusCode.INTERNAL,
        RPCStatusCode.UNKNOWN,
    }
)
_CONFLICT_TOKEN_MISMATCH: Final = "mismatched conflict token"
# Temporal listings expose no schedule incarnation. Recheck settled jitter
# periodically so a same-ID replacement is eventually observed without
# describing every schedule every reconciliation.
_CACHE_REVALIDATION_SECONDS: Final = timedelta(hours=1).total_seconds()


class _RealignmentState(Enum):
    """Whether a retained schedule needs another jitter check."""

    PENDING = auto()
    SETTLED = auto()
    GONE = auto()


def _is_transient(error: RPCError) -> bool:
    return error.status in _TRANSIENT_STATUSES


def realigned_schedule(
    schedule: schedule_pb.Schedule,
    jitter: timedelta,
) -> schedule_pb.Schedule | None:
    """Copy ``schedule`` with only its schedule-wide jitter replaced.

    Returns ``None`` when the schedule already has ``jitter``.
    """
    if schedule.spec.jitter.ToTimedelta() == jitter:
        return None
    realigned = schedule_pb.Schedule()
    realigned.CopyFrom(schedule)
    realigned.spec.jitter.FromTimedelta(jitter)
    return realigned


class BackupScheduler:
    """Keep Temporal backup schedules synchronized with the desired device set."""

    scheduler_identity = "builtin.backup"
    # Epoch-aligned and fixed: no scheduler-added phase and no configuration.
    INTERVAL = timedelta(hours=12)
    RECONCILIATION_INTERVAL_SECONDS = timedelta(minutes=10).seconds
    REALIGNMENT_CONCURRENCY = 10
    # Temporal acknowledges an update that a concurrent edit makes it drop, so
    # only a later describe confirms one. Bound retries per incarnation per process.
    MAX_UNCONFIRMED_JITTER_UPDATES = 3

    logger = get_logger(__name__, category=LogCategory.TEMPORAL_WORKFLOW)

    def __init__(self) -> None:
        # Retained schedules needing no further jitter check in this process:
        # confirmed, created with the configured jitter, or deferred at the
        # update cap. Temporal listings expose no incarnation, so settled
        # entries expire and are checked periodically.
        self._jitter_recheck_after: dict[str, float] = {}
        # Update requests sent per schedule whose jitter is not yet confirmed.
        self._jitter_update_attempts: dict[str, int] = {}
        # Creation time for the incarnation using that budget, when available.
        self._jitter_update_creation_times: dict[str, tuple[int, int]] = {}

    async def temporal_client(self) -> Client:
        """Connect a new Temporal client through the service host."""
        return await get_scheduler_runtime().temporal_client()

    async def devices_to_schedule(self) -> set[str]:
        """Retrieve the set of desired scheduled devices."""
        return await get_builtin_scheduler_runtime().desired_backup_devices()

    @staticmethod
    def schedule_id(device_uuid: str) -> str:
        """Return the reserved schedule ID for one device."""
        return f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}"

    async def scheduled_devices(self, temporal_client: Client) -> set[str]:
        """Retrieve devices with schedules in the built-in scheduler's reserved prefix."""
        devices: set[str] = set()
        async for schedule in await temporal_client.list_schedules():
            if schedule.id.startswith(BACKUP_SCHEDULE_PREFIX):
                devices.add(schedule.id.removeprefix(BACKUP_SCHEDULE_PREFIX))
        return devices

    async def schedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> bool:
        """Create the unchanged scheduled Backup workflow action for one device.

        Returns whether this call created the schedule.
        """
        self.logger.info("Scheduling backups for %s", device_uuid)
        workflow_roles = get_scheduler_runtime().workflow_roles(BackupWorkflow.__name__)
        if workflow_roles is None:
            self.logger.error("No RBAC configuration found for %s", BackupWorkflow.__name__)
            return False

        typed_search_attributes = TypedSearchAttributes(
            (
                SearchAttributePair(
                    SearchAttributeKey.for_keyword(USER_SEARCH_ATTRIBUTE),
                    SCHEDULER_USER,
                ),
                SearchAttributePair[Sequence[str]](
                    SearchAttributeKey.for_keyword_list(READ_ROLES_SEARCH_ATTRIBUTE),
                    sorted(workflow_roles.read_roles),
                ),
                SearchAttributePair[Sequence[str]](
                    SearchAttributeKey.for_keyword_list(EXECUTE_ROLES_SEARCH_ATTRIBUTE),
                    sorted(workflow_roles.execute_roles),
                ),
                SearchAttributePair[bool](
                    SearchAttributeKey.for_bool(PENDING_APPROVAL_SEARCH_ATTRIBUTE),
                    False,
                ),
                SearchAttributePair[bool](
                    SearchAttributeKey.for_bool(FAILED_STAGE_SEARCH_ATTRIBUTE),
                    False,
                ),
            )
        )

        schedule_id = self.schedule_id(device_uuid)
        schedule = Schedule(
            action=ScheduleActionStartWorkflow(
                BackupWorkflow.run,
                BackupInput(
                    device_id=device_uuid,
                    trigger=TriggerEnum.SCHEDULED,
                    user=SCHEDULER_USER,
                    user_domain=None,
                    workflow_id=None,
                    intended_config_commit_id=None,
                ),
                id=str(uuid4()),
                task_queue=BACKUP_TASK_QUEUE,
                execution_timeout=timedelta(minutes=30),
                typed_search_attributes=typed_search_attributes,
            ),
            spec=ScheduleSpec(
                intervals=[ScheduleIntervalSpec(every=self.INTERVAL)],
                jitter=get_builtin_scheduler_runtime().backup_schedule_jitter,
            ),
        )
        try:
            await temporal_client.create_schedule(schedule_id, schedule)
        except ScheduleAlreadyRunningError:
            # Created after the inventory, or not yet visible to the listing.
            # Never overwrite it; the next inventory manages the reserved ID.
            self.logger.warning(
                "Schedule %s already exists but was not listed; "
                "leaving it unchanged until the next pass inventories it.",
                schedule_id,
            )
            return False
        self._forget_schedule(schedule_id)
        return True

    async def unschedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> None:
        """Delete one device's schedule from the reserved backup prefix."""
        schedule_id = self.schedule_id(device_uuid)
        self.logger.info("Removing backup schedule for %s", device_uuid)
        try:
            await temporal_client.workflow_service.delete_schedule(
                DeleteScheduleRequest(
                    namespace=temporal_client.namespace,
                    schedule_id=schedule_id,
                    identity=temporal_client.identity,
                ),
                retry=False,
            )
        except RPCError as error:
            if error.status == RPCStatusCode.NOT_FOUND:
                self._forget_schedule(schedule_id)
                return
            if _is_transient(error):
                self.logger.warning(
                    "Transient failure deleting schedule %s; will retry on a later pass: %s",
                    schedule_id,
                    error,
                )
                return
            raise
        self._forget_schedule(schedule_id)

    def _forget_schedule(self, schedule_id: str) -> None:
        """Drop per-process state for a schedule that no longer exists."""
        self._jitter_recheck_after.pop(schedule_id, None)
        self._jitter_update_attempts.pop(schedule_id, None)
        self._jitter_update_creation_times.pop(schedule_id, None)

    async def realign_schedules(
        self,
        temporal_client: Client,
        retained_ids: frozenset[str],
    ) -> None:
        """Bring retained reserved-prefix schedules to the configured jitter.

        Every retained schedule not yet settled in this process is checked, so
        one that becomes retained later is still aligned. A schedule that stops
        being retained loses its settled state and stops receiving jitter
        updates until it is retained again. The first non-transient update
        failure is raised after every other check finishes.
        """
        jitter = get_builtin_scheduler_runtime().backup_schedule_jitter
        now = monotonic()
        self._jitter_recheck_after = {
            schedule_id: deadline
            for schedule_id, deadline in self._jitter_recheck_after.items()
            if schedule_id in retained_ids
        }
        schedule_ids = sorted(
            schedule_id
            for schedule_id in retained_ids
            if self._jitter_recheck_after.get(schedule_id, 0) <= now
        )
        semaphore = asyncio.Semaphore(self.REALIGNMENT_CONCURRENCY)

        async def realign(schedule_id: str) -> tuple[_RealignmentState, int]:
            async with semaphore:
                return await self._realign_schedule(
                    temporal_client,
                    schedule_id,
                    jitter,
                    self._jitter_update_attempts.get(schedule_id, 0),
                )

        results = await asyncio.gather(
            *(realign(schedule_id) for schedule_id in schedule_ids),
            return_exceptions=True,
        )
        failure: BaseException | None = None
        for schedule_id, result in zip(schedule_ids, results, strict=True):
            if isinstance(result, BaseException):
                failure = failure or result
                self._jitter_update_attempts[schedule_id] = (
                    self._jitter_update_attempts.get(schedule_id, 0) + 1
                )
                continue
            state, attempts = result
            if state is _RealignmentState.SETTLED:
                self._jitter_recheck_after[schedule_id] = monotonic() + _CACHE_REVALIDATION_SECONDS
            elif state is _RealignmentState.GONE:
                self._forget_schedule(schedule_id)
                continue
            if attempts:
                self._jitter_update_attempts[schedule_id] = attempts
            else:
                self._jitter_update_attempts.pop(schedule_id, None)
                self._jitter_update_creation_times.pop(schedule_id, None)
        if failure is not None:
            raise failure

    async def _realign_schedule(
        self,
        temporal_client: Client,
        schedule_id: str,
        jitter: timedelta,
        sent: int,
    ) -> tuple[_RealignmentState, int]:
        """Check one reserved schedule's jitter and update it if different.

        Returns its realignment state and the update requests to remember for
        it, which survive only while its jitter is unconfirmed.
        """
        try:
            # Read the protobuf without the SDK's typed action or metadata decoding.
            latest = await temporal_client.workflow_service.describe_schedule(
                DescribeScheduleRequest(
                    namespace=temporal_client.namespace, schedule_id=schedule_id
                ),
                retry=True,
            )
            if not latest.HasField("schedule"):
                raise ValueError("DescribeSchedule response is missing its schedule")
        except RPCError as error:
            if error.status == RPCStatusCode.NOT_FOUND:
                self.logger.info(
                    "Backup schedule %s is gone; no jitter update needed.", schedule_id
                )
                return _RealignmentState.GONE, 0
            self.logger.info(
                "Backup schedule %s could not be read; checking its jitter again on a later pass.",
                schedule_id,
            )
            return _RealignmentState.PENDING, sent
        except Exception:
            self.logger.info(
                "Backup schedule %s could not be read; checking its jitter again on a later pass.",
                schedule_id,
            )
            return _RealignmentState.PENDING, sent

        if latest.info.HasField("create_time"):
            created = latest.info.create_time
            # Preserve nanoseconds; datetime truncates to microseconds.
            creation_time = (created.seconds, created.nanos)
            previous_creation_time = self._jitter_update_creation_times.get(schedule_id)
            if previous_creation_time is not None and previous_creation_time != creation_time:
                self._forget_schedule(schedule_id)
                sent = 0
            self._jitter_update_creation_times[schedule_id] = creation_time

        realigned = realigned_schedule(latest.schedule, jitter)
        if realigned is None:
            if sent:
                self.logger.info("Jitter of backup schedule %s is confirmed.", schedule_id)
            return _RealignmentState.SETTLED, 0
        if sent >= self.MAX_UNCONFIRMED_JITTER_UPDATES:
            self.logger.warning(
                "Schedule %s still has jitter %s after %s update requests; "
                "deferring its jitter update until the scheduler restarts.",
                schedule_id,
                latest.schedule.spec.jitter.ToTimedelta(),
                sent,
            )
            return _RealignmentState.SETTLED, sent

        self.logger.info(
            "Updating jitter of backup schedule %s from %s to %s",
            schedule_id,
            latest.schedule.spec.jitter.ToTimedelta(),
            jitter,
        )
        try:
            # The token guards edits within an incarnation, but a workflow-backed
            # replacement under the same ID can reuse it and accept this stale body.
            await temporal_client.workflow_service.update_schedule(
                UpdateScheduleRequest(
                    namespace=temporal_client.namespace,
                    schedule_id=schedule_id,
                    schedule=realigned,
                    conflict_token=latest.conflict_token,
                    identity=temporal_client.identity,
                    request_id=str(uuid4()),
                ),
                retry=False,
            )
        except RPCError as error:
            if error.status == RPCStatusCode.NOT_FOUND:
                return _RealignmentState.GONE, 0
            if (
                error.status == RPCStatusCode.FAILED_PRECONDITION
                and error.message == _CONFLICT_TOKEN_MISMATCH
            ):
                self.logger.warning(
                    "Conflict token changed while updating schedule %s; "
                    "will retry from a fresh description.",
                    schedule_id,
                )
                return _RealignmentState.PENDING, sent + 1
            if _is_transient(error):
                self.logger.warning(
                    "Transient failure updating schedule %s; will retry on a later pass: %s",
                    schedule_id,
                    error,
                )
                return _RealignmentState.PENDING, sent + 1
            raise
        return _RealignmentState.PENDING, sent + 1

    async def reconcile_schedules(self) -> None:
        """Reconcile scheduled device backups against the desired device set."""
        temporal_client = await self.temporal_client()
        desired_devices = await self.devices_to_schedule()
        scheduled_devices = await self.scheduled_devices(temporal_client)

        schedules_to_add = desired_devices - scheduled_devices
        schedules_to_remove = scheduled_devices - desired_devices
        retained_ids = frozenset(
            self.schedule_id(device) for device in scheduled_devices & desired_devices
        )
        self.logger.info("Scheduling %s new device backups.", len(schedules_to_add))
        self.logger.info("Removing schedule for %s device backups.", len(schedules_to_remove))

        created_ids: set[str] = set()
        for device in schedules_to_add:
            if await self.schedule_device(device, temporal_client):
                created_ids.add(self.schedule_id(device))

        for device in schedules_to_remove:
            await self.unschedule_device(device, temporal_client)

        await self.realign_schedules(temporal_client, retained_ids)
        # Created with the configured jitter, so no check is needed once retained.
        deadline = monotonic() + _CACHE_REVALIDATION_SECONDS
        self._jitter_recheck_after.update((schedule_id, deadline) for schedule_id in created_ids)

        self.logger.info("Backup scheduling updates complete.")

    async def run(self) -> None:
        """Reconcile forever while allowing task cancellation to propagate."""
        # Report missing startup configuration before the first reconciliation.
        runtime = get_scheduler_runtime()
        get_builtin_scheduler_runtime()
        while True:
            try:
                await self.reconcile_schedules()
            except DCIMError:
                self.logger.exception(
                    "Error querying desired backup devices from the configured DCIM, "
                    "leaving schedules unchanged."
                )
            await runtime.sleep(self.RECONCILIATION_INTERVAL_SECONDS)


__all__ = [
    "SCHEDULER_USER",
    "BackupScheduler",
    "realigned_schedule",
]
