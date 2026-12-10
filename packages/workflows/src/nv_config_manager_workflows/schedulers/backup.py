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
from dataclasses import dataclass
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
    UPDATED = auto()
    RETRY = auto()
    DROPPED = auto()


class _Ownership(Enum):
    MANAGED_MARKED = auto()
    MANAGED_LEGACY = auto()
    OCCUPIED = auto()


@dataclass(frozen=True, slots=True)
class ScheduleInventory:
    """Reserved backup device IDs classified by scheduler ownership."""

    managed_ids: set[str]
    occupied_ids: set[str]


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

        Offsets leave room for the full jitter and execution timeout, so every
        backup starts and finishes inside its 12-hour UTC window.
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
        description: object,
        temporal_client: Client,
    ) -> _Ownership:
        raw_description = description.raw_description  # type: ignore[attr-defined]
        try:
            owner = await temporal_client.data_converter._decode_memo_field(
                raw_description.memo,
                SCHEDULER_MEMO_KEY,
                _MISSING_OWNER,
                None,
            )
        except Exception:  # noqa: BLE001 - unknown codecs must fail closed
            return _Ownership.OCCUPIED
        if owner is not _MISSING_OWNER:
            if owner == self.scheduler_identity:
                return _Ownership.MANAGED_MARKED
            return _Ownership.OCCUPIED
        if self._legacy_action_is_managed(raw_description.schedule):
            return _Ownership.MANAGED_LEGACY
        return _Ownership.OCCUPIED

    async def schedule_inventory(self, temporal_client: Client) -> ScheduleInventory:
        """Classify reserved backup IDs as scheduler-managed or user-occupied."""
        managed_ids: set[str] = set()
        occupied_ids: set[str] = set()
        async for schedule in await temporal_client.list_schedules():
            if not schedule.id.startswith(BACKUP_SCHEDULE_PREFIX):
                continue
            try:
                owner = await schedule.memo_value(SCHEDULER_MEMO_KEY, _MISSING_OWNER)
            except Exception:  # noqa: BLE001 - unknown codecs must fail closed
                self._legacy_managed_ids.discard(schedule.id)
                occupied_ids.add(schedule.id)
                continue
            if owner is not _MISSING_OWNER:
                self._legacy_managed_ids.discard(schedule.id)
                if owner == self.scheduler_identity:
                    managed_ids.add(schedule.id)
                else:
                    occupied_ids.add(schedule.id)
                continue
            if schedule.id in self._legacy_managed_ids:
                managed_ids.add(schedule.id)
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
                    occupied_ids.add(schedule.id)
                    continue
                raise
            ownership = await self._description_ownership(description, temporal_client)
            if ownership is _Ownership.MANAGED_LEGACY:
                managed_ids.add(schedule.id)
                self._legacy_managed_ids.add(schedule.id)
            else:
                occupied_ids.add(schedule.id)
        return ScheduleInventory(managed_ids=managed_ids, occupied_ids=occupied_ids)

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

    async def realign_device(
        self, device_uuid: str, temporal_client: Client, *, update: bool = True
    ) -> bool:
        """Move one existing backup schedule to the device's timing and execution timeout.

        Temporal enforces the execution timeout stored on each schedule, and the
        offset only keeps backups inside their window if that timeout is
        ``EXECUTION_TIMEOUT``. Returns whether the schedule differed, and updates
        it only when ``update`` is true.
        """
        schedule_id = f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}"
        try:
            description = await temporal_client.get_schedule_handle(schedule_id).describe()
        except RPCError as error:
            if error.status is RPCStatusCode.NOT_FOUND:
                self.logger.info("Backup schedule %s disappeared before realignment.", schedule_id)
                return False
            raise
        ownership = await self._description_ownership(description, temporal_client)
        if ownership is _Ownership.OCCUPIED:
            self.logger.warning(
                "Backup schedule %s is no longer scheduler-owned; leaving it unchanged.",
                schedule_id,
            )
            return False
        schedule = self.realigned_schedule(
            device_uuid,
            description.raw_description.schedule,
            distribute=get_builtin_scheduler_runtime().distribute_backup_schedules,
        )
        if schedule is None:
            return False
        if not update:
            return True
        # ScheduleHandle.update sends no conflict token, so it would overwrite a
        # pause or other change accepted after the describe. With the token,
        # Temporal drops a conflicting update. Calling the service directly skips
        # the client's interceptors: the update is not traced, and the copied
        # action keeps the retry-timeout header added when it was created.
        await temporal_client.workflow_service.update_schedule(
            workflowservice_pb.UpdateScheduleRequest(
                namespace=temporal_client.namespace,
                schedule_id=schedule_id,
                schedule=schedule,
                conflict_token=description.raw_description.conflict_token,
                identity=temporal_client.identity,
                request_id=str(uuid4()),
            ),
            retry=True,
        )
        return True

    async def _realign_once(self, device: str, temporal_client: Client) -> _Realignment:
        updates = self._realignment_updates.get(device, 0)
        can_update = updates < self.MAX_REALIGNMENT_UPDATES
        try:
            differs = await self.realign_device(device, temporal_client, update=can_update)
        except RPCError as error:
            if error.status in _TRANSIENT_RPC_STATUSES:
                self.logger.warning(
                    "Temporal error realigning the backup schedule for %s, "
                    "retrying on the next reconciliation: %s",
                    device,
                    error,
                )
                return _Realignment.RETRY
            self.logger.exception("Failed to realign the backup schedule for %s", device)
            self._realignment_updates.pop(device, None)
            return _Realignment.DROPPED
        if not differs:
            self._realignment_updates.pop(device, None)
            return _Realignment.ALIGNED
        if can_update:
            self._realignment_updates[device] = updates + 1
            return _Realignment.UPDATED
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

        Returns the devices to check again on the next reconciliation: those just
        updated, because Temporal drops an update that conflicts with a concurrent
        change, and those that hit a transient Temporal error.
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
            "Checked %s backup schedules for realignment: %s updated, %s to retry.",
            len(devices),
            counts[_Realignment.UPDATED],
            counts[_Realignment.RETRY],
        )
        return {
            device
            for device, outcome in outcomes.items()
            if outcome in (_Realignment.UPDATED, _Realignment.RETRY)
        }

    async def unschedule_device(
        self,
        device_uuid: str,
        temporal_client: Client,
    ) -> None:
        """Delete the scheduler-owned backup schedule for one device."""
        self.logger.info("Removing backup schedule for %s", device_uuid)
        schedule_id = f"{BACKUP_SCHEDULE_PREFIX}{device_uuid}"
        handle = temporal_client.get_schedule_handle(schedule_id)
        try:
            description = await handle.describe()
        except RPCError as error:
            if error.status is RPCStatusCode.NOT_FOUND:
                self.logger.info("Backup schedule %s was already deleted.", schedule_id)
                return
            raise
        ownership = await self._description_ownership(description, temporal_client)
        if ownership is _Ownership.OCCUPIED:
            self.logger.warning(
                "Backup schedule %s is no longer scheduler-owned; leaving it unchanged.",
                schedule_id,
            )
            return
        try:
            await handle.delete()
        except RPCError as error:
            if error.status is RPCStatusCode.NOT_FOUND:
                self.logger.info("Backup schedule %s was already deleted.", schedule_id)
                return
            raise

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
            self.logger.warning(
                "Backup schedule ID %s is occupied by a user-owned schedule; leaving it unchanged.",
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
