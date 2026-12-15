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

import asyncio
import gzip
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from google.protobuf.json_format import MessageToDict
from nv_config_manager_dcim import DCIMConnectivityError
from temporalio.api.common.v1 import Payload, WorkflowType
from temporalio.api.enums.v1 import ScheduleOverlapPolicy
from temporalio.api.schedule.v1 import Range
from temporalio.api.schedule.v1 import Schedule as SchedulePb
from temporalio.api.schedule.v1 import ScheduleAction as ScheduleActionPb
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflow.v1 import NewWorkflowExecutionInfo
from temporalio.api.workflowservice.v1 import (
    DeleteScheduleRequest,
    DescribeScheduleRequest,
    DescribeScheduleResponse,
    UpdateScheduleRequest,
)
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleDescription,
    ScheduleIntervalSpec,
    ScheduleSpec,
)
from temporalio.common import SearchAttributeKey, SearchAttributePair, TypedSearchAttributes
from temporalio.converter import encode_search_attributes
from temporalio.service import RPCError, RPCStatusCode

from nv_config_manager_workflows.converter import get_data_converter
from nv_config_manager_workflows.scheduler_identity import BACKUP_SCHEDULE_PREFIX
from nv_config_manager_workflows.schedulers import backup as backup_module
from nv_config_manager_workflows.schedulers import runtime as runtime_module
from nv_config_manager_workflows.schedulers.backup import (
    BackupScheduler,
    realigned_schedule,
)
from nv_config_manager_workflows.schedulers.runtime import (
    BuiltinSchedulerRuntime,
    BuiltinSchedulerRuntimeNotConfiguredError,
    SchedulerRuntime,
    SchedulerRuntimeNotConfiguredError,
    SchedulerWorkflowRoles,
    configure_builtin_scheduler_runtime,
    configure_scheduler_runtime,
    get_builtin_scheduler_runtime,
)
from nv_config_manager_workflows.search_attributes import USER_SEARCH_ATTRIBUTE
from nv_config_manager_workflows.workflows.backup import (
    BackupInput,
    BackupWorkflow,
    TriggerEnum,
)


@dataclass(frozen=True)
class SchedulerMocks:
    """Controllable capabilities installed as the shared scheduler runtime."""

    temporal_client: AsyncMock
    workflow_roles: Mock
    sleep: AsyncMock


@dataclass(frozen=True)
class BackupMocks:
    """Controllable capabilities installed as the built-in scheduler runtime."""

    desired_backup_devices: AsyncMock


@pytest.fixture(autouse=True)
def reset_scheduler_runtimes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime_module, "_scheduler_runtime", runtime_module._UNSET)
    monkeypatch.setattr(runtime_module, "_builtin_scheduler_runtime", runtime_module._UNSET)


@pytest.fixture
def client() -> Mock:
    temporal_client = Mock()
    temporal_client.namespace = "default"
    temporal_client.identity = "test-identity"
    temporal_client.data_converter = get_data_converter()
    temporal_client.create_schedule = AsyncMock()
    temporal_client.workflow_service.delete_schedule = AsyncMock()
    temporal_client.workflow_service.describe_schedule = AsyncMock()
    temporal_client.workflow_service.update_schedule = AsyncMock()
    return temporal_client


@pytest.fixture
def scheduler_runtime(client: Mock) -> SchedulerMocks:
    mocks = SchedulerMocks(
        temporal_client=AsyncMock(return_value=client),
        workflow_roles=Mock(
            return_value=SchedulerWorkflowRoles(
                read_roles=frozenset({"z-reader", "a-reader"}),
                execute_roles=frozenset({"z-executor", "a-executor"}),
            )
        ),
        sleep=AsyncMock(),
    )
    configure_scheduler_runtime(
        SchedulerRuntime(
            temporal_client=mocks.temporal_client,
            workflow_roles=mocks.workflow_roles,
            sleep=mocks.sleep,
        )
    )
    return mocks


@pytest.fixture
def builtin_runtime() -> BackupMocks:
    mocks = BackupMocks(desired_backup_devices=AsyncMock(return_value=set()))
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=mocks.desired_backup_devices,
            backup_schedule_jitter=timedelta(minutes=60),
        )
    )
    return mocks


@pytest.fixture
def configured_runtimes(scheduler_runtime: SchedulerMocks, builtin_runtime: BackupMocks) -> None:
    """Configure both runtimes for tests that only need them to be present."""


ALREADY_EXISTS_WARNING = (
    "Schedule {schedule_id} already exists but was not listed; "
    "leaving it unchanged until the next pass inventories it."
)


def listed_schedule(
    schedule_id: str,
    memo: Mapping[str, object] | Exception | None = None,
) -> SimpleNamespace:
    """A ``list_schedules`` entry whose memo decodes to ``memo`` or raises it."""
    decode = (
        AsyncMock(side_effect=memo)
        if isinstance(memo, Exception)
        else AsyncMock(return_value={} if memo is None else memo)
    )
    return SimpleNamespace(id=schedule_id, memo=decode)


def async_schedule_listing(*schedules: str | SimpleNamespace) -> AsyncMock:
    """List entries; a bare ID is an unmarked schedule, as legacy ones are."""
    listing = AsyncMock()
    listing.__aiter__.return_value = [
        listed_schedule(value) if isinstance(value, str) else value for value in schedules
    ]
    return listing


def action_proto(
    *,
    workflow_type: str = "BackupWorkflow",
    task_queue: str = "default-task-queue",
    user: str | None = "nv-config-manager-temporal",
    device_id: str = "device-1",
    trigger: str = "SCHEDULED",
) -> ScheduleActionPb:
    """The raw action a described schedule carries, encoded by the public SDK helper."""
    start_workflow = NewWorkflowExecutionInfo(
        workflow_type=WorkflowType(name=workflow_type),
        task_queue=TaskQueue(name=task_queue),
    )
    if user is not None:
        encode_search_attributes(
            TypedSearchAttributes(
                (SearchAttributePair(SearchAttributeKey.for_keyword(USER_SEARCH_ATTRIBUTE), user),)
            ),
            start_workflow.search_attributes,
        )
    start_workflow.input.payloads.add(
        metadata={"encoding": b"json/plain"},
        data=json.dumps({"device_id": device_id, "trigger": trigger}).encode(),
    )
    return ScheduleActionPb(start_workflow=start_workflow)


def schedule_proto(
    jitter: timedelta = timedelta(minutes=60),
    action: ScheduleActionPb | None = None,
) -> SchedulePb:
    """A raw built-in schedule: one 12-hour interval with ``jitter``."""
    schedule = SchedulePb(action=action if action is not None else action_proto())
    schedule.spec.interval.add().interval.FromTimedelta(timedelta(hours=12))
    schedule.spec.jitter.FromTimedelta(jitter)
    return schedule


def description(
    action: ScheduleActionPb | None = None,
    *,
    schedule: SchedulePb | None = None,
    conflict_token: bytes = b"conflict-token",
    creation_time: tuple[int, int] = (1_770_000_000, 100),
) -> DescribeScheduleResponse:
    """A described schedule with configured jitter unless ``schedule`` is supplied."""
    response = DescribeScheduleResponse(
        schedule=schedule if schedule is not None else schedule_proto(action=action),
        conflict_token=conflict_token,
    )
    response.info.create_time.seconds, response.info.create_time.nanos = creation_time
    return response


def rpc_error(status: RPCStatusCode, message: str | None = None) -> RPCError:
    return RPCError(message or status.name, status, b"")


TRANSIENT_STATUSES = [
    pytest.param(status, id=status.name)
    for status in (
        RPCStatusCode.UNAVAILABLE,
        RPCStatusCode.DEADLINE_EXCEEDED,
        RPCStatusCode.RESOURCE_EXHAUSTED,
        RPCStatusCode.ABORTED,
        RPCStatusCode.INTERNAL,
        RPCStatusCode.UNKNOWN,
    )
]
NON_TRANSIENT_STATUSES = [
    pytest.param(status, id=status.name)
    for status in (RPCStatusCode.PERMISSION_DENIED, RPCStatusCode.FAILED_PRECONDITION)
]


def test_transient_statuses_are_exactly_the_parametrized_ones() -> None:
    assert backup_module._TRANSIENT_STATUSES == {param.values[0] for param in TRANSIENT_STATUSES}


def install_descriptions(
    client: Mock,
    outcomes: dict[
        str, DescribeScheduleResponse | Exception | list[DescribeScheduleResponse | Exception]
    ],
) -> dict[str, AsyncMock]:
    """Route raw Describe Schedule requests to a mock for each schedule ID.

    A list is consumed one outcome per ``describe`` call.
    """
    descriptions = {}
    for schedule_id, outcome in outcomes.items():
        descriptions[schedule_id] = (
            AsyncMock(side_effect=outcome)
            if isinstance(outcome, list | Exception)
            else AsyncMock(return_value=outcome)
        )

    async def describe(
        request: DescribeScheduleRequest, *, retry: bool
    ) -> DescribeScheduleResponse:
        assert retry is True
        assert request.namespace == client.namespace
        response = await descriptions[request.schedule_id]()
        assert isinstance(response, DescribeScheduleResponse)
        return response

    client.workflow_service.describe_schedule = AsyncMock(side_effect=describe)
    return descriptions


def test_scheduler_preserves_backup_schedule_names_and_cadence() -> None:
    assert BackupScheduler.scheduler_identity == "builtin.backup"
    assert BACKUP_SCHEDULE_PREFIX == "backup-"
    assert BackupScheduler.INTERVAL == timedelta(hours=12)
    assert BackupScheduler.RECONCILIATION_INTERVAL_SECONDS == 600


@pytest.mark.asyncio
async def test_runtime_providers_supply_temporal_client_and_desired_devices(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1", "device-2"}
    scheduler = BackupScheduler()

    assert await scheduler.temporal_client() is client
    assert await scheduler.devices_to_schedule() == {"device-1", "device-2"}
    scheduler_runtime.temporal_client.assert_awaited_once_with()
    builtin_runtime.desired_backup_devices.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_scheduled_devices_manages_every_reserved_prefix_without_decoding(
    configured_runtimes: None,
    client: Mock,
) -> None:
    backup = listed_schedule("backup-device-1", ValueError("memo must not be decoded"))
    outside_prefix = listed_schedule(
        "plugin.backup:device-2", ValueError("memo must not be decoded")
    )
    client.list_schedules = AsyncMock(return_value=async_schedule_listing(backup, outside_prefix))

    devices = await BackupScheduler().scheduled_devices(client)

    assert devices == {"device-1"}
    backup.memo.assert_not_awaited()
    outside_prefix.memo.assert_not_awaited()
    client.workflow_service.describe_schedule.assert_not_awaited()
    client.get_schedule_handle.assert_not_called()


# Registry validation reserves the "backup-" plugin-name prefix, so every
# "backup-" schedule ID is a backup schedule, even one that contains ":".
DEVICE_IDS_WITH_SEPARATOR = ("site:dev1", "1abc.d:x", "tools.sync:device-2")


@pytest.mark.asyncio
@pytest.mark.parametrize("device_id", DEVICE_IDS_WITH_SEPARATOR)
async def test_device_id_with_separator_is_created_once_across_reconciliations(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    device_id: str,
) -> None:
    created: set[str] = set()

    async def create_schedule(schedule_id: str, schedule: Schedule) -> None:
        created.add(schedule_id)

    client.create_schedule = AsyncMock(side_effect=create_schedule)
    client.list_schedules = AsyncMock(side_effect=lambda: async_schedule_listing(*created))
    builtin_runtime.desired_backup_devices.return_value = {device_id, "device-1"}
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    assert created == {f"backup-{device_id}", "backup-device-1"}
    client.workflow_service.describe_schedule.assert_not_awaited()
    client.workflow_service.delete_schedule.assert_not_awaited()


GOLDEN_WORKFLOW_ID = "12345678-1234-5678-1234-567812345678"


@pytest.fixture
def fixed_workflow_id(monkeypatch: pytest.MonkeyPatch) -> str:
    """Pin the otherwise random scheduled workflow id so the Schedule is reproducible."""
    monkeypatch.setattr(backup_module, "uuid4", lambda: UUID(GOLDEN_WORKFLOW_ID))
    return GOLDEN_WORKFLOW_ID


async def created_schedule(client: Mock, device_uuid: str) -> tuple[str, Schedule]:
    """Schedule one device and return the single ``create_schedule`` call's arguments."""
    await BackupScheduler().schedule_device(device_uuid, client)

    client.create_schedule.assert_awaited_once()
    schedule_id, schedule = client.create_schedule.await_args.args
    assert client.create_schedule.await_args.kwargs == {}
    return schedule_id, schedule


def readable_payload(payload: Payload) -> dict[str, object]:
    """Render a JSON payload as text so a golden can be written as a literal."""
    return {
        "metadata": {key: value.decode() for key, value in payload.metadata.items()},
        "data": json.loads(payload.data),
    }


@pytest.mark.asyncio
async def test_schedule_device_creates_the_golden_temporal_schedule(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    """The whole Schedule must equal the built-in reserved-prefix scheduler's output.

    The expected value is transcribed with literals from
    ``main:src/nv_config_manager/temporal/ngc/schedulers/backup.py`` so that a
    change to any scheduler constant fails here instead of moving the golden.
    Temporal's ``Schedule``, ``ScheduleActionStartWorkflow``, ``ScheduleSpec``,
    ``ScheduleIntervalSpec`` and ``TypedSearchAttributes`` are value-comparing
    dataclasses, and the action stores the workflow as its registered type name.
    """
    schedule_id, schedule = await created_schedule(client, "device-1")

    scheduler_runtime.workflow_roles.assert_called_once_with("BackupWorkflow")
    assert schedule_id == "backup-device-1"
    assert schedule == Schedule(
        action=ScheduleActionStartWorkflow(
            BackupWorkflow.run,
            BackupInput(
                device_id="device-1",
                trigger=TriggerEnum.SCHEDULED,
                user="nv-config-manager-temporal",
                user_domain=None,
                workflow_id=None,
                intended_config_commit_id=None,
            ),
            id="12345678-1234-5678-1234-567812345678",
            task_queue="default-task-queue",
            execution_timeout=timedelta(minutes=30),
            typed_search_attributes=TypedSearchAttributes(
                (
                    SearchAttributePair(
                        SearchAttributeKey.for_keyword("User"), "nv-config-manager-temporal"
                    ),
                    SearchAttributePair(
                        SearchAttributeKey.for_keyword_list("ReadRoles"),
                        ["a-reader", "z-reader"],
                    ),
                    SearchAttributePair(
                        SearchAttributeKey.for_keyword_list("ExecuteRoles"),
                        ["a-executor", "z-executor"],
                    ),
                    SearchAttributePair[bool](
                        SearchAttributeKey.for_bool("PendingApproval"), False
                    ),
                    SearchAttributePair[bool](SearchAttributeKey.for_bool("FailedStage"), False),
                )
            ),
        ),
        spec=ScheduleSpec(
            intervals=[ScheduleIntervalSpec(every=timedelta(hours=12))],
            jitter=timedelta(hours=1),
        ),
    )
    # Equality is by value; the action records the Temporal type name, not the function.
    assert isinstance(schedule.action, ScheduleActionStartWorkflow)
    assert schedule.action.workflow == "BackupWorkflow"


# Temporal's default converter warns about serializing Pydantic models; the
# payload it produces is what main sent and is asserted below.
@pytest.mark.filterwarnings("ignore:If you're using Pydantic v2:UserWarning")
@pytest.mark.filterwarnings("ignore:The `dict` method is deprecated")
@pytest.mark.asyncio
async def test_schedule_device_serializes_to_the_golden_temporal_schedule_proto(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    """The wire form Temporal receives matches main, including policy defaults and payloads.

    The package converter is the one main's service converter re-exported, so
    no service import is needed. Gzip output embeds a timestamp, so the input
    payload is compared after decompression rather than byte for byte.
    """
    _, schedule = await created_schedule(client, "device-1")
    temporal_client = cast(
        Client, SimpleNamespace(data_converter=get_data_converter(), namespace="default")
    )

    proto = await schedule._to_proto(temporal_client)

    start_workflow = proto.action.start_workflow
    (compressed_input,) = start_workflow.input.payloads
    assert dict(compressed_input.metadata) == {"encoding": b"binary/gzip"}
    assert readable_payload(Payload.FromString(gzip.decompress(compressed_input.data))) == {
        "metadata": {"encoding": "json/plain"},
        "data": {
            "device_id": "device-1",
            "intended_config_commit_id": None,
            "suppress_drift_notification": False,
            "terminate_on_failure": False,
            "trigger": "SCHEDULED",
            "user": "nv-config-manager-temporal",
            "user_domain": None,
            "workflow_id": None,
        },
    }
    assert {
        name: readable_payload(payload)
        for name, payload in start_workflow.search_attributes.indexed_fields.items()
    } == {
        "User": {
            "metadata": {"encoding": "json/plain", "type": "Keyword"},
            "data": "nv-config-manager-temporal",
        },
        "ReadRoles": {
            "metadata": {"encoding": "json/plain", "type": "KeywordList"},
            "data": ["a-reader", "z-reader"],
        },
        "ExecuteRoles": {
            "metadata": {"encoding": "json/plain", "type": "KeywordList"},
            "data": ["a-executor", "z-executor"],
        },
        "PendingApproval": {"metadata": {"encoding": "json/plain", "type": "Bool"}, "data": False},
        "FailedStage": {"metadata": {"encoding": "json/plain", "type": "Bool"}, "data": False},
    }
    start_workflow.ClearField("input")
    start_workflow.ClearField("search_attributes")
    assert MessageToDict(proto) == {
        "spec": {"interval": [{"interval": "43200s"}], "jitter": "3600s"},
        "action": {
            "startWorkflow": {
                "workflowId": "12345678-1234-5678-1234-567812345678",
                "workflowType": {"name": "BackupWorkflow"},
                "taskQueue": {"name": "default-task-queue"},
                "workflowExecutionTimeout": "1800s",
                "priority": {},
            }
        },
        "policies": {
            "overlapPolicy": "SCHEDULE_OVERLAP_POLICY_SKIP",
            "catchupWindow": "31536000s",
        },
        "state": {},
    }


@pytest.mark.asyncio
async def test_missing_rbac_configuration_skips_schedule_creation(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    client: Mock,
) -> None:
    scheduler_runtime.workflow_roles.return_value = None

    with caplog.at_level(logging.ERROR, logger=backup_module.__name__):
        await BackupScheduler().schedule_device("device-1", client)

    client.create_schedule.assert_not_awaited()
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.ERROR, f"No RBAC configuration found for {BackupWorkflow.__name__}")
    ]


@pytest.mark.parametrize(
    ("read_roles", "execute_roles", "expected_read_roles", "expected_execute_roles"),
    [
        pytest.param(
            {"z-reader", "a-reader"},
            {"z-executor", "a-executor"},
            ["a-reader", "z-reader"],
            ["a-executor", "z-executor"],
            id="populated",
        ),
        pytest.param(set(), {"executor"}, [], ["executor"], id="empty-read-roles"),
        pytest.param({"reader"}, set(), ["reader"], [], id="admin-only-execute"),
        pytest.param(set(), set(), [], [], id="both-empty"),
    ],
)
@pytest.mark.asyncio
async def test_configured_rbac_creates_schedule_with_sorted_role_lists(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    read_roles: set[str],
    execute_roles: set[str],
    expected_read_roles: list[str],
    expected_execute_roles: list[str],
) -> None:
    scheduler_runtime.workflow_roles.return_value = SchedulerWorkflowRoles(
        read_roles=frozenset(read_roles),
        execute_roles=frozenset(execute_roles),
    )

    await BackupScheduler().schedule_device("device-1", client)

    client.create_schedule.assert_awaited_once()
    schedule_id, schedule = client.create_schedule.await_args.args
    assert schedule_id == "backup-device-1"
    search_attributes = {
        pair.key.name: pair.value for pair in schedule.action.typed_search_attributes
    }
    assert search_attributes["ReadRoles"] == expected_read_roles
    assert search_attributes["ExecuteRoles"] == expected_execute_roles


@pytest.mark.asyncio
async def test_reconciliation_adds_and_removes_only_the_set_difference(
    monkeypatch: pytest.MonkeyPatch,
    configured_runtimes: None,
    client: Mock,
) -> None:
    scheduler = BackupScheduler()
    monkeypatch.setattr(scheduler, "temporal_client", AsyncMock(return_value=client))
    monkeypatch.setattr(
        scheduler,
        "devices_to_schedule",
        AsyncMock(return_value={"device-1", "device-2"}),
    )
    monkeypatch.setattr(
        scheduler,
        "scheduled_devices",
        AsyncMock(return_value={"device-2", "device-3"}),
    )
    events: list[str] = []
    schedule_device = AsyncMock(side_effect=lambda *args: events.append("create"))
    unschedule_device = AsyncMock(side_effect=lambda *args: events.append("delete"))
    realign_schedules = AsyncMock(side_effect=lambda *args: events.append("realign"))
    monkeypatch.setattr(scheduler, "schedule_device", schedule_device)
    monkeypatch.setattr(scheduler, "unschedule_device", unschedule_device)
    monkeypatch.setattr(scheduler, "realign_schedules", realign_schedules)

    await scheduler.reconcile_schedules()

    schedule_device.assert_awaited_once_with("device-1", client)
    unschedule_device.assert_awaited_once_with("device-3", client)
    # Only retained schedules are jitter-aligned, after create and delete.
    realign_schedules.assert_awaited_once_with(client, frozenset({"backup-device-2"}))
    assert events == ["create", "delete", "realign"]


@pytest.mark.asyncio
async def test_desired_device_failure_leaves_existing_schedules_unchanged_and_retries_later(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.side_effect = DCIMConnectivityError("unavailable")
    scheduler_runtime.sleep.side_effect = asyncio.CancelledError
    client.list_schedules = AsyncMock(return_value=async_schedule_listing("backup-device-1"))

    with (
        caplog.at_level(logging.ERROR, logger=backup_module.__name__),
        pytest.raises(asyncio.CancelledError),
    ):
        await BackupScheduler().run()

    scheduler_runtime.temporal_client.assert_awaited_once_with()
    builtin_runtime.desired_backup_devices.assert_awaited_once_with()
    client.list_schedules.assert_not_awaited()
    client.create_schedule.assert_not_awaited()
    client.workflow_service.describe_schedule.assert_not_awaited()
    scheduler_runtime.sleep.assert_awaited_once_with(600)
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (
            logging.ERROR,
            "Error querying desired backup devices from the configured DCIM, "
            "leaving schedules unchanged.",
        )
    ]


@pytest.mark.asyncio
async def test_cancellation_during_reconciliation_stops_without_sleep(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
) -> None:
    builtin_runtime.desired_backup_devices.side_effect = asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await BackupScheduler().run()

    scheduler_runtime.sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_unexpected_non_dcim_failure_propagates(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
) -> None:
    scheduler_runtime.temporal_client.side_effect = RuntimeError("Temporal unavailable")

    with pytest.raises(RuntimeError, match="Temporal unavailable"):
        await BackupScheduler().run()

    scheduler_runtime.sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancellation_during_sleep_propagates_after_successful_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
) -> None:
    scheduler = BackupScheduler()
    reconcile = AsyncMock()
    monkeypatch.setattr(scheduler, "reconcile_schedules", reconcile)
    scheduler_runtime.sleep.side_effect = asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await scheduler.run()

    reconcile.assert_awaited_once_with()
    scheduler_runtime.sleep.assert_awaited_once_with(600)


@pytest.mark.asyncio
async def test_run_fails_before_reconciliation_without_scheduler_runtime(
    builtin_runtime: BackupMocks,
) -> None:
    with pytest.raises(SchedulerRuntimeNotConfiguredError, match="configure_scheduler_runtime"):
        await BackupScheduler().run()

    builtin_runtime.desired_backup_devices.assert_not_awaited()


@pytest.mark.usefixtures("builtin_runtime")
def test_builtin_runtime_carries_the_backup_schedule_jitter() -> None:
    assert get_builtin_scheduler_runtime().backup_schedule_jitter == timedelta(minutes=60)


@pytest.mark.asyncio
async def test_run_fails_before_reconciliation_without_backup_runtime(
    scheduler_runtime: SchedulerMocks,
) -> None:
    with pytest.raises(
        BuiltinSchedulerRuntimeNotConfiguredError,
        match="configure_builtin_scheduler_runtime",
    ):
        await BackupScheduler().run()

    scheduler_runtime.temporal_client.assert_not_awaited()
    scheduler_runtime.workflow_roles.assert_not_called()
    scheduler_runtime.sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_each_cycle_connects_once_before_querying_desired_devices(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    events: list[str] = []
    cycles = 0

    async def connect() -> Mock:
        events.append("connect")
        return client

    async def desired_devices() -> set[str]:
        events.append("desired-devices")
        return {"device-1"}

    async def list_schedules() -> AsyncMock:
        events.append("list-schedules")
        return async_schedule_listing()

    async def create_schedule(*args: object, **kwargs: object) -> None:
        events.append("create-schedule")

    def workflow_roles(name: str) -> SchedulerWorkflowRoles:
        events.append(f"workflow-roles:{name}")
        return SchedulerWorkflowRoles(read_roles=frozenset(), execute_roles=frozenset())

    async def sleep(seconds: float) -> None:
        nonlocal cycles
        events.append(f"sleep:{seconds}")
        cycles += 1
        if cycles == 2:
            raise asyncio.CancelledError

    scheduler_runtime.temporal_client.side_effect = connect
    scheduler_runtime.workflow_roles.side_effect = workflow_roles
    scheduler_runtime.sleep.side_effect = sleep
    builtin_runtime.desired_backup_devices.side_effect = desired_devices
    client.list_schedules = AsyncMock(side_effect=list_schedules)
    client.create_schedule = AsyncMock(side_effect=create_schedule)

    with pytest.raises(asyncio.CancelledError):
        await BackupScheduler().run()

    one_cycle = [
        "connect",
        "desired-devices",
        "list-schedules",
        "workflow-roles:BackupWorkflow",
        "create-schedule",
        "sleep:600",
    ]
    assert events == one_cycle * 2
    assert scheduler_runtime.temporal_client.await_count == 2
    assert builtin_runtime.desired_backup_devices.await_count == 2


@pytest.mark.asyncio
async def test_new_schedule_uses_runtime_jitter_without_phase_or_memo(
    scheduler_runtime: SchedulerMocks,
    client: Mock,
) -> None:
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=AsyncMock(return_value=set()),
            backup_schedule_jitter=timedelta(minutes=630),
        )
    )

    schedule_id, schedule = await created_schedule(client, "device-1")

    assert schedule_id == "backup-device-1"
    assert schedule.spec.jitter == timedelta(minutes=630)
    assert schedule.spec.intervals == [ScheduleIntervalSpec(every=timedelta(hours=12))]
    assert schedule.spec.intervals[0].offset is None
    assert client.create_schedule.await_args.kwargs == {}


@pytest.mark.asyncio
async def test_successful_create_starts_a_new_schedule_update_budget(
    configured_runtimes: None,
    client: Mock,
) -> None:
    scheduler = BackupScheduler()
    schedule_id = "backup-device-1"
    scheduler._jitter_recheck_after[schedule_id] = 1.0
    scheduler._jitter_update_attempts[schedule_id] = 3

    created = await scheduler.schedule_device("device-1", client)

    assert created is True
    assert schedule_id not in scheduler._jitter_recheck_after
    assert schedule_id not in scheduler._jitter_update_attempts


@pytest.mark.asyncio
async def test_collision_during_create_is_not_an_overwrite(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    client.create_schedule.side_effect = ScheduleAlreadyRunningError()
    scheduler = BackupScheduler()
    schedule_id = "backup-device-1"
    scheduler._jitter_recheck_after[schedule_id] = 1.0
    scheduler._jitter_update_attempts[schedule_id] = 3

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        created = await scheduler.schedule_device("device-1", client)

    assert created is False
    client.create_schedule.assert_awaited_once()
    client.workflow_service.describe_schedule.assert_not_awaited()
    client.workflow_service.delete_schedule.assert_not_awaited()
    assert scheduler._jitter_recheck_after[schedule_id] == 1.0
    assert scheduler._jitter_update_attempts[schedule_id] == 3
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.WARNING, ALREADY_EXISTS_WARNING.format(schedule_id=schedule_id))
    ]


@pytest.mark.asyncio
async def test_create_collision_is_managed_on_the_next_inventory(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    listings = iter([async_schedule_listing(), async_schedule_listing("backup-device-1")])
    client.list_schedules = AsyncMock(side_effect=lambda: next(listings))
    client.create_schedule.side_effect = ScheduleAlreadyRunningError()
    install_descriptions(client, {"backup-device-1": description()})
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    client.create_schedule.assert_awaited_once()
    client.workflow_service.update_schedule.assert_not_awaited()


def delete_request(schedule_id: str) -> DeleteScheduleRequest:
    return DeleteScheduleRequest(
        namespace="default", schedule_id=schedule_id, identity="test-identity"
    )


@pytest.mark.asyncio
async def test_unschedule_deletes_reserved_schedule_without_reading_its_action(
    configured_runtimes: None,
    client: Mock,
) -> None:
    install_descriptions(
        client,
        {"backup-device-1": description(action_proto(workflow_type="OtherWorkflow"))},
    )

    await BackupScheduler().unschedule_device("device-1", client)

    client.workflow_service.describe_schedule.assert_not_awaited()
    client.workflow_service.delete_schedule.assert_awaited_once_with(
        delete_request("backup-device-1"), retry=False
    )


@pytest.mark.asyncio
async def test_unschedule_treats_not_found_on_delete_as_already_gone(
    configured_runtimes: None,
    client: Mock,
) -> None:
    install_descriptions(client, {"backup-device-1": description()})
    client.workflow_service.delete_schedule.side_effect = rpc_error(RPCStatusCode.NOT_FOUND)

    await BackupScheduler().unschedule_device("device-1", client)

    client.workflow_service.delete_schedule.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", TRANSIENT_STATUSES)
async def test_unschedule_defers_transient_delete_failures_to_a_later_reconciliation(
    configured_runtimes: None,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    install_descriptions(client, {"backup-device-1": description()})
    client.workflow_service.delete_schedule.side_effect = rpc_error(status)

    await BackupScheduler().unschedule_device("device-1", client)

    # One attempt only: transport retries are disabled for raw mutations.
    client.workflow_service.delete_schedule.assert_awaited_once_with(
        delete_request("backup-device-1"), retry=False
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", NON_TRANSIENT_STATUSES)
async def test_unschedule_propagates_a_non_transient_failure_for_a_reserved_schedule(
    configured_runtimes: None,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    install_descriptions(client, {"backup-device-1": description()})
    client.workflow_service.delete_schedule.side_effect = rpc_error(status)

    with pytest.raises(RPCError) as raised:
        await BackupScheduler().unschedule_device("device-1", client)

    assert raised.value.status == status
    client.workflow_service.delete_schedule.assert_awaited_once()


JITTER_60 = timedelta(minutes=60)
JITTER_630 = timedelta(minutes=630)
REALIGN_ID = "backup-device-1"


def use_jitter(builtin_runtime: BackupMocks, jitter: timedelta) -> None:
    """Reconfigure the built-in runtime with another jitter, keeping its device provider."""
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=builtin_runtime.desired_backup_devices,
            backup_schedule_jitter=jitter,
        )
    )


def with_jitter(schedule: SchedulePb, jitter: timedelta) -> SchedulePb:
    """A copy of ``schedule`` whose schedule-wide jitter is ``jitter``."""
    copy = SchedulePb()
    copy.CopyFrom(schedule)
    copy.spec.jitter.FromTimedelta(jitter)
    return copy


def operator_schedule(jitter: timedelta) -> SchedulePb:
    """A built-in schedule after an operator changed everything except its jitter."""
    schedule = schedule_proto(jitter)
    spec = schedule.spec
    phased = spec.interval.add()
    phased.interval.FromTimedelta(timedelta(hours=6))
    phased.phase.FromTimedelta(timedelta(minutes=17))
    spec.structured_calendar.add(hour=[Range(start=3)], minute=[Range(start=30)], comment="night")
    spec.calendar.add(hour="4", minute="15", comment="operator")
    spec.exclude_structured_calendar.add(day_of_week=[Range(start=0)])
    spec.exclude_calendar.add(day_of_week="6")
    spec.start_time.FromDatetime(datetime(2026, 1, 1, tzinfo=UTC))
    spec.end_time.FromDatetime(datetime(2027, 1, 1, tzinfo=UTC))
    spec.timezone_name = "America/Denver"
    start_workflow = schedule.action.start_workflow
    start_workflow.workflow_id = "operator-workflow-id"
    start_workflow.workflow_execution_timeout.FromTimedelta(timedelta(minutes=30))
    schedule.policies.overlap_policy = ScheduleOverlapPolicy.SCHEDULE_OVERLAP_POLICY_SKIP
    schedule.policies.catchup_window.FromTimedelta(timedelta(days=365))
    schedule.policies.pause_on_failure = True
    schedule.policies.keep_original_workflow_id = True
    schedule.state.paused = True
    schedule.state.notes = "paused for maintenance"
    schedule.state.limited_actions = True
    schedule.state.remaining_actions = 5
    return schedule


def update_request(
    schedule_id: str, schedule: SchedulePb, conflict_token: bytes
) -> UpdateScheduleRequest:
    return UpdateScheduleRequest(
        namespace="default",
        schedule_id=schedule_id,
        schedule=schedule,
        conflict_token=conflict_token,
        identity="test-identity",
        request_id=GOLDEN_WORKFLOW_ID,
    )


def sent_jitters(client: Mock) -> list[timedelta]:
    return [
        call.args[0].schedule.spec.jitter.ToTimedelta()
        for call in client.workflow_service.update_schedule.await_args_list
    ]


def test_realignment_bounds_are_fixed() -> None:
    assert BackupScheduler.REALIGNMENT_CONCURRENCY == 10
    assert BackupScheduler.MAX_UNCONFIRMED_JITTER_UPDATES == 3


@pytest.mark.parametrize(
    ("current", "configured"),
    [
        pytest.param(JITTER_60, JITTER_630, id="60-to-630"),
        pytest.param(JITTER_630, JITTER_60, id="630-to-60"),
    ],
)
def test_realigned_schedule_replaces_only_the_schedule_wide_jitter(
    current: timedelta, configured: timedelta
) -> None:
    original = operator_schedule(current)
    snapshot = SchedulePb()
    snapshot.CopyFrom(original)

    realigned = realigned_schedule(original, configured)

    assert realigned is not None
    assert realigned.spec.jitter.ToTimedelta() == configured
    assert realigned == with_jitter(snapshot, configured)
    assert original == snapshot


def test_realigned_schedule_preserves_every_non_jitter_field() -> None:
    original = operator_schedule(JITTER_60)

    realigned = realigned_schedule(original, JITTER_630)

    assert realigned is not None
    spec = realigned.spec
    assert [
        (interval.interval.ToTimedelta(), interval.phase.ToTimedelta())
        for interval in spec.interval
    ] == [(timedelta(hours=12), timedelta()), (timedelta(hours=6), timedelta(minutes=17))]
    assert list(spec.structured_calendar) == list(original.spec.structured_calendar)
    assert list(spec.calendar) == list(original.spec.calendar)
    assert list(spec.exclude_structured_calendar) == list(original.spec.exclude_structured_calendar)
    assert list(spec.exclude_calendar) == list(original.spec.exclude_calendar)
    assert spec.start_time.ToDatetime(UTC) == datetime(2026, 1, 1, tzinfo=UTC)
    assert spec.end_time.ToDatetime(UTC) == datetime(2027, 1, 1, tzinfo=UTC)
    assert spec.timezone_name == "America/Denver"
    assert realigned.state.paused
    assert realigned.state.notes == "paused for maintenance"
    assert realigned.state.limited_actions
    assert realigned.state.remaining_actions == 5
    assert realigned.action == original.action
    assert realigned.action.start_workflow.input == original.action.start_workflow.input
    assert realigned.action.start_workflow.workflow_execution_timeout.ToTimedelta() == timedelta(
        minutes=30
    )
    assert realigned.policies == original.policies


@pytest.mark.parametrize("jitter", [JITTER_60, JITTER_630])
def test_realigned_schedule_is_none_when_the_jitter_already_matches(jitter: timedelta) -> None:
    assert realigned_schedule(operator_schedule(jitter), jitter) is None


@pytest.mark.asyncio
async def test_jitter_update_copies_the_latest_description_with_its_token_and_never_retries(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    latest = operator_schedule(JITTER_60)
    descriptions = install_descriptions(
        client,
        {REALIGN_ID: description(schedule=latest, conflict_token=b"latest-token")},
    )

    await BackupScheduler().realign_schedules(client, frozenset({REALIGN_ID}))

    descriptions[REALIGN_ID].assert_awaited_once_with()
    client.workflow_service.update_schedule.assert_awaited_once_with(
        update_request(REALIGN_ID, with_jitter(latest, JITTER_630), b"latest-token"),
        retry=False,
    )
    request = client.workflow_service.update_schedule.await_args.args[0]
    # Search attributes are left unset so Temporal keeps them; memos cannot be updated.
    assert not request.HasField("search_attributes")


@pytest.mark.asyncio
async def test_operator_added_intervals_keep_their_phases_and_only_jitter_changes(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_60)
    latest = schedule_proto(JITTER_630)
    for every, phase in ((timedelta(hours=8), timedelta(minutes=5)), (timedelta(days=1), None)):
        added = latest.spec.interval.add()
        added.interval.FromTimedelta(every)
        if phase is not None:
            added.phase.FromTimedelta(phase)
    install_descriptions(client, {REALIGN_ID: description(schedule=latest)})

    await BackupScheduler().realign_schedules(client, frozenset({REALIGN_ID}))

    request = client.workflow_service.update_schedule.await_args.args[0]
    assert list(request.schedule.spec.interval) == list(latest.spec.interval)
    assert request.schedule == with_jitter(latest, JITTER_60)


@pytest.mark.asyncio
async def test_retained_schedule_with_matching_jitter_is_not_updated(
    configured_runtimes: None,
    client: Mock,
) -> None:
    descriptions = install_descriptions(client, {REALIGN_ID: description()})

    await BackupScheduler().realign_schedules(client, frozenset({REALIGN_ID}))

    descriptions[REALIGN_ID].assert_awaited_once_with()
    client.workflow_service.update_schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_arbitrary_reserved_schedule_action_does_not_block_jitter_update(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    latest = schedule_proto(JITTER_60, action_proto(workflow_type="OtherWorkflow"))
    latest.action.start_workflow.search_attributes.indexed_fields["User"].data = b"not JSON"
    raw = description(schedule=latest, conflict_token=b"latest-token")
    with pytest.raises(RuntimeError, match="could not be converted"):
        ScheduleDescription._from_proto(REALIGN_ID, raw, get_data_converter())
    client.get_schedule_handle.return_value.describe = AsyncMock(
        side_effect=lambda: ScheduleDescription._from_proto(REALIGN_ID, raw, get_data_converter())
    )
    client.workflow_service.describe_schedule.return_value = raw

    await BackupScheduler().realign_schedules(client, frozenset({REALIGN_ID}))

    client.get_schedule_handle.assert_not_called()
    client.workflow_service.describe_schedule.assert_awaited_once_with(
        DescribeScheduleRequest(namespace="default", schedule_id=REALIGN_ID), retry=True
    )
    client.workflow_service.update_schedule.assert_awaited_once_with(
        update_request(REALIGN_ID, with_jitter(latest, JITTER_630), b"latest-token"),
        retry=False,
    )


@pytest.mark.asyncio
async def test_reconciliation_describes_reserved_schedule_and_updates_with_latest_token(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(return_value=async_schedule_listing(REALIGN_ID))
    descriptions = install_descriptions(
        client,
        {REALIGN_ID: description(conflict_token=b"latest-token")},
    )

    await BackupScheduler().reconcile_schedules()

    descriptions[REALIGN_ID].assert_awaited_once_with()
    client.create_schedule.assert_not_awaited()
    client.workflow_service.delete_schedule.assert_not_awaited()
    client.workflow_service.update_schedule.assert_awaited_once_with(
        update_request(REALIGN_ID, schedule_proto(JITTER_630), b"latest-token"), retry=False
    )


@pytest.mark.asyncio
async def test_only_the_first_successful_reconciliation_checks_every_retained_schedule(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.side_effect = [
        DCIMConnectivityError("unavailable"),
        {"device-1", "device-2"},
        {"device-1", "device-2"},
    ]
    client.list_schedules = AsyncMock(
        side_effect=lambda: async_schedule_listing("backup-device-1", "backup-device-2")
    )
    descriptions = install_descriptions(
        client,
        {
            "backup-device-1": description(),
            "backup-device-2": description(),
        },
    )
    scheduler = BackupScheduler()

    with pytest.raises(DCIMConnectivityError):
        await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    # The failed pass checked nothing; the first successful pass checked every
    # retained schedule; with nothing pending, later passes check none.
    assert descriptions["backup-device-1"].await_count == 1
    assert descriptions["backup-device-2"].await_count == 1
    client.workflow_service.update_schedule.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", TRANSIENT_STATUSES)
async def test_transient_describe_failure_keeps_the_jitter_update_pending(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                rpc_error(status),
                description(schedule=schedule_proto(JITTER_60)),
                description(schedule=schedule_proto(JITTER_630)),
            ]
        },
    )
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    await scheduler.realign_schedules(client, retained)
    client.workflow_service.update_schedule.assert_not_awaited()

    await scheduler.realign_schedules(client, retained)
    assert sent_jitters(client) == [JITTER_630]

    await scheduler.realign_schedules(client, retained)
    await scheduler.realign_schedules(client, retained)
    assert descriptions[REALIGN_ID].await_count == 3
    assert sent_jitters(client) == [JITTER_630]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", TRANSIENT_STATUSES)
async def test_transient_update_failure_keeps_the_jitter_update_pending(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                description(schedule=schedule_proto(JITTER_60), conflict_token=b"first"),
                description(schedule=schedule_proto(JITTER_60), conflict_token=b"second"),
                description(schedule=schedule_proto(JITTER_630)),
            ]
        },
    )
    client.workflow_service.update_schedule.side_effect = [rpc_error(status), None]
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    for _ in range(4):
        await scheduler.realign_schedules(client, retained)

    # Each attempt re-describes and uses that description's token, once, without retries.
    calls = client.workflow_service.update_schedule.await_args_list
    assert [call.args[0].conflict_token for call in calls] == [b"first", b"second"]
    assert all(call.kwargs == {"retry": False} for call in calls)
    assert descriptions[REALIGN_ID].await_count == 3


@pytest.mark.asyncio
async def test_conflict_token_mismatch_keeps_the_jitter_update_pending(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                description(schedule=schedule_proto(JITTER_60), conflict_token=b"first"),
                description(schedule=schedule_proto(JITTER_60), conflict_token=b"second"),
                description(schedule=schedule_proto(JITTER_630)),
            ]
        },
    )
    client.workflow_service.update_schedule.side_effect = [
        rpc_error(RPCStatusCode.FAILED_PRECONDITION, "mismatched conflict token"),
        None,
    ]
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    for _ in range(4):
        await scheduler.realign_schedules(client, retained)

    calls = client.workflow_service.update_schedule.await_args_list
    assert [call.args[0].conflict_token for call in calls] == [b"first", b"second"]
    assert all(call.kwargs == {"retry": False} for call in calls)
    assert descriptions[REALIGN_ID].await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("status", TRANSIENT_STATUSES)
async def test_transient_update_failures_count_toward_the_update_cap(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    """A transient failure may follow delivery, so it is counted like an acknowledged request."""
    now = 0.0
    monkeypatch.setattr(backup_module, "monotonic", lambda: now)
    use_jitter(builtin_runtime, JITTER_630)
    descriptions = install_descriptions(
        client, {REALIGN_ID: description(schedule=schedule_proto(JITTER_60))}
    )
    client.workflow_service.update_schedule.side_effect = rpc_error(status)
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        for _ in range(5):
            await scheduler.realign_schedules(client, retained)
        now = backup_module._CACHE_REVALIDATION_SECONDS
        await scheduler.realign_schedules(client, retained)

    assert client.workflow_service.update_schedule.await_count == 3
    assert descriptions[REALIGN_ID].await_count == 5
    assert caplog.records[-1].getMessage() == (
        f"Schedule {REALIGN_ID} still has jitter 1:00:00 after 3 update requests; "
        "deferring its jitter update until the scheduler restarts."
    )


@pytest.mark.asyncio
async def test_settled_schedule_replacement_is_revalidated_and_realigned(
    fixed_workflow_id: str,
    monkeypatch: pytest.MonkeyPatch,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    now = 0.0
    monkeypatch.setattr(backup_module, "monotonic", lambda: now)
    use_jitter(builtin_runtime, JITTER_630)
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(return_value=async_schedule_listing(REALIGN_ID))
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                description(schedule=schedule_proto(JITTER_630)),
                description(
                    schedule=schedule_proto(JITTER_60),
                    conflict_token=b"replacement",
                    creation_time=(1_770_000_001, 0),
                ),
            ]
        },
    )
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()
    assert descriptions[REALIGN_ID].await_count == 1

    now = backup_module._CACHE_REVALIDATION_SECONDS
    await scheduler.reconcile_schedules()

    assert descriptions[REALIGN_ID].await_count == 2
    client.workflow_service.update_schedule.assert_awaited_once_with(
        update_request(REALIGN_ID, schedule_proto(JITTER_630), b"replacement"),
        retry=False,
    )


@pytest.mark.asyncio
async def test_periodic_revalidation_leaves_unchanged_custom_jitter_untouched(
    monkeypatch: pytest.MonkeyPatch,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    now = 0.0
    monkeypatch.setattr(backup_module, "monotonic", lambda: now)
    configured = timedelta(minutes=90)
    use_jitter(builtin_runtime, configured)
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                description(schedule=schedule_proto(configured)),
                description(schedule=schedule_proto(configured)),
            ]
        },
    )
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    await scheduler.realign_schedules(client, retained)
    now = backup_module._CACHE_REVALIDATION_SECONDS
    await scheduler.realign_schedules(client, retained)

    assert descriptions[REALIGN_ID].await_count == 2
    client.workflow_service.update_schedule.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", NON_TRANSIENT_STATUSES)
async def test_non_transient_update_failure_propagates_to_the_scheduler_host(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(return_value=async_schedule_listing(REALIGN_ID))
    install_descriptions(client, {REALIGN_ID: description(schedule=schedule_proto(JITTER_60))})
    client.workflow_service.update_schedule.side_effect = rpc_error(status)
    # Fail instead of looping forever if the status were retried as transient.
    scheduler_runtime.sleep.side_effect = AssertionError("the scheduler kept reconciling")

    with pytest.raises(RPCError) as raised:
        await BackupScheduler().run()

    assert raised.value.status == status
    client.workflow_service.update_schedule.assert_awaited_once()
    scheduler_runtime.sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_other_schedules_finish_before_a_non_transient_update_failure_propagates(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    install_descriptions(
        client,
        {
            "backup-device-1": description(schedule=schedule_proto(JITTER_60)),
            "backup-device-2": description(schedule=schedule_proto(JITTER_60)),
        },
    )

    async def update_schedule(request: UpdateScheduleRequest, *, retry: bool) -> None:
        if request.schedule_id == "backup-device-1":
            raise rpc_error(RPCStatusCode.INVALID_ARGUMENT)

    client.workflow_service.update_schedule.side_effect = update_schedule

    with pytest.raises(RPCError):
        await BackupScheduler().realign_schedules(
            client, frozenset({"backup-device-1", "backup-device-2"})
        )

    assert {
        call.args[0].schedule_id for call in client.workflow_service.update_schedule.await_args_list
    } == {"backup-device-1", "backup-device-2"}


@pytest.mark.asyncio
async def test_acknowledged_update_stays_pending_until_a_fresh_describe_confirms_it(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                description(schedule=schedule_proto(JITTER_60)),
                description(schedule=schedule_proto(JITTER_630)),
            ]
        },
    )
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    await scheduler.realign_schedules(client, retained)
    assert sent_jitters(client) == [JITTER_630]

    with caplog.at_level(logging.INFO, logger=backup_module.__name__):
        await scheduler.realign_schedules(client, retained)
    assert any(
        REALIGN_ID in record.getMessage() and "confirmed" in record.getMessage()
        for record in caplog.records
    )

    await scheduler.realign_schedules(client, retained)
    assert descriptions[REALIGN_ID].await_count == 2
    assert sent_jitters(client) == [JITTER_630]


@pytest.mark.asyncio
async def test_unconfirmed_updates_stop_after_three_requests_and_defer_until_restart(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    # Every update is acknowledged but dropped, as after concurrent operator edits.
    descriptions = install_descriptions(
        client, {REALIGN_ID: description(schedule=schedule_proto(JITTER_60))}
    )
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        for _ in range(5):
            await scheduler.realign_schedules(client, retained)

    assert sent_jitters(client) == [JITTER_630] * 3
    assert descriptions[REALIGN_ID].await_count == 4
    assert [record.getMessage() for record in caplog.records] == [
        f"Schedule {REALIGN_ID} still has jitter 1:00:00 after 3 update requests; "
        "deferring its jitter update until the scheduler restarts."
    ]

    # A restarted scheduler starts with a fresh budget.
    await BackupScheduler().realign_schedules(client, retained)
    assert sent_jitters(client) == [JITTER_630] * 4


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", [False, True], ids=["same-incarnation", "replacement"])
@pytest.mark.parametrize("read_fails", [False, True], ids=["readable", "failed-read"])
async def test_capped_schedule_budget_follows_the_creation_time(
    monkeypatch: pytest.MonkeyPatch,
    builtin_runtime: BackupMocks,
    client: Mock,
    replacement: bool,
    read_fails: bool,
) -> None:
    now = 0.0
    monkeypatch.setattr(backup_module, "monotonic", lambda: now)
    use_jitter(builtin_runtime, JITTER_630)
    old_schedule = schedule_proto(JITTER_60)
    old = description(schedule=old_schedule, conflict_token=b"reused-token")
    current_schedule = operator_schedule(JITTER_60) if replacement else old_schedule
    current = description(
        schedule=current_schedule,
        conflict_token=b"reused-token" if replacement else b"edited-token",
        # Creation timestamps may differ only below datetime's microsecond precision.
        creation_time=(old.info.create_time.seconds, old.info.create_time.nanos + int(replacement)),
    )
    outcomes: list[DescribeScheduleResponse | Exception] = [old] * 4
    if read_fails:
        outcomes.append(rpc_error(RPCStatusCode.UNAVAILABLE))
    outcomes.append(current)
    descriptions = install_descriptions(client, {REALIGN_ID: outcomes})
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    for _ in range(4):
        await scheduler.realign_schedules(client, retained)
    assert client.workflow_service.update_schedule.await_count == 3

    now = backup_module._CACHE_REVALIDATION_SECONDS
    if read_fails:
        await scheduler.realign_schedules(client, retained)
        assert client.workflow_service.update_schedule.await_count == 3
    await scheduler.realign_schedules(client, retained)

    assert descriptions[REALIGN_ID].await_count == len(outcomes)
    calls = client.workflow_service.update_schedule.await_args_list
    assert len(calls) == (4 if replacement else 3)
    if replacement:
        request = calls[-1].args[0]
        assert request.conflict_token == b"reused-token"
        assert request.schedule == with_jitter(current_schedule, JITTER_630)


UNREADABLE_MESSAGE = (
    "Backup schedule {} could not be read; checking its jitter again on a later pass."
)
DESCRIBE_FAILURES = [
    *NON_TRANSIENT_STATUSES,
    pytest.param(RuntimeError("describe crashed"), id="unexpected-error"),
]


def describe_failure(failure: RPCStatusCode | Exception) -> Exception:
    return failure if isinstance(failure, Exception) else rpc_error(failure)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", DESCRIBE_FAILURES)
async def test_unreadable_schedule_stays_pending_and_is_updated_once_readable(
    caplog: pytest.LogCaptureFixture,
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    failure: RPCStatusCode | Exception,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(side_effect=lambda: async_schedule_listing(REALIGN_ID))
    stale = schedule_proto(JITTER_60)
    descriptions = install_descriptions(
        client,
        {
            REALIGN_ID: [
                describe_failure(failure),  # schedule description cannot be read
                description(schedule=stale, conflict_token=b"recovered"),
                description(schedule=schedule_proto(JITTER_630)),
            ]
        },
    )
    scheduler = BackupScheduler()

    with caplog.at_level(logging.INFO, logger=backup_module.__name__):
        await scheduler.reconcile_schedules()
    client.workflow_service.update_schedule.assert_not_awaited()
    messages = [record.getMessage() for record in caplog.records]
    assert UNREADABLE_MESSAGE.format(REALIGN_ID) in messages

    await scheduler.reconcile_schedules()
    client.workflow_service.update_schedule.assert_awaited_once_with(
        update_request(REALIGN_ID, with_jitter(stale, JITTER_630), b"recovered"), retry=False
    )

    # Confirmed on the next pass, then settled.
    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()
    assert descriptions[REALIGN_ID].await_count == 3
    client.workflow_service.update_schedule.assert_awaited_once()
    client.workflow_service.delete_schedule.assert_not_awaited()
    client.create_schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_schedule_in_raw_response_stays_pending(
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    install_descriptions(
        client,
        {REALIGN_ID: [DescribeScheduleResponse(), description(schedule=schedule_proto(JITTER_60))]},
    )
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    await scheduler.realign_schedules(client, retained)
    client.workflow_service.update_schedule.assert_not_awaited()

    await scheduler.realign_schedules(client, retained)
    assert sent_jitters(client) == [JITTER_630]


@pytest.mark.asyncio
async def test_not_found_on_raw_describe_discards_the_update_budget(
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    stale = description(schedule=schedule_proto(JITTER_60))
    install_descriptions(
        client,
        {REALIGN_ID: [stale, rpc_error(RPCStatusCode.NOT_FOUND), stale]},
    )
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    await scheduler.realign_schedules(client, retained)
    assert scheduler._jitter_update_attempts[REALIGN_ID] == 1

    await scheduler.realign_schedules(client, retained)
    assert sent_jitters(client) == [JITTER_630]
    assert REALIGN_ID not in scheduler._jitter_update_attempts
    assert REALIGN_ID not in scheduler._jitter_update_creation_times

    await scheduler.realign_schedules(client, retained)
    assert sent_jitters(client) == [JITTER_630, JITTER_630]
    assert scheduler._jitter_update_attempts[REALIGN_ID] == 1


@pytest.mark.asyncio
async def test_update_to_a_schedule_deleted_after_describe_is_dropped(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    descriptions = install_descriptions(
        client, {REALIGN_ID: description(schedule=schedule_proto(JITTER_60))}
    )
    client.workflow_service.update_schedule.side_effect = rpc_error(RPCStatusCode.NOT_FOUND)
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})
    scheduler._jitter_recheck_after[REALIGN_ID] = 0.0
    scheduler._jitter_update_attempts[REALIGN_ID] = 1

    await scheduler.realign_schedules(client, retained)
    assert REALIGN_ID not in scheduler._jitter_recheck_after
    assert REALIGN_ID not in scheduler._jitter_update_attempts

    await scheduler.realign_schedules(client, retained)

    assert client.workflow_service.update_schedule.await_count == 2
    assert descriptions[REALIGN_ID].await_count == 2


@pytest.mark.asyncio
async def test_jitter_checks_and_updates_run_at_most_ten_at_a_time(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    in_flight = peak = 0

    async def describe(
        request: DescribeScheduleRequest, *, retry: bool
    ) -> DescribeScheduleResponse:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        for _ in range(3):
            await asyncio.sleep(0)
        return description(schedule=schedule_proto(JITTER_60))

    async def update_schedule(request: UpdateScheduleRequest, *, retry: bool) -> None:
        nonlocal in_flight
        for _ in range(3):
            await asyncio.sleep(0)
        in_flight -= 1

    client.workflow_service.describe_schedule.side_effect = describe
    client.workflow_service.update_schedule.side_effect = update_schedule
    retained = frozenset(f"backup-device-{index}" for index in range(25))

    await BackupScheduler().realign_schedules(client, retained)

    assert peak == 10
    assert in_flight == 0
    assert client.workflow_service.update_schedule.await_count == 25


@pytest.mark.asyncio
async def test_device_removed_while_pending_stops_updates_and_is_deleted(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    use_jitter(builtin_runtime, JITTER_630)
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(side_effect=lambda: async_schedule_listing(REALIGN_ID))
    descriptions = install_descriptions(
        client, {REALIGN_ID: description(schedule=schedule_proto(JITTER_60))}
    )
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    assert sent_jitters(client) == [JITTER_630]

    builtin_runtime.desired_backup_devices.return_value = set()
    await scheduler.reconcile_schedules()
    # No jitter update or describe while removed; deletion uses the reserved ID directly.
    assert sent_jitters(client) == [JITTER_630]
    client.workflow_service.delete_schedule.assert_awaited_once_with(
        delete_request(REALIGN_ID), retry=False
    )
    assert descriptions[REALIGN_ID].await_count == 1

    # Re-added before restart (the mocked delete left it listed): it is
    # rechecked from a fresh describe and its still-old jitter is updated.
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    await scheduler.reconcile_schedules()

    assert sent_jitters(client) == [JITTER_630, JITTER_630]
    assert descriptions[REALIGN_ID].await_count == 2


@pytest.mark.asyncio
async def test_settled_schedule_that_stops_being_retained_is_rechecked_when_retained_again(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    descriptions = install_descriptions(client, {REALIGN_ID: description()})
    scheduler = BackupScheduler()
    retained = frozenset({REALIGN_ID})

    await scheduler.realign_schedules(client, retained)
    await scheduler.realign_schedules(client, retained)
    assert descriptions[REALIGN_ID].await_count == 1

    # For example, the device left the desired set and its delete failed transiently.
    await scheduler.realign_schedules(client, frozenset())
    await scheduler.realign_schedules(client, retained)
    await scheduler.realign_schedules(client, retained)

    assert descriptions[REALIGN_ID].await_count == 2
    client.workflow_service.update_schedule.assert_not_awaited()


@pytest.mark.asyncio
async def test_schedules_created_by_this_process_are_not_jitter_checked_once_retained(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    listings = iter([async_schedule_listing(), async_schedule_listing(REALIGN_ID)])
    client.list_schedules = AsyncMock(side_effect=lambda: next(listings))
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    client.create_schedule.assert_awaited_once()
    client.workflow_service.describe_schedule.assert_not_awaited()
    client.workflow_service.update_schedule.assert_not_awaited()
