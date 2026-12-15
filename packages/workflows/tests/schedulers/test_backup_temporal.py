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
"""Backup schedule jitter reconciliation against a real local Temporal server."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from temporalio.api.schedule.v1 import Schedule as SchedulePb
from temporalio.api.workflowservice.v1 import (
    DescribeScheduleRequest,
    UpdateScheduleRequest,
    UpdateScheduleResponse,
)
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAsyncIterator,
    ScheduleCalendarSpec,
    ScheduleHandle,
    ScheduleIntervalSpec,
    ScheduleRange,
    ScheduleSpec,
    ScheduleState,
)
from temporalio.common import SearchAttributeKey, SearchAttributePair, TypedSearchAttributes
from temporalio.service import RPCError, RPCStatusCode
from temporalio.testing import WorkflowEnvironment

from nv_config_manager_workflows.converter import get_data_converter
from nv_config_manager_workflows.schedulers import backup as backup_module
from nv_config_manager_workflows.schedulers import runtime as runtime_module
from nv_config_manager_workflows.schedulers.backup import (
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
from nv_config_manager_workflows.workflows.backup import BackupInput, BackupWorkflow, TriggerEnum

# The package converter serializes the Pydantic backup input with these warnings.
pytestmark = [
    pytest.mark.filterwarnings("ignore:If you're using Pydantic v2:UserWarning"),
    pytest.mark.filterwarnings("ignore:The `dict` method is deprecated"),
]

JITTER_60 = timedelta(minutes=60)
JITTER_630 = timedelta(minutes=630)
DEVICE = "11111111-1111-1111-1111-111111111111"
SCHEDULE_ID = f"backup-{DEVICE}"
LISTING_TIMEOUT_SECONDS = 10
# The custom search attributes a built-in backup schedule action carries.
SEARCH_ATTRIBUTES = (
    "User=Keyword",
    "ReadRoles=KeywordList",
    "ExecuteRoles=KeywordList",
    "PendingApproval=Bool",
    "FailedStage=Bool",
)


@pytest.fixture(autouse=True)
def reset_scheduler_runtimes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_module, "_scheduler_runtime", runtime_module._UNSET)
    monkeypatch.setattr(runtime_module, "_builtin_scheduler_runtime", runtime_module._UNSET)


@pytest.fixture
async def client() -> AsyncIterator[Client]:
    async with await WorkflowEnvironment.start_local(
        data_converter=get_data_converter(),
        dev_server_extra_args=[
            argument
            for attribute in SEARCH_ATTRIBUTES
            for argument in ("--search-attribute", attribute)
        ],
    ) as environment:
        yield environment.client


class UpdateSpy:
    """Count raw schedule updates, optionally running an operator action before one."""

    def __init__(self, client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
        self.requests: list[UpdateScheduleRequest] = []
        self.before_next_update: Callable[[], Awaitable[None]] | None = None
        self._update_schedule = client.workflow_service.update_schedule
        monkeypatch.setattr(client.workflow_service, "update_schedule", self._spy)

    async def _spy(
        self, request: UpdateScheduleRequest, *, retry: bool = False
    ) -> UpdateScheduleResponse:
        assert retry is False
        self.requests.append(request)
        if self.before_next_update is not None:
            before, self.before_next_update = self.before_next_update, None
            await before()
        return await self._update_schedule(request, retry=retry)


def configure_runtimes(client: Client, jitter: timedelta, devices: Collection[str]) -> None:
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
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=AsyncMock(return_value=set(devices)),
            backup_schedule_jitter=jitter,
        )
    )


async def wait_until_listed(client: Client, schedule_id: str) -> None:
    """Wait for the visibility-backed listing to show a schedule just created.

    ``create_schedule`` returns before ``list_schedules`` can see the schedule (a
    few milliseconds, longer under load). The scheduler inventories by listing and
    never overwrites a schedule it cannot see, so a test must wait before it
    reconciles; otherwise the pass is a no-op and the test is flaky.
    """
    async with asyncio.timeout(LISTING_TIMEOUT_SECONDS):
        while schedule_id not in [schedule.id async for schedule in await client.list_schedules()]:
            await asyncio.sleep(0.01)


async def create_main_style_schedule(
    client: Client,
    device: str = DEVICE,
    *,
    task_queue: str = "default-task-queue",
    memo: dict[str, str] | None = None,
) -> ScheduleHandle:
    """A reserved-prefix schedule with operator-edited fields.

    ``task_queue`` and ``memo`` let tests vary action and metadata contents.
    """
    schedule_id = f"backup-{device}"
    handle = await client.create_schedule(
        schedule_id,
        Schedule(
            action=ScheduleActionStartWorkflow(
                BackupWorkflow.run,
                BackupInput(
                    device_id=device,
                    trigger=TriggerEnum.SCHEDULED,
                    user=SCHEDULER_USER,
                    user_domain=None,
                    workflow_id=None,
                    intended_config_commit_id=None,
                ),
                id=str(uuid4()),
                task_queue=task_queue,
                execution_timeout=timedelta(minutes=30),
                typed_search_attributes=TypedSearchAttributes(
                    (SearchAttributePair(SearchAttributeKey.for_keyword("User"), SCHEDULER_USER),)
                ),
            ),
            spec=ScheduleSpec(
                intervals=[
                    ScheduleIntervalSpec(every=timedelta(hours=12)),
                    ScheduleIntervalSpec(every=timedelta(hours=8), offset=timedelta(minutes=5)),
                ],
                calendars=[ScheduleCalendarSpec(hour=[ScheduleRange(3)], comment="operator")],
                skip=[ScheduleCalendarSpec(day_of_week=[ScheduleRange(0)])],
                end_at=datetime(2030, 1, 1, tzinfo=UTC),
                time_zone_name="America/Denver",
                jitter=JITTER_60,
            ),
            state=ScheduleState(paused=True, note="operator maintenance"),
        ),
        memo=memo,
    )
    await wait_until_listed(client, schedule_id)
    return handle


async def raw_schedule(handle: ScheduleHandle) -> SchedulePb:
    return (await handle.describe()).raw_description.schedule


def with_jitter(schedule: SchedulePb, jitter: timedelta) -> SchedulePb:
    copy = SchedulePb()
    copy.CopyFrom(schedule)
    copy.spec.jitter.FromTimedelta(jitter)
    return copy


async def test_unmarked_main_style_schedule_changes_only_its_jitter(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = await create_main_style_schedule(client)
    before = await raw_schedule(handle)
    spy = UpdateSpy(client, monkeypatch)
    configure_runtimes(client, JITTER_630, {DEVICE})

    await BackupScheduler().reconcile_schedules()

    after = await handle.describe()
    assert after.raw_description.schedule.spec.jitter.ToTimedelta() == JITTER_630
    assert after.raw_description.schedule == with_jitter(before, JITTER_630)
    assert after.raw_description.schedule.state.paused
    assert after.raw_description.schedule.state.notes == "operator maintenance"
    assert await after.memo() == {}
    assert len(spy.requests) == 1


async def test_created_schedule_is_updated_in_place_by_a_fresh_scheduler(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_runtimes(client, JITTER_630, {DEVICE})
    await BackupScheduler().reconcile_schedules()
    await wait_until_listed(client, SCHEDULE_ID)
    handle = client.get_schedule_handle(SCHEDULE_ID)
    created = await handle.describe()
    assert created.raw_description.schedule.spec.jitter.ToTimedelta() == JITTER_630
    spy = UpdateSpy(client, monkeypatch)

    configure_runtimes(client, JITTER_60, {DEVICE})
    await BackupScheduler().reconcile_schedules()

    updated = await handle.describe()
    assert updated.raw_description.schedule == with_jitter(
        created.raw_description.schedule, JITTER_60
    )
    assert updated.info.created_at == created.info.created_at
    assert updated.info.last_updated_at is not None
    assert await updated.memo() == {}
    assert len(spy.requests) == 1


async def test_pause_between_describe_and_update_wins_and_the_next_pass_applies_jitter(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_runtimes(client, JITTER_60, {DEVICE})
    await BackupScheduler().reconcile_schedules()
    await wait_until_listed(client, SCHEDULE_ID)
    handle = client.get_schedule_handle(SCHEDULE_ID)
    spy = UpdateSpy(client, monkeypatch)

    async def operator_pause() -> None:
        await handle.pause(note="operator pause during update")

    spy.before_next_update = operator_pause
    configure_runtimes(client, JITTER_630, {DEVICE})
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()

    # Temporal acknowledged the stale update but dropped it, keeping the pause.
    dropped = await raw_schedule(handle)
    assert len(spy.requests) == 1
    assert dropped.spec.jitter.ToTimedelta() == JITTER_60
    assert dropped.state.paused
    assert dropped.state.notes == "operator pause during update"

    await scheduler.reconcile_schedules()

    applied = await raw_schedule(handle)
    assert len(spy.requests) == 2
    assert spy.requests[1].conflict_token != spy.requests[0].conflict_token
    assert applied == with_jitter(dropped, JITTER_630)
    assert applied.state.paused
    assert applied.state.notes == "operator pause during update"


async def test_schedule_not_yet_listed_is_left_alone_and_aligned_on_the_next_pass(
    caplog: pytest.LogCaptureFixture, client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Listing is eventually consistent; a lagging listing must never cause an overwrite."""
    handle = await create_main_style_schedule(client)
    before = await raw_schedule(handle)
    spy = UpdateSpy(client, monkeypatch)
    configure_runtimes(client, JITTER_630, {DEVICE})
    scheduler = BackupScheduler()

    list_schedules = client.list_schedules
    lagging_listings = [True]

    async def lagging_list_schedules(query: str | None = None) -> ScheduleAsyncIterator:
        if lagging_listings:
            lagging_listings.pop()
            return await list_schedules(query="ScheduleId = 'not-a-listed-schedule'")
        return await list_schedules(query)

    monkeypatch.setattr(client, "list_schedules", lagging_list_schedules)

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        await scheduler.reconcile_schedules()

    # The schedule exists but was not listed: nothing is created or updated.
    assert spy.requests == []
    assert await raw_schedule(handle) == before
    assert [
        record.getMessage() for record in caplog.records if record.name == backup_module.__name__
    ] == [
        f"Schedule {SCHEDULE_ID} already exists but was not listed; "
        "leaving it unchanged until the next pass inventories it."
    ]

    await scheduler.reconcile_schedules()

    assert len(spy.requests) == 1
    assert await raw_schedule(handle) == with_jitter(before, JITTER_630)


async def test_confirmed_reconciliation_sends_no_further_update(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    handle = await create_main_style_schedule(client)
    spy = UpdateSpy(client, monkeypatch)
    configure_runtimes(client, JITTER_630, {DEVICE})
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    assert len(spy.requests) == 1

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    assert len(spy.requests) == 1
    assert (await raw_schedule(handle)).spec.jitter.ToTimedelta() == JITTER_630


async def test_reserved_prefix_schedules_are_updated_or_deleted_regardless_of_contents(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    arbitrary_memo = {"nv_config_manager_scheduler": "plugin.other"}
    desired_with_memo, removed_with_memo, desired_other_queue, removed_other_queue = (
        f"{digit}" * 8 + "-0000-0000-0000-000000000000" for digit in "2345"
    )
    handles = {
        desired_with_memo: await create_main_style_schedule(
            client, desired_with_memo, memo=arbitrary_memo
        ),
        removed_with_memo: await create_main_style_schedule(
            client, removed_with_memo, memo=arbitrary_memo
        ),
        desired_other_queue: await create_main_style_schedule(
            client, desired_other_queue, task_queue="other"
        ),
        removed_other_queue: await create_main_style_schedule(
            client, removed_other_queue, task_queue="other"
        ),
    }
    before = {device: await handle.describe() for device, handle in handles.items()}
    spy = UpdateSpy(client, monkeypatch)
    create_schedule = AsyncMock(side_effect=client.create_schedule)
    delete_schedule = AsyncMock(side_effect=client.workflow_service.delete_schedule)
    monkeypatch.setattr(client, "create_schedule", create_schedule)
    monkeypatch.setattr(client.workflow_service, "delete_schedule", delete_schedule)
    configure_runtimes(client, JITTER_630, {desired_with_memo, desired_other_queue})
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    create_schedule.assert_not_awaited()
    assert {request.schedule_id for request in spy.requests} == {
        f"backup-{desired_with_memo}",
        f"backup-{desired_other_queue}",
    }
    assert {call.args[0].schedule_id for call in delete_schedule.await_args_list} == {
        f"backup-{removed_with_memo}",
        f"backup-{removed_other_queue}",
    }
    for device in (desired_with_memo, desired_other_queue):
        handle = handles[device]
        after = await handle.describe()
        expected = before[device]
        assert after.raw_description.schedule == with_jitter(
            expected.raw_description.schedule, JITTER_630
        )
        assert after.raw_description.memo == expected.raw_description.memo
        assert after.info.created_at == expected.info.created_at
    for device in (removed_with_memo, removed_other_queue):
        with pytest.raises(RPCError) as raised:
            await client.workflow_service.describe_schedule(
                DescribeScheduleRequest(namespace=client.namespace, schedule_id=f"backup-{device}")
            )
        assert raised.value.status == RPCStatusCode.NOT_FOUND
