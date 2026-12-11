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
"""Backup schedule realignment against a real Temporal server."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleDescription,
    ScheduleHandle,
    ScheduleIntervalSpec,
    ScheduleSpec,
    ScheduleState,
)
from temporalio.common import SearchAttributeKey, SearchAttributePair, TypedSearchAttributes
from temporalio.service import RPCError, RPCStatusCode
from temporalio.testing import WorkflowEnvironment

from nv_config_manager_workflows.converter import get_data_converter
from nv_config_manager_workflows.schedulers.backup import (
    SCHEDULER_MEMO_KEY,
    SCHEDULER_USER,
    BackupScheduler,
)
from nv_config_manager_workflows.schedulers.runtime import (
    BuiltinSchedulerRuntime,
    SchedulerRuntime,
    SchedulerWorkflowRoles,
    configure_builtin_scheduler_runtime,
    configure_scheduler_runtime,
)
from nv_config_manager_workflows.search_attributes import (
    EXECUTE_ROLES_SEARCH_ATTRIBUTE,
    FAILED_STAGE_SEARCH_ATTRIBUTE,
    PENDING_APPROVAL_SEARCH_ATTRIBUTE,
    READ_ROLES_SEARCH_ATTRIBUTE,
    USER_SEARCH_ATTRIBUTE,
)

END_AT = datetime(2027, 1, 1, tzinfo=UTC)
OPERATOR_INTERVAL = ScheduleIntervalSpec(every=timedelta(hours=6))


def configure_distribution(distribute: bool) -> None:
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=AsyncMock(return_value=set()),
            distribute_backup_schedules=distribute,
        )
    )


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[Client]:
    environment = await WorkflowEnvironment.start_local(
        data_converter=get_data_converter(),
        search_attributes=[
            SearchAttributeKey.for_keyword(USER_SEARCH_ATTRIBUTE),
            SearchAttributeKey.for_keyword_list(READ_ROLES_SEARCH_ATTRIBUTE),
            SearchAttributeKey.for_keyword_list(EXECUTE_ROLES_SEARCH_ATTRIBUTE),
            SearchAttributeKey.for_bool(PENDING_APPROVAL_SEARCH_ATTRIBUTE),
            SearchAttributeKey.for_bool(FAILED_STAGE_SEARCH_ATTRIBUTE),
        ],
    )
    yield environment.client
    await environment.shutdown()


@pytest.fixture(autouse=True)
def distributed_mode() -> None:
    configure_distribution(True)


async def create_schedule(
    client: Client,
    device: str,
    intervals: list[ScheduleIntervalSpec],
    execution_timeout: timedelta = BackupScheduler.EXECUTION_TIMEOUT,
    *,
    workflow: str = "BackupWorkflow",
    scheduler_user: str | None = SCHEDULER_USER,
    memo: dict[str, str] | None = None,
) -> ScheduleHandle:
    typed_search_attributes = TypedSearchAttributes(())
    if scheduler_user is not None:
        typed_search_attributes = TypedSearchAttributes(
            (
                SearchAttributePair(
                    SearchAttributeKey.for_keyword(USER_SEARCH_ATTRIBUTE),
                    scheduler_user,
                ),
            )
        )
    return await client.create_schedule(
        f"backup-{device}",
        Schedule(
            action=ScheduleActionStartWorkflow(
                workflow,
                device,
                id=f"backup-workflow-{device}",
                task_queue="default-task-queue",
                execution_timeout=execution_timeout,
                typed_search_attributes=typed_search_attributes,
            ),
            spec=ScheduleSpec(intervals=intervals, jitter=BackupScheduler.JITTER, end_at=END_AT),
            state=ScheduleState(paused=True, note="operator pause"),
        ),
        memo=memo,
    )


def assert_realigned(description: ScheduleDescription, device: str) -> None:
    spec = description.schedule.spec
    assert spec.intervals == [
        *BackupScheduler.spec_for(device, distribute=True).intervals,
        OPERATOR_INTERVAL,
    ]
    assert spec.jitter == BackupScheduler.JITTER
    assert spec.end_at == END_AT
    action = description.schedule.action
    assert isinstance(action, ScheduleActionStartWorkflow)
    assert action.execution_timeout == BackupScheduler.EXECUTION_TIMEOUT


@pytest.mark.asyncio
async def test_a_legacy_schedule_is_realigned_once_and_keeps_operator_changes(
    client: Client,
) -> None:
    device = "legacy-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12)), OPERATOR_INTERVAL],
        execution_timeout=timedelta(hours=2),
        memo={"operator": "keep-me"},
    )
    scheduler = BackupScheduler()

    assert await scheduler.realign_device(device, client)

    description = await handle.describe()
    assert_realigned(description, device)
    assert description.schedule.state.paused
    assert description.schedule.state.note == "operator pause"
    action = description.schedule.action
    assert isinstance(action, ScheduleActionStartWorkflow)
    assert await get_data_converter().decode(action.args) == [device]
    assert await description.memo() == {
        "operator": "keep-me",
    }
    # Temporal returns the realigned schedule in a form that compares equal,
    # so later startups do not rewrite it.
    assert not await scheduler.realign_device(device, client)


@pytest.mark.asyncio
async def test_a_schedule_with_a_zero_offset_is_not_rewritten(
    monkeypatch: pytest.MonkeyPatch, client: Client
) -> None:
    zero_offset = ScheduleSpec(
        intervals=[ScheduleIntervalSpec(every=BackupScheduler.INTERVAL)],
        jitter=BackupScheduler.JITTER,
    )
    monkeypatch.setattr(
        BackupScheduler,
        "spec_for",
        classmethod(lambda cls, device_uuid, *, distribute: zero_offset),
    )
    device = "zero-offset-device"
    await create_schedule(
        client,
        device,
        list(zero_offset.intervals),
        memo={SCHEDULER_MEMO_KEY: "builtin.backup"},
    )

    assert not await BackupScheduler().realign_device(device, client)


@pytest.mark.asyncio
async def test_an_update_dropped_for_a_concurrent_pause_is_reapplied_next_cycle(
    monkeypatch: pytest.MonkeyPatch, client: Client
) -> None:
    device = "paused-meanwhile-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12)), OPERATOR_INTERVAL],
        memo={SCHEDULER_MEMO_KEY: "builtin.backup"},
    )
    await handle.unpause()

    class PauseAfterDescribe:
        """Pause the schedule between realignment's describe and its update."""

        async def describe(self) -> ScheduleDescription:
            description = await handle.describe()
            await handle.pause(note="paused during realignment")
            return description

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_schedule_handle", lambda schedule_id: PauseAfterDescribe())
        scheduler = BackupScheduler()
        assert await scheduler.realign_schedules({device}, client) == {device}

    # Temporal dropped the stale update, so the pause stands and the timing is unchanged.
    description = await handle.describe()
    assert description.schedule.state.paused
    assert description.schedule.spec.intervals[0] == ScheduleIntervalSpec(every=timedelta(hours=12))

    # The next cycle reapplies the timing on top of the pause, then confirms it.
    assert await scheduler.realign_schedules({device}, client) == {device}
    assert await scheduler.realign_schedules({device}, client) == set()
    description = await handle.describe()
    assert_realigned(description, device)
    assert description.schedule.state.paused
    assert description.schedule.state.note == "paused during realignment"


@pytest.mark.asyncio
async def test_distribution_toggle_preserves_operator_controlled_fields(
    client: Client,
) -> None:
    device = "toggle-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12)), OPERATOR_INTERVAL],
        execution_timeout=timedelta(hours=2),
        memo={
            "operator": "keep-me",
            SCHEDULER_MEMO_KEY: "builtin.backup",
        },
    )

    configure_distribution(False)
    assert await BackupScheduler().realign_device(device, client)
    description = await handle.describe()
    assert description.schedule.spec.intervals[0].every == timedelta(hours=12)
    assert description.schedule.spec.intervals[0].offset in (None, timedelta())
    assert description.schedule.spec.intervals[1] == OPERATOR_INTERVAL
    assert await description.memo() == {
        "operator": "keep-me",
        SCHEDULER_MEMO_KEY: "builtin.backup",
    }

    configure_distribution(True)
    assert await BackupScheduler().realign_device(device, client)
    assert_realigned(await handle.describe(), device)

    configure_distribution(False)
    assert await BackupScheduler().realign_device(device, client)
    description = await handle.describe()
    assert description.schedule.spec.intervals[0].every == timedelta(hours=12)
    assert description.schedule.spec.intervals[0].offset in (None, timedelta())
    assert description.schedule.spec.intervals[1] == OPERATOR_INTERVAL
    assert description.schedule.spec.jitter == BackupScheduler.JITTER
    assert description.schedule.spec.end_at == END_AT
    assert description.schedule.state.paused
    assert description.schedule.state.note == "operator pause"
    action = description.schedule.action
    assert isinstance(action, ScheduleActionStartWorkflow)
    assert action.execution_timeout == BackupScheduler.EXECUTION_TIMEOUT
    assert await get_data_converter().decode(action.args) == [device]
    assert await description.memo() == {
        "operator": "keep-me",
        SCHEDULER_MEMO_KEY: "builtin.backup",
    }


@pytest.mark.asyncio
async def test_user_owned_collision_is_not_updated_or_deleted(
    monkeypatch: pytest.MonkeyPatch,
    client: Client,
) -> None:
    device = "user-collision-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12))],
        memo={SCHEDULER_MEMO_KEY: "user.scheduler"},
    )
    before = await handle.describe()
    scheduler = BackupScheduler()
    monkeypatch.setattr(scheduler, "temporal_client", AsyncMock(return_value=client))
    monkeypatch.setattr(
        scheduler,
        "devices_to_schedule",
        AsyncMock(return_value={device}),
    )

    await scheduler.reconcile_schedules()

    after = await handle.describe()
    assert after.schedule == before.schedule
    assert await after.memo() == {SCHEDULER_MEMO_KEY: "user.scheduler"}


@pytest.mark.asyncio
async def test_unschedule_deletes_an_owned_schedule_over_the_raw_rpc(client: Client) -> None:
    device = "retired-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12))],
        memo={SCHEDULER_MEMO_KEY: "builtin.backup"},
    )

    await BackupScheduler().unschedule_device(device, client)

    with pytest.raises(RPCError) as error:
        await handle.describe()
    assert error.value.status is RPCStatusCode.NOT_FOUND


@pytest.mark.asyncio
async def test_distribution_mode_realigns_false_to_true_to_false_in_place(
    client: Client,
) -> None:
    device = "distribution-toggle-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12)), OPERATOR_INTERVAL],
        memo={
            "operator": "keep-me",
            SCHEDULER_MEMO_KEY: "builtin.backup",
        },
    )

    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=AsyncMock(return_value={device}),
            distribute_backup_schedules=False,
        )
    )
    assert not await BackupScheduler().realign_device(device, client)
    description = await handle.describe()
    assert description.schedule.spec.intervals[0].offset is None

    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=AsyncMock(return_value={device}),
            distribute_backup_schedules=True,
        )
    )
    assert await BackupScheduler().realign_device(device, client)
    description = await handle.describe()
    assert (
        description.schedule.spec.intervals[0].offset
        == BackupScheduler.spec_for(device, distribute=True).intervals[0].offset
    )

    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=AsyncMock(return_value={device}),
            distribute_backup_schedules=False,
        )
    )
    assert await BackupScheduler().realign_device(device, client)
    description = await handle.describe()
    assert description.schedule.spec.intervals[0].every == timedelta(hours=12)
    assert description.schedule.spec.intervals[0].offset in (None, timedelta())
    assert description.schedule.spec.intervals[1] == OPERATOR_INTERVAL
    assert description.schedule.spec.end_at == END_AT
    assert description.schedule.state.paused
    assert description.schedule.state.note == "operator pause"
    action = description.schedule.action
    assert isinstance(action, ScheduleActionStartWorkflow)
    assert await get_data_converter().decode(action.args) == [device]
    assert await description.memo() == {
        "operator": "keep-me",
        "nv_config_manager_scheduler": "builtin.backup",
    }


@pytest.mark.asyncio
async def test_fresh_startups_realign_unmarked_legacy_false_true_false(
    monkeypatch: pytest.MonkeyPatch,
    client: Client,
) -> None:
    device = "fresh-startup-legacy"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=12)), OPERATOR_INTERVAL],
        memo={"operator": "keep-me"},
    )

    for distribute in (False, True, False):
        configure_distribution(distribute)
        scheduler = BackupScheduler()
        monkeypatch.setattr(scheduler, "temporal_client", AsyncMock(return_value=client))
        monkeypatch.setattr(
            scheduler,
            "devices_to_schedule",
            AsyncMock(return_value={device}),
        )

        await scheduler.reconcile_schedules()

        description = await handle.describe()
        expected_offset = (
            BackupScheduler.spec_for(device, distribute=distribute).intervals[0].offset
        )
        actual_offset = description.schedule.spec.intervals[0].offset
        assert actual_offset in (
            expected_offset,
            timedelta() if expected_offset is None else expected_offset,
        )
        assert description.schedule.spec.intervals[1] == OPERATOR_INTERVAL
        assert description.schedule.spec.end_at == END_AT
        assert description.schedule.state.paused
        assert description.schedule.state.note == "operator pause"
        action = description.schedule.action
        assert isinstance(action, ScheduleActionStartWorkflow)
        assert await get_data_converter().decode(action.args) == [device]
        assert await description.memo() == {"operator": "keep-me"}


@pytest.mark.asyncio
async def test_startup_reconciliation_leaves_a_user_owned_collision_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    client: Client,
) -> None:
    device = "user-collision-device"
    handle = await create_schedule(
        client,
        device,
        [ScheduleIntervalSpec(every=timedelta(hours=6))],
        workflow="UserWorkflow",
        scheduler_user=None,
        memo={"operator": "user-owned"},
    )
    before = await handle.describe()
    scheduler = BackupScheduler()
    monkeypatch.setattr(scheduler, "temporal_client", AsyncMock(return_value=client))
    monkeypatch.setattr(
        scheduler,
        "devices_to_schedule",
        AsyncMock(return_value={device}),
    )

    await scheduler.reconcile_schedules()

    after = await handle.describe()
    assert after.schedule == before.schedule
    assert await after.memo() == {"operator": "user-owned"}


@pytest.mark.asyncio
async def test_a_new_memo_marked_schedule_is_reconciled_in_place_in_both_directions(
    client: Client,
) -> None:
    device = "new-marked-device"
    schedule_id = f"backup-{device}"
    configure_scheduler_runtime(
        SchedulerRuntime(
            temporal_client=AsyncMock(return_value=client),
            workflow_roles=Mock(
                return_value=SchedulerWorkflowRoles(
                    read_roles=frozenset({"reader"}), execute_roles=frozenset({"executor"})
                )
            ),
            sleep=AsyncMock(),
        )
    )
    handle = client.get_schedule_handle(schedule_id)

    for step, distribute in enumerate((False, True, False)):
        configure_builtin_scheduler_runtime(
            BuiltinSchedulerRuntime(
                desired_backup_devices=AsyncMock(return_value={device}),
                distribute_backup_schedules=distribute,
            )
        )
        await BackupScheduler().reconcile_schedules()
        if step == 0:
            # An operator pause set after creation must survive both transitions.
            await handle.pause(note="operator pause")
            await BackupScheduler().reconcile_schedules()

        description = await handle.describe()
        interval = description.schedule.spec.intervals[0]
        expected = BackupScheduler.spec_for(device, distribute=distribute).intervals[0].offset
        assert interval.every == BackupScheduler.INTERVAL
        assert interval.offset in (expected, timedelta() if expected is None else expected)
        assert description.schedule.spec.jitter == BackupScheduler.JITTER
        assert description.schedule.state.paused
        assert description.schedule.state.note == "operator pause"
        assert await description.memo() == {SCHEDULER_MEMO_KEY: "builtin.backup"}
        action = description.schedule.action
        assert isinstance(action, ScheduleActionStartWorkflow)
        assert action.execution_timeout == BackupScheduler.EXECUTION_TIMEOUT
