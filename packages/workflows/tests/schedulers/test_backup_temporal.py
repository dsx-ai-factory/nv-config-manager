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
from temporalio.testing import WorkflowEnvironment

from nv_config_manager_workflows.converter import get_data_converter
from nv_config_manager_workflows.schedulers.backup import BackupScheduler

END_AT = datetime(2027, 1, 1, tzinfo=UTC)
OPERATOR_INTERVAL = ScheduleIntervalSpec(every=timedelta(hours=6))


@pytest_asyncio.fixture(scope="module")
async def client() -> AsyncGenerator[Client]:
    environment = await WorkflowEnvironment.start_local(data_converter=get_data_converter())
    yield environment.client
    await environment.shutdown()


async def create_schedule(
    client: Client,
    device: str,
    intervals: list[ScheduleIntervalSpec],
    execution_timeout: timedelta = BackupScheduler.EXECUTION_TIMEOUT,
) -> ScheduleHandle:
    return await client.create_schedule(
        f"backup-{device}",
        Schedule(
            action=ScheduleActionStartWorkflow(
                "BackupWorkflow",
                device,
                id=f"backup-workflow-{device}",
                task_queue="unused",
                execution_timeout=execution_timeout,
            ),
            spec=ScheduleSpec(intervals=intervals, jitter=BackupScheduler.JITTER, end_at=END_AT),
            state=ScheduleState(paused=True, note="operator pause"),
        ),
    )


def assert_realigned(description: ScheduleDescription, device: str) -> None:
    spec = description.schedule.spec
    assert spec.intervals == [*BackupScheduler.spec_for(device).intervals, OPERATOR_INTERVAL]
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
        BackupScheduler, "spec_for", classmethod(lambda cls, device_uuid: zero_offset)
    )
    device = "zero-offset-device"
    await create_schedule(client, device, list(zero_offset.intervals))

    assert not await BackupScheduler().realign_device(device, client)


@pytest.mark.asyncio
async def test_an_update_dropped_for_a_concurrent_pause_is_reapplied_next_cycle(
    monkeypatch: pytest.MonkeyPatch, client: Client
) -> None:
    device = "paused-meanwhile-device"
    handle = await create_schedule(
        client, device, [ScheduleIntervalSpec(every=timedelta(hours=12)), OPERATOR_INTERVAL]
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
