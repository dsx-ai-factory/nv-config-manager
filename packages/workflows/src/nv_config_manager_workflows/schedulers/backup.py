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

from collections.abc import Sequence
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from nv_config_manager_dcim import DCIMError
from nv_config_manager_logging import LogCategory, get_logger
from temporalio.api.workflowservice.v1 import DescribeScheduleRequest, UpdateScheduleRequest
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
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
    BACKUP_INTERVAL_MINUTES,
    BACKUP_WINDOW_TAIL_MINUTES,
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


def _backup_spec(device_id: str) -> ScheduleSpec:
    window = get_builtin_scheduler_runtime().backup_jitter_window_minutes
    max_offset_seconds = (window - BACKUP_WINDOW_TAIL_MINUTES) * 60
    # Stable across processes, unlike Python's hash(). Include both endpoints.
    device_hash = int.from_bytes(sha256(device_id.encode("utf-8")).digest(), "big")
    offset = timedelta(seconds=device_hash % (max_offset_seconds + 1))
    return ScheduleSpec(
        intervals=[
            ScheduleIntervalSpec(every=timedelta(minutes=BACKUP_INTERVAL_MINUTES), offset=offset)
        ],
    )


def _matches_backup_timing(current: ScheduleSpec, desired: ScheduleSpec) -> bool:
    if (
        current.jitter
        or current.calendars
        or current.cron_expressions
        or current.skip
        or current.start_at is not None
        or current.end_at is not None
        or len(current.intervals) != 1
    ):
        return False
    (current_interval,) = current.intervals
    (desired_interval,) = desired.intervals
    # Temporal may omit the phase field for a zero offset.
    return current_interval.every == desired_interval.every and (
        (current_interval.offset or timedelta()) == (desired_interval.offset or timedelta())
    )


class BackupScheduler:
    """Keep Temporal backup schedules synchronized with the desired device set."""

    scheduler_identity = "builtin.backup"
    RECONCILIATION_INTERVAL_SECONDS = timedelta(minutes=10).seconds

    logger = get_logger(__name__, category=LogCategory.TEMPORAL_WORKFLOW)

    async def temporal_client(self) -> Client:
        """Connect a new Temporal client through the service host."""
        return await get_scheduler_runtime().temporal_client()

    async def devices_to_schedule(self) -> set[str]:
        """Retrieve the set of desired scheduled devices."""
        return await get_builtin_scheduler_runtime().desired_backup_devices()

    async def scheduled_devices(self, temporal_client: Client) -> dict[str, ScheduleSpec | None]:
        """Retrieve currently scheduled devices and their specs, when listed."""
        devices: dict[str, ScheduleSpec | None] = {}
        async for schedule in await temporal_client.list_schedules():
            # Registry validation reserves the backup prefix for plugin names,
            # so no plugin ``<identity>:<key>`` schedule ID can start with it.
            if schedule.id.startswith(BACKUP_SCHEDULE_PREFIX):
                device_id = schedule.id.removeprefix(BACKUP_SCHEDULE_PREFIX)
                devices[device_id] = schedule.schedule.spec if schedule.schedule else None
        return devices

    async def schedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> None:
        """Create the unchanged scheduled Backup workflow action for one device."""
        self.logger.info("Scheduling backups for %s", device_uuid)
        workflow_roles = get_scheduler_runtime().workflow_roles(BackupWorkflow.__name__)
        if workflow_roles is None:
            self.logger.error("No RBAC configuration found for %s", BackupWorkflow.__name__)
            return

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

        await temporal_client.create_schedule(
            f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}",
            Schedule(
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
                    task_queue="default-task-queue",
                    execution_timeout=timedelta(minutes=30),
                    typed_search_attributes=typed_search_attributes,
                ),
                spec=_backup_spec(device_uuid),
            ),
        )

    async def _update_device_timing(
        self, device_id: str, temporal_client: Client, desired: ScheduleSpec
    ) -> None:
        schedule_id = f"{BACKUP_SCHEDULE_PREFIX}{device_id}"
        service = temporal_client.workflow_service
        namespace = temporal_client.namespace
        try:
            current = await service.describe_schedule(
                DescribeScheduleRequest(namespace=namespace, schedule_id=schedule_id), retry=True
            )
            if _matches_backup_timing(ScheduleSpec._from_proto(current.schedule.spec), desired):
                return
            if not current.conflict_token:
                self.logger.warning(
                    "Cannot safely update %s without a Temporal conflict token", schedule_id
                )
                return

            # The SDK's handle.update() sends an unconditional full replacement.
            # Carry the token and edit the described spec in place so unrelated
            # schedule data stays intact and concurrent pauses invalidate the write.
            spec = current.schedule.spec
            spec.ClearField("jitter")
            spec.ClearField("cron_string")
            spec.ClearField("calendar")
            spec.ClearField("structured_calendar")
            spec.ClearField("exclude_calendar")
            spec.ClearField("exclude_structured_calendar")
            spec.ClearField("start_time")
            spec.ClearField("end_time")
            spec.ClearField("interval")
            spec.interval.extend(desired._to_proto().interval)
            await service.update_schedule(
                UpdateScheduleRequest(
                    namespace=namespace,
                    schedule_id=schedule_id,
                    schedule=current.schedule,
                    conflict_token=current.conflict_token,
                    identity=temporal_client.identity,
                    request_id=str(uuid4()),
                ),
                retry=True,
            )
        except RPCError as error:
            if error.status == RPCStatusCode.NOT_FOUND:
                # The schedule disappeared after listing. Reconcile from scratch next pass.
                return
            if error.status == RPCStatusCode.FAILED_PRECONDITION:
                self.logger.warning(
                    "Deferring timing update for %s: %s", schedule_id, error.status.name
                )
                return
            # An error on one schedule should not block the rest of the fleet.
            self.logger.error(
                "Failed to update backup timing for %s (%s): %s; will retry on reconciliation",
                schedule_id,
                error.status.name,
                error,
            )
        # Workflow-backed Temporal may acknowledge the update before rejecting a
        # stale token; the next reconciliation checks the resulting spec again.

    async def unschedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> None:
        """Delete the scheduler-owned backup schedule for one device."""
        self.logger.info("Removing backup schedule for %s", device_uuid)
        handle = temporal_client.get_schedule_handle(f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}")
        await handle.delete()

    async def reconcile_schedules(self) -> None:
        """Reconcile scheduled device backups against the desired device set."""
        temporal_client = await self.temporal_client()
        desired_devices = await self.devices_to_schedule()
        scheduled_devices = await self.scheduled_devices(temporal_client)

        schedules_to_add = desired_devices - scheduled_devices.keys()
        schedules_to_remove = scheduled_devices.keys() - desired_devices
        self.logger.info("Scheduling %s new device backups.", len(schedules_to_add))
        self.logger.info("Removing schedule for %s device backups.", len(schedules_to_remove))

        for device in schedules_to_add:
            await self.schedule_device(device, temporal_client)

        for device in schedules_to_remove:
            await self.unschedule_device(device, temporal_client)

        for device in desired_devices & scheduled_devices.keys():
            current = scheduled_devices[device]
            desired = _backup_spec(device)
            if current is None or not _matches_backup_timing(current, desired):
                await self._update_device_timing(device, temporal_client, desired)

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


__all__ = ["BackupScheduler", "SCHEDULER_USER"]
