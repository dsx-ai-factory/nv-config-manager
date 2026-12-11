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
import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from enum import Enum, auto
from uuid import uuid4

from google.protobuf.duration_pb2 import Duration
from nv_config_manager_dcim import DCIMError
from nv_config_manager_logging import LogCategory, get_logger
from temporalio.api.schedule import v1 as schedule_pb
from temporalio.api.workflowservice import v1 as workflowservice_pb
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleDescription,
    ScheduleIntervalSpec,
    ScheduleSpec,
)
from temporalio.common import (
    SearchAttributeKey,
    SearchAttributePair,
    TypedSearchAttributes,
)
from temporalio.converter import decode_typed_search_attributes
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
SCHEDULER_MEMO_KEY = "nv_config_manager_scheduler"
_MISSING_OWNER = object()
_TRANSIENT_RPC_STATUSES = frozenset(
    {
        RPCStatusCode.UNAVAILABLE,
        RPCStatusCode.DEADLINE_EXCEEDED,
        RPCStatusCode.RESOURCE_EXHAUSTED,
    }
)


class _Realignment(Enum):
    ALIGNED = auto()
    UPDATE_SENT = auto()
    DIFFERS = auto()
    OWNERSHIP_LOST = auto()
    RETRY = auto()
    DROPPED = auto()


class _Ownership(Enum):
    MANAGED_MARKED = auto()
    MANAGED_LEGACY = auto()
    OCCUPIED = auto()
    UNCLASSIFIED = auto()

    @property
    def is_managed(self) -> bool:
        """Return whether the scheduler may mutate a schedule with this ownership."""
        return self in (_Ownership.MANAGED_MARKED, _Ownership.MANAGED_LEGACY)


@dataclass(frozen=True, slots=True)
class ScheduleInventory:
    """Reserved backup device IDs classified by scheduler ownership.

    ``occupied_ids`` blocks creation and mutation. ``unclassified_ids`` is the subset
    whose owner could not be determined this cycle (transient or permanent describe
    failures, undecodable memos), as opposed to schedules known not to be owned.
    """

    managed_ids: set[str]
    occupied_ids: set[str]
    unclassified_ids: set[str] = field(default_factory=set)


def _duration(value: timedelta) -> Duration:
    duration = Duration()
    duration.FromTimedelta(value)
    return duration


class BackupScheduler:
    """Keep Temporal backup schedules synchronized with the desired device set."""

    scheduler_identity = "builtin.backup"
    INTERVAL = timedelta(hours=12)
    JITTER = timedelta(hours=1)
    EXECUTION_TIMEOUT = timedelta(minutes=30)
    RECONCILIATION_INTERVAL_SECONDS = timedelta(minutes=10).seconds
    REALIGNMENT_CONCURRENCY = 10
    MAX_REALIGNMENT_UPDATES = 3

    logger = get_logger(__name__, category=LogCategory.TEMPORAL_WORKFLOW)

    def __init__(self) -> None:
        # None until the first successful reconciliation, then the devices to check again.
        self._pending_realignment: set[str] | None = None
        self._realignment_updates: dict[str, int] = {}
        self._legacy_managed_ids: set[str] = set()
        self._known_kept_devices: set[str] = set()

    @classmethod
    def spec_for(cls, device_uuid: str, *, distribute: bool) -> ScheduleSpec:
        """Return the device's backup cadence in the selected distribution mode.

        The managed interval leaves room for the full jitter and the Temporal workflow
        execution timeout, so an on-time interval-driven backup workflow execution is
        bounded inside its 12-hour UTC window. That timeout bounds the workflow, not
        synchronous device reads: an activity can keep running after the workflow closes
        until its own activity or device timeout.
        """
        offset = timedelta()
        if distribute:
            offset_range = cls.INTERVAL - cls.JITTER - cls.EXECUTION_TIMEOUT
            # hashlib, not hash(): the offset must be identical in every process.
            digest = hashlib.sha256(device_uuid.encode()).digest()
            offset = timedelta(
                seconds=int.from_bytes(digest[:8], "big") % int(offset_range.total_seconds())
            )
        return ScheduleSpec(
            # Temporal omits a zero offset, so describing the schedule returns None.
            intervals=[ScheduleIntervalSpec(every=cls.INTERVAL, offset=offset or None)],
            jitter=cls.JITTER,
        )

    async def temporal_client(self) -> Client:
        """Connect a new Temporal client through the service host."""
        return await get_scheduler_runtime().temporal_client()

    async def devices_to_schedule(self) -> set[str]:
        """Retrieve the set of desired scheduled devices."""
        return await get_builtin_scheduler_runtime().desired_backup_devices()

    @classmethod
    def _legacy_action_is_managed(cls, schedule: schedule_pb.Schedule) -> bool:
        """Return whether an unmarked schedule has the exact legacy backup action."""
        if not schedule.action.HasField("start_workflow"):
            return False
        start_workflow = schedule.action.start_workflow
        if (
            start_workflow.workflow_type.name != BackupWorkflow.__name__
            or start_workflow.task_queue.name != "default-task-queue"
        ):
            return False
        typed_search_attributes = decode_typed_search_attributes(start_workflow.search_attributes)
        return any(
            pair.key.name == USER_SEARCH_ATTRIBUTE and pair.value == SCHEDULER_USER
            for pair in typed_search_attributes
        )

    async def _description_ownership(
        self,
        description: ScheduleDescription,
    ) -> _Ownership:
        try:
            owner = await description.memo_value(SCHEDULER_MEMO_KEY, _MISSING_OWNER)
        except Exception:  # noqa: BLE001 - unknown codecs must fail closed
            return _Ownership.UNCLASSIFIED
        if owner is not _MISSING_OWNER:
            if owner == self.scheduler_identity:
                return _Ownership.MANAGED_MARKED
            return _Ownership.OCCUPIED
        if self._legacy_action_is_managed(description.raw_description.schedule):
            return _Ownership.MANAGED_LEGACY
        return _Ownership.OCCUPIED

    def _log_mutation_skipped(self, schedule_id: str, ownership: _Ownership) -> None:
        """Explain why an unmanaged schedule is left unchanged.

        Only a confirmed non-managed owner is reported as no longer scheduler-owned;
        an ownership marker that could not be decoded is reported as unclassified.
        """
        if ownership is _Ownership.UNCLASSIFIED:
            self.logger.warning(
                "Backup schedule %s ownership could not be classified; leaving it unchanged.",
                schedule_id,
            )
        else:
            self.logger.warning(
                "Backup schedule %s is no longer scheduler-owned; leaving it unchanged.",
                schedule_id,
            )

    async def schedule_inventory(self, temporal_client: Client) -> ScheduleInventory:
        """Classify reserved backup IDs as scheduler-managed or occupied.

        An ID whose owner cannot be determined fails closed: it is occupied, and
        also reported as unclassified so it is not described as user-owned.
        """
        managed_ids: set[str] = set()
        occupied_ids: set[str] = set()
        unclassified_ids: set[str] = set()
        legacy_ids: set[str] = set()
        async for schedule in await temporal_client.list_schedules():
            if not schedule.id.startswith(BACKUP_SCHEDULE_PREFIX):
                continue
            try:
                owner = await schedule.memo_value(SCHEDULER_MEMO_KEY, _MISSING_OWNER)
            except Exception:  # noqa: BLE001 - unknown codecs must fail closed
                occupied_ids.add(schedule.id)
                unclassified_ids.add(schedule.id)
                continue
            if owner is not _MISSING_OWNER:
                if owner == self.scheduler_identity:
                    managed_ids.add(schedule.id)
                else:
                    occupied_ids.add(schedule.id)
                continue
            if schedule.id in self._legacy_managed_ids:
                managed_ids.add(schedule.id)
                legacy_ids.add(schedule.id)
                continue
            try:
                description = await temporal_client.get_schedule_handle(schedule.id).describe()
            except RPCError as error:
                if error.status is RPCStatusCode.NOT_FOUND:
                    self.logger.info(
                        "Backup schedule %s disappeared during ownership inventory.",
                        schedule.id,
                    )
                    continue
                if error.status in _TRANSIENT_RPC_STATUSES:
                    self.logger.warning(
                        "Temporal error describing backup schedule %s during ownership "
                        "inventory; leaving it unchanged this cycle: %s",
                        schedule.id,
                        error,
                    )
                else:
                    self.logger.exception(
                        "Failed to describe backup schedule %s during ownership inventory; "
                        "leaving it unchanged this cycle",
                        schedule.id,
                    )
                occupied_ids.add(schedule.id)
                unclassified_ids.add(schedule.id)
                continue
            ownership = await self._description_ownership(description)
            if ownership is _Ownership.MANAGED_LEGACY:
                managed_ids.add(schedule.id)
                legacy_ids.add(schedule.id)
            elif ownership is _Ownership.MANAGED_MARKED:
                managed_ids.add(schedule.id)
            else:
                occupied_ids.add(schedule.id)
                if ownership is _Ownership.UNCLASSIFIED:
                    unclassified_ids.add(schedule.id)
        # Keep only adoptions confirmed in this listing, so deleted, marked,
        # replaced, or unclassifiable IDs lose their cached legacy classification.
        self._legacy_managed_ids = legacy_ids
        return ScheduleInventory(
            managed_ids=managed_ids,
            occupied_ids=occupied_ids,
            unclassified_ids=unclassified_ids,
        )

    async def scheduled_devices(self, temporal_client: Client) -> set[str]:
        """Return managed devices for compatibility with older scheduler callers."""
        return {
            schedule_id.removeprefix(BACKUP_SCHEDULE_PREFIX)
            for schedule_id in (await self.schedule_inventory(temporal_client)).managed_ids
        }

    async def schedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> bool:
        """Create the unchanged scheduled Backup workflow action for one device."""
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
                    execution_timeout=self.EXECUTION_TIMEOUT,
                    typed_search_attributes=typed_search_attributes,
                ),
                spec=self.spec_for(
                    device_uuid,
                    distribute=get_builtin_scheduler_runtime().distribute_backup_schedules,
                ),
            ),
            memo={SCHEDULER_MEMO_KEY: self.scheduler_identity},
        )
        return True

    @classmethod
    def _managed_interval(cls, spec: schedule_pb.ScheduleSpec) -> schedule_pb.IntervalSpec | None:
        """Return the first 12-hour interval, which the scheduler manages.

        Intervals with another cadence were added by operators and are kept, and a
        schedule without a 12-hour interval does not get one back.
        """
        for interval in spec.interval:
            if interval.interval.ToTimedelta() == cls.INTERVAL:
                return interval
        return None

    @classmethod
    def realigned_schedule(
        cls,
        device_uuid: str,
        schedule: schedule_pb.Schedule,
        *,
        distribute: bool,
    ) -> schedule_pb.Schedule | None:
        """Return a described schedule moved to the device's timing, or None if it matches.

        Only the managed interval, the jitter, and the execution timeout change, so
        the schedule's state, action, and other spec fields are kept.
        """
        offset = cls.spec_for(device_uuid, distribute=distribute).intervals[0].offset or timedelta()
        realigned = schedule_pb.Schedule()
        realigned.CopyFrom(schedule)
        changed = False
        interval = cls._managed_interval(realigned.spec)
        # Compare durations, not messages: Temporal omits a zero phase.
        if interval is not None and interval.phase.ToTimedelta() != offset:
            interval.phase.CopyFrom(_duration(offset))
            changed = True
        if realigned.spec.jitter.ToTimedelta() != cls.JITTER:
            realigned.spec.jitter.CopyFrom(_duration(cls.JITTER))
            changed = True
        start_workflow = realigned.action.start_workflow
        if start_workflow.workflow_execution_timeout.ToTimedelta() != cls.EXECUTION_TIMEOUT:
            start_workflow.workflow_execution_timeout.CopyFrom(_duration(cls.EXECUTION_TIMEOUT))
            changed = True
        return realigned if changed else None

    def _forget_schedule(self, schedule_id: str) -> None:
        """Discard assumptions about an ID that was lost, replaced, or deleted."""
        self._legacy_managed_ids.discard(schedule_id)
        device = schedule_id.removeprefix(BACKUP_SCHEDULE_PREFIX)
        self._realignment_updates.pop(device, None)
        self._known_kept_devices.discard(device)

    async def realign_device(
        self, device_uuid: str, temporal_client: Client, *, update: bool = True
    ) -> bool:
        """Move one existing backup schedule to the device's timing and execution timeout.

        Temporal enforces the execution timeout stored on each schedule, and the
        offset only leaves room for the workflow execution inside the window if that
        timeout is ``EXECUTION_TIMEOUT``. Returns whether the schedule differed, and updates
        it only when ``update`` is true.
        """
        outcome = await self._realign_device(device_uuid, temporal_client, update=update)
        return outcome in (_Realignment.DIFFERS, _Realignment.UPDATE_SENT)

    async def _realign_device(
        self, device_uuid: str, temporal_client: Client, *, update: bool
    ) -> _Realignment:
        schedule_id = f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}"
        try:
            description = await temporal_client.get_schedule_handle(schedule_id).describe()
            ownership = await self._description_ownership(description)
            if not ownership.is_managed:
                self._log_mutation_skipped(schedule_id, ownership)
                self._forget_schedule(schedule_id)
                return _Realignment.OWNERSHIP_LOST
            schedule = self.realigned_schedule(
                device_uuid,
                description.raw_description.schedule,
                distribute=get_builtin_scheduler_runtime().distribute_backup_schedules,
            )
            if schedule is None:
                return _Realignment.ALIGNED
            if not update:
                return _Realignment.DIFFERS
            # ScheduleHandle.update does not send the conflict token that protects
            # concurrent operator edits. A transport retry could also resend this
            # update to a replacement without rechecking ownership.
            await temporal_client.workflow_service.update_schedule(
                workflowservice_pb.UpdateScheduleRequest(
                    namespace=temporal_client.namespace,
                    schedule_id=schedule_id,
                    schedule=schedule,
                    conflict_token=description.raw_description.conflict_token,
                    identity=temporal_client.identity,
                    request_id=str(uuid4()),
                ),
                retry=False,
            )
        except RPCError as error:
            if error.status is RPCStatusCode.NOT_FOUND:
                self.logger.info("Backup schedule %s disappeared during realignment.", schedule_id)
                self._forget_schedule(schedule_id)
                return _Realignment.OWNERSHIP_LOST
            raise
        return _Realignment.UPDATE_SENT

    async def _realign_once(self, device: str, temporal_client: Client) -> _Realignment:
        updates = self._realignment_updates.get(device, 0)
        can_update = updates < self.MAX_REALIGNMENT_UPDATES
        try:
            outcome = await self._realign_device(device, temporal_client, update=can_update)
        except RPCError as error:
            if error.status in _TRANSIENT_RPC_STATUSES:
                self.logger.warning(
                    "Temporal error realigning the backup schedule for %s, "
                    "retrying on the next reconciliation: %s",
                    device,
                    error,
                )
                return _Realignment.RETRY
            # Anything else (permission, authentication, invalid argument, ...) will
            # not clear on its own. Fail the scheduler host so the failure is visible
            # and Kubernetes restarts it, instead of leaving the schedule in its old
            # mode until the next restart.
            self.logger.error(
                "Failed to realign the backup schedule for %s with a non-transient "
                "Temporal error; stopping the scheduler: %s",
                device,
                error,
            )
            self._realignment_updates.pop(device, None)
            raise
        if outcome is _Realignment.ALIGNED:
            self._realignment_updates.pop(device, None)
        if outcome is _Realignment.UPDATE_SENT:
            self._realignment_updates[device] = updates + 1
        if outcome is not _Realignment.DIFFERS:
            return outcome
        self.logger.warning(
            "The backup schedule for %s still differs after %s realignment updates, "
            "leaving it until the scheduler restarts.",
            device,
            updates,
        )
        self._realignment_updates.pop(device, None)
        return _Realignment.DROPPED

    async def realign_schedules(self, devices: set[str], temporal_client: Client) -> set[str]:
        """Move kept backup schedules to their device timing.

        Returns the devices to check again on the next reconciliation: those with
        an update request sent, because Temporal can acknowledge and then drop an
        update that conflicts with a concurrent change, and those that hit a
        transient Temporal error. A non-transient Temporal error propagates, so
        the scheduler host fails and is restarted.
        """
        semaphore = asyncio.Semaphore(self.REALIGNMENT_CONCURRENCY)
        outcomes: dict[str, _Realignment] = {}

        async def realign(device: str) -> None:
            async with semaphore:
                outcomes[device] = await self._realign_once(device, temporal_client)

        async with asyncio.TaskGroup() as group:
            for device in devices:
                group.create_task(realign(device))

        counts = Counter(outcomes.values())
        self.logger.info(
            "Checked %s backup schedules for realignment: %s update requests sent "
            "(unconfirmed until rechecked), %s to retry.",
            len(devices),
            counts[_Realignment.UPDATE_SENT],
            counts[_Realignment.RETRY],
        )
        return {
            device
            for device, outcome in outcomes.items()
            if outcome in (_Realignment.UPDATE_SENT, _Realignment.RETRY)
        }

    async def unschedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> None:
        """Delete the scheduler-owned backup schedule for one device."""
        self.logger.info("Removing backup schedule for %s", device_uuid)
        schedule_id = f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}"
        try:
            description = await temporal_client.get_schedule_handle(schedule_id).describe()
            ownership = await self._description_ownership(description)
            if not ownership.is_managed:
                self._log_mutation_skipped(schedule_id, ownership)
                self._forget_schedule(schedule_id)
                return
            # The SDK handle retries deletes; a fresh ownership check must
            # precede any later attempt, because DeleteSchedule is ID-only.
            await temporal_client.workflow_service.delete_schedule(
                workflowservice_pb.DeleteScheduleRequest(
                    namespace=temporal_client.namespace,
                    schedule_id=schedule_id,
                    identity=temporal_client.identity,
                ),
                retry=False,
            )
        except RPCError as error:
            if error.status is RPCStatusCode.NOT_FOUND:
                self.logger.info("Backup schedule %s was already deleted.", schedule_id)
            elif error.status in _TRANSIENT_RPC_STATUSES:
                self.logger.warning(
                    "Temporal error removing backup schedule %s; leaving it for the next "
                    "reconciliation: %s",
                    schedule_id,
                    error,
                )
                return
            else:
                self.logger.exception(
                    "Failed to remove backup schedule %s; leaving it for the next reconciliation",
                    schedule_id,
                )
                return
        self._forget_schedule(schedule_id)

    async def reconcile_schedules(self) -> None:
        """Reconcile scheduled device backups against the desired device set."""
        temporal_client = await self.temporal_client()
        desired_devices = await self.devices_to_schedule()
        inventory = await self.schedule_inventory(temporal_client)

        desired_ids = {f"{BACKUP_SCHEDULE_PREFIX}{device}" for device in desired_devices}
        collisions = desired_ids & inventory.occupied_ids
        schedules_to_add = desired_ids - inventory.managed_ids - inventory.occupied_ids
        schedules_to_remove = inventory.managed_ids - desired_ids
        for schedule_id in sorted(collisions):
            if schedule_id in inventory.unclassified_ids:
                self.logger.warning(
                    "Backup schedule ID %s could not be classified as scheduler-owned; "
                    "leaving it unchanged.",
                    schedule_id,
                )
            else:
                self.logger.warning(
                    "Backup schedule ID %s is occupied by a schedule this scheduler does not "
                    "own; leaving it unchanged.",
                    schedule_id,
                )
        self.logger.info("Scheduling %s new device backups.", len(schedules_to_add))
        self.logger.info("Removing schedule for %s device backups.", len(schedules_to_remove))

        created_devices: set[str] = set()
        for schedule_id in schedules_to_add:
            device = schedule_id.removeprefix(BACKUP_SCHEDULE_PREFIX)
            try:
                if await self.schedule_device(device, temporal_client):
                    created_devices.add(device)
            except ScheduleAlreadyRunningError:
                self.logger.warning(
                    "Backup schedule %s appeared before creation; leaving it "
                    "unchanged until the next reconciliation.",
                    schedule_id,
                )

        for schedule_id in schedules_to_remove:
            device = schedule_id.removeprefix(BACKUP_SCHEDULE_PREFIX)
            await self.unschedule_device(device, temporal_client)

        # Do not continuously update kept schedules. Check them on the first
        # successful inventory after startup or after a classification gap, then
        # check again only while an update or transient error remains pending.
        kept_devices = {
            schedule_id.removeprefix(BACKUP_SCHEDULE_PREFIX)
            for schedule_id in inventory.managed_ids & desired_ids
        }
        newly_kept_devices = kept_devices - self._known_kept_devices
        self._known_kept_devices = kept_devices | created_devices
        for device in self._realignment_updates.keys() - kept_devices:
            del self._realignment_updates[device]
        if self._pending_realignment is None:
            self._pending_realignment = set()
        self._pending_realignment |= newly_kept_devices
        self._pending_realignment &= kept_devices
        if self._pending_realignment:
            self._pending_realignment = await self.realign_schedules(
                self._pending_realignment, temporal_client
            )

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
    "BackupScheduler",
    "SCHEDULER_MEMO_KEY",
    "SCHEDULER_USER",
    "ScheduleInventory",
]
