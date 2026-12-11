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
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from google.protobuf.duration_pb2 import Duration
from google.protobuf.json_format import MessageToDict
from google.protobuf.timestamp_pb2 import Timestamp
from nv_config_manager_dcim import DCIMConnectivityError
from temporalio.api.common import v1 as common_pb
from temporalio.api.common.v1 import Payload
from temporalio.api.schedule import v1 as schedule_pb
from temporalio.api.taskqueue import v1 as taskqueue_pb
from temporalio.api.workflow import v1 as workflow_pb
from temporalio.api.workflowservice import v1 as workflowservice_pb
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleSpec,
)
from temporalio.common import SearchAttributeKey, SearchAttributePair, TypedSearchAttributes
from temporalio.service import RPCError, RPCStatusCode

from nv_config_manager_workflows.converter import get_data_converter
from nv_config_manager_workflows.scheduler_identity import BACKUP_SCHEDULE_PREFIX
from nv_config_manager_workflows.schedulers import backup as backup_module
from nv_config_manager_workflows.schedulers import runtime as runtime_module
from nv_config_manager_workflows.schedulers.backup import (
    SCHEDULER_USER,
    BackupScheduler,
    ScheduleInventory,
)
from nv_config_manager_workflows.schedulers.runtime import (
    BuiltinSchedulerRuntime,
    BuiltinSchedulerRuntimeNotConfiguredError,
    SchedulerRuntime,
    SchedulerRuntimeNotConfiguredError,
    SchedulerWorkflowRoles,
    configure_builtin_scheduler_runtime,
    configure_scheduler_runtime,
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
    temporal_client.create_schedule = AsyncMock()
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
            distribute_backup_schedules=True,
        )
    )
    return mocks


@pytest.fixture
def configured_runtimes(scheduler_runtime: SchedulerMocks, builtin_runtime: BackupMocks) -> None:
    """Configure both runtimes for tests that only need them to be present."""


def schedule_listing_entry(
    schedule_id: str, memo: dict[str, object] | None = None
) -> SimpleNamespace:
    if memo is None:
        memo = {"nv_config_manager_scheduler": "builtin.backup"}

    async def memo_value(key: str, default: object) -> object:
        return memo.get(key, default)

    return SimpleNamespace(
        id=schedule_id,
        memo=AsyncMock(return_value=memo),
        memo_value=AsyncMock(side_effect=memo_value),
    )


def async_schedule_listing(*schedule_ids: str) -> AsyncMock:
    listing = AsyncMock()
    listing.__aiter__.return_value = [schedule_listing_entry(value) for value in schedule_ids]
    return listing


def async_schedule_entries(*entries: SimpleNamespace) -> AsyncMock:
    listing = AsyncMock()
    listing.__aiter__.return_value = list(entries)
    return listing


def test_scheduler_preserves_backup_schedule_names_and_cadence() -> None:
    assert BackupScheduler.scheduler_identity == "builtin.backup"
    assert BACKUP_SCHEDULE_PREFIX == "backup-"
    assert BackupScheduler.INTERVAL == timedelta(hours=12)
    assert BackupScheduler.JITTER == timedelta(hours=1)
    assert BackupScheduler.EXECUTION_TIMEOUT == timedelta(minutes=30)
    assert BackupScheduler.RECONCILIATION_INTERVAL_SECONDS == 600


def test_device_spec_has_no_offset_when_distribution_is_disabled() -> None:
    assert BackupScheduler.spec_for("device-1", distribute=False) == ScheduleSpec(
        intervals=[ScheduleIntervalSpec(every=timedelta(hours=12))],
        jitter=timedelta(hours=1),
    )


def test_device_spec_offsets_the_shared_cadence_by_a_stable_device_hash() -> None:
    assert BackupScheduler.spec_for("device-1", distribute=True) == ScheduleSpec(
        intervals=[
            ScheduleIntervalSpec(every=timedelta(hours=12), offset=timedelta(seconds=12620))
        ],
        jitter=timedelta(hours=1),
    )


def test_device_offsets_keep_each_backup_inside_its_interval_window() -> None:
    devices = [str(UUID(int=index)) for index in range(1440)]
    offsets = [
        BackupScheduler.spec_for(device, distribute=True).intervals[0].offset or timedelta(0)
        for device in devices
    ]

    # The latest start is offset plus the full jitter; the backup may then run
    # until its execution timeout, which must still end by the next boundary.
    latest_end = timedelta(hours=1, minutes=30)
    assert all(offset + latest_end <= timedelta(hours=12) for offset in offsets)
    assert {int(offset.total_seconds() // 3600) for offset in offsets} == set(range(11))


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
async def test_schedule_inventory_uses_the_ownership_memo_without_describing(
    configured_runtimes: None,
    client: Mock,
) -> None:
    listing = AsyncMock()
    listing.__aiter__.return_value = [
        schedule_listing_entry(
            "backup-device-1", {"nv_config_manager_scheduler": "builtin.backup"}
        ),
        schedule_listing_entry(
            "backup-device-2", {"nv_config_manager_scheduler": "user.scheduler"}
        ),
        schedule_listing_entry("inventory-device-3"),
    ]
    client.list_schedules = AsyncMock(return_value=listing)

    inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory.managed_ids == {"backup-device-1"}
    assert inventory.occupied_ids == {"backup-device-2"}
    client.get_schedule_handle.assert_not_called()


LEGACY_BACKUP_DEVICE = "11111111-1111-1111-1111-111111111111"
PLUGIN_SCHEDULE_LISTING = (
    f"backup-{LEGACY_BACKUP_DEVICE}",
    "backup.sync:device-2",
    "backups.sync:device-3",
    "acme.backup-sync:dev1",
    "builtin.other:device-4",
)


@pytest.mark.asyncio
async def test_schedule_inventory_ignores_plugin_schedule_ids(
    configured_runtimes: None,
    client: Mock,
) -> None:
    listing = AsyncMock()
    listing.__aiter__.return_value = [
        schedule_listing_entry(
            f"backup-{LEGACY_BACKUP_DEVICE}",
            {"nv_config_manager_scheduler": "builtin.backup"},
        ),
        *(schedule_listing_entry(schedule_id) for schedule_id in PLUGIN_SCHEDULE_LISTING[1:]),
    ]
    client.list_schedules = AsyncMock(return_value=listing)

    inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory.managed_ids == {f"backup-{LEGACY_BACKUP_DEVICE}"}
    assert inventory.occupied_ids == set()


@pytest.mark.asyncio
async def test_reconciliation_never_deletes_plugin_schedule_ids(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    listing = AsyncMock()
    listing.__aiter__.return_value = [
        schedule_listing_entry(
            f"backup-{LEGACY_BACKUP_DEVICE}",
            {"nv_config_manager_scheduler": "builtin.backup"},
        ),
        *(schedule_listing_entry(schedule_id) for schedule_id in PLUGIN_SCHEDULE_LISTING[1:]),
    ]
    client.list_schedules = AsyncMock(return_value=listing)
    FakeSchedules(client, {f"backup-{LEGACY_BACKUP_DEVICE}": legacy_schedule()})
    builtin_runtime.desired_backup_devices.return_value = set()

    await BackupScheduler().reconcile_schedules()

    # Only the legacy backup schedule is removed; plugins named "backup" or
    # "backups", and plugin schedulers such as "acme.backup-sync", keep their
    # schedules because their IDs do not start with "backup-".
    client.get_schedule_handle.assert_called_once_with(f"backup-{LEGACY_BACKUP_DEVICE}")
    client.create_schedule.assert_not_awaited()


DEVICE_IDS_WITH_SEPARATOR = ("site:dev1", "1abc.d:x", "tools.sync:device-2")


@pytest.mark.asyncio
@pytest.mark.parametrize("device_id", DEVICE_IDS_WITH_SEPARATOR)
async def test_schedule_inventory_preserves_device_ids_with_separators(
    configured_runtimes: None,
    client: Mock,
    device_id: str,
) -> None:
    listing = AsyncMock()
    listing.__aiter__.return_value = [
        schedule_listing_entry(
            f"backup-{device_id}", {"nv_config_manager_scheduler": "builtin.backup"}
        )
    ]
    client.list_schedules = AsyncMock(return_value=listing)

    inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory.managed_ids == {f"backup-{device_id}"}
    assert inventory.occupied_ids == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("device_id", DEVICE_IDS_WITH_SEPARATOR)
async def test_device_id_with_separator_is_created_once_across_reconciliations(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    device_id: str,
) -> None:
    created: list[str] = []

    async def create_schedule(schedule_id: str, schedule: Schedule, **kwargs: object) -> None:
        created.append(schedule_id)

    client.create_schedule = AsyncMock(side_effect=create_schedule)

    async def list_schedules() -> AsyncMock:
        listing = AsyncMock()
        listing.__aiter__.return_value = [
            schedule_listing_entry(schedule_id, {"nv_config_manager_scheduler": "builtin.backup"})
            for schedule_id in created
        ]
        return listing

    client.list_schedules = AsyncMock(side_effect=list_schedules)
    builtin_runtime.desired_backup_devices.return_value = {device_id, "device-1"}
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    assert sorted(created) == sorted([f"backup-{device_id}", "backup-device-1"])
    client.get_schedule_handle.assert_not_called()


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
    return schedule_id, schedule


def readable_payload(payload: Payload) -> dict[str, object]:
    """Render a JSON payload as text so a golden can be written as a literal."""
    return {
        "metadata": {key: value.decode() for key, value in payload.metadata.items()},
        "data": json.loads(payload.data),
    }


def text_payload(value: str) -> Payload:
    return Payload(metadata={"encoding": b"json/plain"}, data=json.dumps(value).encode())


def ownership_memo(owner: str = "builtin.backup", **extra: Payload) -> common_pb.Memo:
    return common_pb.Memo(
        fields={
            "nv_config_manager_scheduler": text_payload(owner),
            **extra,
        }
    )


@pytest.mark.asyncio
async def test_schedule_device_creates_the_golden_temporal_schedule(
    fixed_workflow_id: str,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    """The whole Schedule must equal the one main's service-owned scheduler created.

    The expected value is transcribed with literals from
    ``main:src/nv_config_manager/temporal/ngc/schedulers/backup.py``, plus the
    per-device interval offset, so that a change to any scheduler constant
    fails here instead of moving the golden.
    Temporal's ``Schedule``, ``ScheduleActionStartWorkflow``, ``ScheduleSpec``,
    ``ScheduleIntervalSpec`` and ``TypedSearchAttributes`` are value-comparing
    dataclasses, and the action stores the workflow as its registered type name.
    """
    schedule_id, schedule = await created_schedule(client, "device-1")

    scheduler_runtime.workflow_roles.assert_called_once_with("BackupWorkflow")
    assert schedule_id == "backup-device-1"
    assert client.create_schedule.await_args.kwargs == {
        "memo": {"nv_config_manager_scheduler": "builtin.backup"}
    }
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
            intervals=[
                ScheduleIntervalSpec(every=timedelta(hours=12), offset=timedelta(seconds=12620))
            ],
            jitter=timedelta(hours=1),
        ),
    )
    # Equality is by value; the action records the Temporal type name, not the function.
    assert isinstance(schedule.action, ScheduleActionStartWorkflow)
    assert schedule.action.workflow == "BackupWorkflow"


@pytest.mark.asyncio
async def test_schedule_device_uses_the_runtime_distribution_mode(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=builtin_runtime.desired_backup_devices,
            distribute_backup_schedules=False,
        )
    )

    _, schedule = await created_schedule(client, "device-1")

    assert schedule.spec == ScheduleSpec(
        intervals=[ScheduleIntervalSpec(every=timedelta(hours=12))],
        jitter=timedelta(hours=1),
    )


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
        "spec": {"interval": [{"interval": "43200s", "phase": "12620s"}], "jitter": "3600s"},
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
    builtin_runtime: BackupMocks,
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
async def test_unschedule_device_deletes_the_stable_schedule_id(
    configured_runtimes: None, client: Mock
) -> None:
    fake = FakeSchedules(
        client,
        {"backup-device-1": legacy_schedule()},
    )

    await BackupScheduler().unschedule_device("device-1", client)

    client.get_schedule_handle.assert_called_once_with("backup-device-1")
    client.workflow_service.delete_schedule.assert_awaited_once_with(
        workflowservice_pb.DeleteScheduleRequest(
            namespace="default", schedule_id="backup-device-1", identity="scheduler@test"
        ),
        retry=False,
    )
    assert fake.deleted == ["backup-device-1"]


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
        "schedule_inventory",
        AsyncMock(
            return_value=ScheduleInventory(
                managed_ids={"backup-device-2", "backup-device-3"},
                occupied_ids=set(),
            )
        ),
    )
    schedule_device = AsyncMock()
    unschedule_device = AsyncMock()
    realign_schedules = AsyncMock(return_value=set())
    monkeypatch.setattr(scheduler, "schedule_device", schedule_device)
    monkeypatch.setattr(scheduler, "unschedule_device", unschedule_device)
    monkeypatch.setattr(scheduler, "realign_schedules", realign_schedules)

    await scheduler.reconcile_schedules()

    schedule_device.assert_awaited_once_with("device-1", client)
    unschedule_device.assert_awaited_once_with("device-3", client)
    realign_schedules.assert_awaited_once_with({"device-2"}, client)


def _hours(hours: float) -> Duration:
    return Duration(seconds=int(hours * 3600))


def legacy_schedule(
    execution_timeout: timedelta = timedelta(minutes=30),
    interval: Sequence[schedule_pb.IntervalSpec] = (schedule_pb.IntervalSpec(interval=_hours(12)),),
    workflow_name: str = "BackupWorkflow",
    task_queue: str = "default-task-queue",
    scheduler_user: str | None = SCHEDULER_USER,
) -> schedule_pb.Schedule:
    """Return a schedule created before the offset, paused by an operator with an end time."""
    timeout = Duration()
    timeout.FromTimedelta(execution_timeout)
    search_attributes = common_pb.SearchAttributes()
    if scheduler_user is not None:
        search_attributes.indexed_fields[USER_SEARCH_ATTRIBUTE].CopyFrom(
            Payload(
                metadata={"encoding": b"json/plain", "type": b"Keyword"},
                data=json.dumps(scheduler_user).encode(),
            )
        )
    return schedule_pb.Schedule(
        spec=schedule_pb.ScheduleSpec(
            interval=interval,
            jitter=_hours(1),
            end_time=Timestamp(seconds=1798761600),
        ),
        action=schedule_pb.ScheduleAction(
            start_workflow=workflow_pb.NewWorkflowExecutionInfo(
                workflow_id="wf",
                workflow_type=common_pb.WorkflowType(name=workflow_name),
                task_queue=taskqueue_pb.TaskQueue(name=task_queue),
                workflow_execution_timeout=timeout,
                search_attributes=search_attributes,
            )
        ),
        state=schedule_pb.ScheduleState(paused=True, notes="operator pause"),
    )


def device_1_schedule(execution_timeout: timedelta = timedelta(minutes=30)) -> schedule_pb.Schedule:
    """Return legacy_schedule already at device-1's 12,620-second offset."""
    return legacy_schedule(
        execution_timeout,
        interval=[schedule_pb.IntervalSpec(interval=_hours(12), phase=Duration(seconds=12620))],
    )


class FakeSchedules:
    """Describe raw schedules and apply UpdateSchedule requests the way Temporal does."""

    def __init__(
        self,
        client: Mock,
        schedules: dict[str, schedule_pb.Schedule],
        memos: dict[str, common_pb.Memo] | None = None,
    ) -> None:
        self.client = client
        self.schedules = schedules
        self.memos = (
            {schedule_id: ownership_memo() for schedule_id in schedules} if memos is None else memos
        )
        self.requests: list[workflowservice_pb.UpdateScheduleRequest] = []
        self.described: list[str] = []
        self.deleted: list[str] = []
        self.errors: dict[str, RPCStatusCode] = {}
        self.update_errors: dict[str, RPCStatusCode] = {}
        self.delete_errors: dict[str, RPCStatusCode] = {}
        # Updates Temporal drops, as when an operator changed the schedule in between.
        self.conflicting: set[str] = set()
        self.in_flight = 0
        self.max_in_flight = 0
        client.namespace = "default"
        client.identity = "scheduler@test"
        client.data_converter = get_data_converter()
        client.get_schedule_handle.side_effect = self.handle_for
        client.workflow_service.update_schedule = AsyncMock(side_effect=self.update_schedule)
        client.workflow_service.delete_schedule = AsyncMock(side_effect=self.delete_schedule)

    @property
    def updated_ids(self) -> list[str]:
        return [request.schedule_id for request in self.requests]

    def handle_for(self, schedule_id: str) -> Mock:
        async def describe() -> SimpleNamespace:
            self.described.append(schedule_id)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            try:
                await asyncio.sleep(0)
                if schedule_id in self.errors:
                    raise RPCError("rpc failed", self.errors[schedule_id], b"")
                raw_description = workflowservice_pb.DescribeScheduleResponse(
                    schedule=self.schedules[schedule_id],
                    memo=self.memos.get(schedule_id, common_pb.Memo()),
                    conflict_token=f"token-{schedule_id}".encode(),
                )

                async def memo_value(key: str, default: object) -> object:
                    return await self.client.data_converter._decode_memo_field(
                        raw_description.memo,
                        key,
                        default,
                        None,
                    )

                return SimpleNamespace(
                    raw_description=raw_description,
                    memo_value=AsyncMock(side_effect=memo_value),
                )
            finally:
                self.in_flight -= 1

        handle = Mock()
        handle.describe = AsyncMock(side_effect=describe)
        return handle

    async def update_schedule(
        self, request: workflowservice_pb.UpdateScheduleRequest, retry: bool = False
    ) -> None:
        self.requests.append(request)
        if request.schedule_id in self.update_errors:
            raise RPCError("update failed", self.update_errors[request.schedule_id], b"")
        if request.schedule_id not in self.conflicting:
            self.schedules[request.schedule_id] = request.schedule
            if request.HasField("memo"):
                self.memos[request.schedule_id] = request.memo

    async def delete_schedule(
        self, request: workflowservice_pb.DeleteScheduleRequest, retry: bool = False
    ) -> None:
        if request.schedule_id in self.delete_errors:
            raise RPCError("delete failed", self.delete_errors[request.schedule_id], b"")
        self.deleted.append(request.schedule_id)


@pytest.mark.asyncio
async def test_schedule_inventory_uses_markers_and_strict_legacy_adoption(
    configured_runtimes: None,
    client: Mock,
) -> None:
    valid_legacy = "backup-valid-legacy"
    unrelated_workflow = "backup-unrelated-workflow"
    wrong_task_queue = "backup-wrong-task-queue"
    missing_scheduler_user = "backup-missing-scheduler-user"
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(
            schedule_listing_entry(
                "backup-marked", {"nv_config_manager_scheduler": "builtin.backup"}
            ),
            schedule_listing_entry(
                "backup-other-owner", {"nv_config_manager_scheduler": "plugin.backup"}
            ),
            schedule_listing_entry(valid_legacy, {}),
            schedule_listing_entry(unrelated_workflow, {}),
            schedule_listing_entry(wrong_task_queue, {}),
            schedule_listing_entry(missing_scheduler_user, {}),
            schedule_listing_entry("inventory-device", {}),
        )
    )
    fake = FakeSchedules(
        client,
        {
            valid_legacy: legacy_schedule(),
            unrelated_workflow: legacy_schedule(workflow_name="InventoryWorkflow"),
            wrong_task_queue: legacy_schedule(task_queue="operator-task-queue"),
            missing_scheduler_user: legacy_schedule(scheduler_user=None),
        },
        memos={},
    )

    scheduler = BackupScheduler()
    inventory = await scheduler.schedule_inventory(client)
    cached_inventory = await scheduler.schedule_inventory(client)

    assert inventory.managed_ids == {"backup-marked", valid_legacy}
    assert cached_inventory == inventory
    assert inventory.occupied_ids == {
        "backup-other-owner",
        unrelated_workflow,
        wrong_task_queue,
        missing_scheduler_user,
    }
    assert fake.described == [
        valid_legacy,
        unrelated_workflow,
        wrong_task_queue,
        missing_scheduler_user,
        unrelated_workflow,
        wrong_task_queue,
        missing_scheduler_user,
    ]


@pytest.mark.asyncio
async def test_inventory_accepts_the_live_marker_when_an_unmarked_listing_is_stale(
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-device-1"
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(schedule_listing_entry(schedule_id, {}))
    )
    FakeSchedules(client, {schedule_id: legacy_schedule(scheduler_user=None)})

    inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory == ScheduleInventory(managed_ids={schedule_id}, occupied_ids=set())


@pytest.mark.asyncio
@pytest.mark.parametrize("loss", ["missing-from-list", "deleted"])
async def test_inventory_rechecks_unmarked_id_after_loss_of_a_cached_legacy_schedule(
    configured_runtimes: None,
    client: Mock,
    loss: str,
) -> None:
    schedule_id = "backup-device-1"
    unmarked_listing = async_schedule_entries(schedule_listing_entry(schedule_id, {}))
    client.list_schedules = AsyncMock(return_value=unmarked_listing)
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()}, memos={})
    scheduler = BackupScheduler()
    assert (await scheduler.schedule_inventory(client)).managed_ids == {schedule_id}

    if loss == "missing-from-list":
        client.list_schedules.return_value = async_schedule_entries()
        assert (await scheduler.schedule_inventory(client)).managed_ids == set()
        client.list_schedules.return_value = unmarked_listing
    else:
        await scheduler.unschedule_device("device-1", client)
        assert fake.deleted == [schedule_id]

    fake.schedules[schedule_id] = legacy_schedule(scheduler_user=None)
    assert (await scheduler.schedule_inventory(client)).occupied_ids == {schedule_id}


@pytest.mark.asyncio
async def test_schedule_inventory_decodes_only_the_ownership_memo_field(
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-user-owned"
    entry = schedule_listing_entry(schedule_id, {})
    entry.memo.side_effect = KeyError("unrelated codec")
    client.list_schedules = AsyncMock(return_value=async_schedule_entries(entry))
    unrelated_memo = common_pb.Memo(
        fields={
            "user-field": Payload(
                metadata={"encoding": b"unknown/codec"},
                data=b"opaque",
            )
        }
    )
    fake = FakeSchedules(
        client,
        {schedule_id: legacy_schedule(workflow_name="UserWorkflow")},
        memos={schedule_id: unrelated_memo},
    )

    inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory == ScheduleInventory(managed_ids=set(), occupied_ids={schedule_id})
    entry.memo.assert_not_awaited()
    entry.memo_value.assert_awaited_once()
    assert fake.described == [schedule_id]


@pytest.mark.asyncio
async def test_schedule_inventory_treats_an_undecodable_owner_as_occupied(
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-undecodable-owner"
    entry = schedule_listing_entry(schedule_id, {})
    entry.memo_value.side_effect = KeyError("unknown codec")
    client.list_schedules = AsyncMock(return_value=async_schedule_entries(entry))

    inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory == ScheduleInventory(
        managed_ids=set(), occupied_ids={schedule_id}, unclassified_ids={schedule_id}
    )
    client.get_schedule_handle.assert_not_called()


@pytest.mark.asyncio
async def test_schedule_inventory_treats_not_found_as_absent(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-deleted-user-schedule"
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(schedule_listing_entry(schedule_id, {}))
    )
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()}, memos={})
    fake.errors[schedule_id] = RPCStatusCode.NOT_FOUND

    with caplog.at_level(logging.INFO, logger=backup_module.__name__):
        inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory == ScheduleInventory(managed_ids=set(), occupied_ids=set())
    assert fake.described == [schedule_id]
    assert [record.getMessage() for record in caplog.records] == [
        f"Backup schedule {schedule_id} disappeared during ownership inventory."
    ]


@pytest.mark.asyncio
async def test_schedule_inventory_skips_transient_describe_errors_safely(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-temporarily-unavailable"
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(schedule_listing_entry(schedule_id, {}))
    )
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()}, memos={})
    fake.errors[schedule_id] = RPCStatusCode.UNAVAILABLE

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory == ScheduleInventory(
        managed_ids=set(), occupied_ids={schedule_id}, unclassified_ids={schedule_id}
    )
    assert fake.described == [schedule_id]
    assert [record.getMessage() for record in caplog.records] == [
        f"Temporal error describing backup schedule {schedule_id} during ownership "
        "inventory; leaving it unchanged this cycle: rpc failed"
    ]


@pytest.mark.asyncio
async def test_schedule_inventory_fails_closed_on_non_transient_describe_errors(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
) -> None:
    denied_id = "backup-denied"
    managed_id = "backup-managed"
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(
            schedule_listing_entry(denied_id, {}),
            schedule_listing_entry(managed_id),
        )
    )
    fake = FakeSchedules(client, {denied_id: legacy_schedule()}, memos={})
    fake.errors[denied_id] = RPCStatusCode.PERMISSION_DENIED

    with caplog.at_level(logging.ERROR, logger=backup_module.__name__):
        inventory = await BackupScheduler().schedule_inventory(client)

    assert inventory == ScheduleInventory(
        managed_ids={managed_id}, occupied_ids={denied_id}, unclassified_ids={denied_id}
    )
    assert fake.described == [denied_id]
    assert [record.getMessage() for record in caplog.records] == [
        f"Failed to describe backup schedule {denied_id} during ownership inventory; "
        "leaving it unchanged this cycle"
    ]


@pytest.mark.asyncio
async def test_inventory_prunes_legacy_ownership_cache_on_every_listing(
    configured_runtimes: None,
    client: Mock,
) -> None:
    kept_id = "backup-kept"
    marked_id = "backup-marked"
    gone_id = "backup-gone"
    unmarked = async_schedule_entries(
        schedule_listing_entry(kept_id, {}),
        schedule_listing_entry(marked_id, {}),
        schedule_listing_entry(gone_id, {}),
    )
    client.list_schedules = AsyncMock(return_value=unmarked)
    FakeSchedules(
        client,
        {schedule_id: legacy_schedule() for schedule_id in (kept_id, marked_id, gone_id)},
        memos={},
    )
    scheduler = BackupScheduler()
    await scheduler.schedule_inventory(client)
    assert scheduler._legacy_managed_ids == {kept_id, marked_id, gone_id}

    client.list_schedules.return_value = async_schedule_entries(
        schedule_listing_entry(kept_id, {}),
        schedule_listing_entry(marked_id),
    )
    inventory = await scheduler.schedule_inventory(client)

    assert inventory.managed_ids == {kept_id, marked_id}
    assert scheduler._legacy_managed_ids == {kept_id}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("memo", "expected"),
    [
        (
            {"nv_config_manager_scheduler": "someone.else"},
            "is occupied by a schedule this scheduler does not own",
        ),
        ({}, "could not be classified as scheduler-owned"),
    ],
    ids=["known-unowned", "unclassified"],
)
async def test_collision_warning_does_not_call_unclassified_ids_user_owned(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    memo: dict[str, object],
    expected: str,
) -> None:
    schedule_id = "backup-device-1"
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(
        side_effect=lambda: async_schedule_entries(schedule_listing_entry(schedule_id, memo))
    )
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()}, memos={})
    fake.errors[schedule_id] = RPCStatusCode.UNAVAILABLE

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        await BackupScheduler().reconcile_schedules()

    collision = [
        record.getMessage() for record in caplog.records if schedule_id in record.getMessage()
    ]
    assert any(expected in message for message in collision)
    assert not any("user-owned" in message for message in collision)
    client.create_schedule.assert_not_awaited()
    assert fake.requests == []
    assert fake.deleted == []


@pytest.mark.asyncio
async def test_recovered_legacy_schedule_enters_pending_realignment(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    schedule_id = "backup-device-1"
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(
        side_effect=lambda: async_schedule_entries(schedule_listing_entry(schedule_id, {}))
    )
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()}, memos={})
    fake.errors[schedule_id] = RPCStatusCode.UNAVAILABLE
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    del fake.errors[schedule_id]
    await scheduler.reconcile_schedules()

    assert fake.updated_ids == [schedule_id]
    assert MessageToDict(fake.schedules[schedule_id].spec) == REALIGNED_DEVICE_1_SPEC


@pytest.mark.asyncio
async def test_create_collision_is_left_for_the_next_inventory(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(return_value=async_schedule_entries())
    client.create_schedule.side_effect = ScheduleAlreadyRunningError

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        await BackupScheduler().reconcile_schedules()

    client.create_schedule.assert_awaited_once()
    assert [record.getMessage() for record in caplog.records] == [
        "Backup schedule backup-device-1 appeared before creation; leaving it "
        "unchanged until the next reconciliation."
    ]


@pytest.mark.asyncio
async def test_desired_occupied_schedule_is_not_described_or_created(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(
            schedule_listing_entry(
                "backup-device-1", {"nv_config_manager_scheduler": "someone.else"}
            )
        )
    )

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        await BackupScheduler().reconcile_schedules()

    client.get_schedule_handle.assert_not_called()
    client.create_schedule.assert_not_awaited()
    assert "backup-device-1" in caplog.text


@pytest.mark.asyncio
async def test_only_managed_undesired_schedules_are_deleted(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = set()
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(
            schedule_listing_entry(
                "backup-managed", {"nv_config_manager_scheduler": "builtin.backup"}
            ),
            schedule_listing_entry(
                "backup-user-owned", {"nv_config_manager_scheduler": "someone.else"}
            ),
        )
    )
    fake = FakeSchedules(client, {"backup-managed": legacy_schedule()})

    await BackupScheduler().reconcile_schedules()

    assert fake.described == ["backup-managed"]
    assert fake.deleted == ["backup-managed"]
    assert fake.requests == []


@pytest.mark.asyncio
async def test_update_reverifies_ownership_from_the_latest_description(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(
        client,
        {"backup-device-1": legacy_schedule(workflow_name="UserWorkflow")},
        memos={},
    )

    await BackupScheduler().reconcile_schedules()

    assert fake.described == ["backup-device-1"]
    assert fake.requests == []


@pytest.mark.asyncio
async def test_delete_reverifies_ownership_from_the_latest_description(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = set()
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(
        client,
        {"backup-device-1": legacy_schedule(workflow_name="UserWorkflow")},
        memos={},
    )

    await BackupScheduler().reconcile_schedules()

    assert fake.described == ["backup-device-1"]
    assert fake.deleted == []


def undecodable_owner_memo() -> common_pb.Memo:
    """Return a memo whose ownership field uses a codec the converter cannot decode."""
    return common_pb.Memo(
        fields={
            "nv_config_manager_scheduler": Payload(
                metadata={"encoding": b"unknown/codec"},
                data=b"opaque",
            )
        }
    )


_OCCUPIED_MESSAGE = (
    "Backup schedule backup-device-1 is no longer scheduler-owned; leaving it unchanged."
)
_UNCLASSIFIED_MESSAGE = (
    "Backup schedule backup-device-1 ownership could not be classified; leaving it unchanged."
)


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["update", "delete"])
@pytest.mark.parametrize(
    ("memos", "expected"),
    [
        ({"backup-device-1": undecodable_owner_memo()}, _UNCLASSIFIED_MESSAGE),
        (
            {"backup-device-1": ownership_memo("someone.else")},
            _OCCUPIED_MESSAGE,
        ),
        ({}, _OCCUPIED_MESSAGE),
    ],
    ids=["unclassified", "other-owner", "unmarked-unrelated"],
)
async def test_mutation_guards_distinguish_unclassified_from_occupied_ownership(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
    operation: str,
    memos: dict[str, common_pb.Memo],
    expected: str,
) -> None:
    schedule_id = "backup-device-1"
    # Without a memo, a foreign action signature is confirmed non-managed.
    schedule = legacy_schedule() if memos else legacy_schedule(workflow_name="UserWorkflow")
    fake = FakeSchedules(client, {schedule_id: schedule}, memos=memos)
    scheduler = BackupScheduler()

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        if operation == "update":
            assert await scheduler.realign_device("device-1", client) is False
        else:
            await scheduler.unschedule_device("device-1", client)

    assert fake.described == [schedule_id]
    assert fake.requests == []
    assert fake.deleted == []
    warnings = [
        record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert warnings == [expected]


@pytest.mark.asyncio
async def test_unschedule_treats_not_found_ownership_description_as_already_deleted(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-device-1"
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()})
    fake.errors[schedule_id] = RPCStatusCode.NOT_FOUND

    with caplog.at_level(logging.INFO, logger=backup_module.__name__):
        await BackupScheduler().unschedule_device("device-1", client)

    assert fake.described == [schedule_id]
    assert fake.deleted == []
    assert [record.getMessage() for record in caplog.records] == [
        "Removing backup schedule for device-1",
        f"Backup schedule {schedule_id} was already deleted.",
    ]


@pytest.mark.asyncio
async def test_unschedule_treats_not_found_delete_as_already_deleted(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-device-1"
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()})
    fake.delete_errors[schedule_id] = RPCStatusCode.NOT_FOUND

    with caplog.at_level(logging.INFO, logger=backup_module.__name__):
        await BackupScheduler().unschedule_device("device-1", client)

    assert fake.described == [schedule_id]
    assert [record.getMessage() for record in caplog.records] == [
        "Removing backup schedule for device-1",
        f"Backup schedule {schedule_id} was already deleted.",
    ]


@pytest.mark.asyncio
async def test_unschedule_logs_and_retains_other_delete_errors(
    caplog: pytest.LogCaptureFixture,
    configured_runtimes: None,
    client: Mock,
) -> None:
    schedule_id = "backup-device-1"
    scheduler = BackupScheduler()
    scheduler._legacy_managed_ids.add(schedule_id)
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()})
    fake.delete_errors[schedule_id] = RPCStatusCode.PERMISSION_DENIED

    with caplog.at_level(logging.ERROR, logger=backup_module.__name__):
        await scheduler.unschedule_device("device-1", client)

    assert fake.described == [schedule_id]
    assert fake.deleted == []
    assert [record.getMessage() for record in caplog.records] == [
        f"Failed to remove backup schedule {schedule_id}; leaving it for the next reconciliation"
    ]
    # The failure keeps the ID, so a later pass describes it again before deleting.
    assert schedule_id in scheduler._legacy_managed_ids


@pytest.mark.asyncio
async def test_unschedule_disables_sdk_retries_for_delete(
    configured_runtimes: None,
    client: Mock,
) -> None:
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})

    await BackupScheduler().unschedule_device("device-1", client)

    assert fake.deleted == ["backup-device-1"]
    (call,) = client.workflow_service.delete_schedule.await_args_list
    assert call.kwargs["retry"] is False


@pytest.mark.asyncio
async def test_non_transient_removal_error_does_not_stop_the_pass(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1", "device-2", "device-3")
    fake = FakeSchedules(
        client, {f"backup-device-{index}": legacy_schedule() for index in range(1, 4)}
    )
    fake.delete_errors["backup-device-2"] = RPCStatusCode.PERMISSION_DENIED

    await BackupScheduler().reconcile_schedules()

    assert fake.deleted == ["backup-device-3"]
    assert fake.updated_ids == ["backup-device-1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_stage", ["describe", "delete"])
@pytest.mark.parametrize("still_owned", [True, False], ids=["retained", "replaced"])
async def test_transient_removal_error_does_not_stop_the_pass_and_rechecks_ownership(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    failure_stage: str,
    still_owned: bool,
) -> None:
    failing_id = "backup-device-2"
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1", "device-2", "device-3")
    fake = FakeSchedules(
        client, {f"backup-device-{index}": legacy_schedule() for index in range(1, 4)}
    )
    errors = fake.errors if failure_stage == "describe" else fake.delete_errors
    errors[failing_id] = RPCStatusCode.UNAVAILABLE
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()

    assert fake.deleted == ["backup-device-3"]
    assert fake.updated_ids == ["backup-device-1"]
    assert fake.described.count(failing_id) == 1
    del errors[failing_id]
    client.list_schedules = listing("device-1", "device-2")
    if not still_owned:
        # A stale list marker must not authorize retrying an ambiguous delete.
        fake.schedules[failing_id] = legacy_schedule(scheduler_user=None)
        del fake.memos[failing_id]

    await scheduler.reconcile_schedules()

    assert fake.described.count(failing_id) == 2
    assert fake.deleted == (["backup-device-3", failing_id] if still_owned else ["backup-device-3"])
    assert fake.updated_ids == ["backup-device-1"]


@pytest.mark.asyncio
async def test_legacy_update_omits_memo_and_preserves_existing_memo(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(schedule_listing_entry("backup-device-1", {}))
    )
    fake = FakeSchedules(
        client,
        {"backup-device-1": legacy_schedule()},
        memos={"backup-device-1": common_pb.Memo(fields={"operator": text_payload("keep-me")})},
    )

    await BackupScheduler().reconcile_schedules()

    (request,) = fake.requests
    assert not request.HasField("memo")
    assert await client.data_converter._decode_memo(fake.memos["backup-device-1"]) == {
        "operator": "keep-me"
    }


@pytest.mark.asyncio
async def test_startup_realigns_distribution_in_both_directions(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})

    await BackupScheduler().reconcile_schedules()
    configure_builtin_scheduler_runtime(
        BuiltinSchedulerRuntime(
            desired_backup_devices=builtin_runtime.desired_backup_devices,
            distribute_backup_schedules=False,
        )
    )
    await BackupScheduler().reconcile_schedules()

    assert [request.schedule.spec.interval[0].phase.ToTimedelta() for request in fake.requests] == [
        timedelta(seconds=12620),
        timedelta(),
    ]


# Realignment replaces only the managed interval and the jitter, so the
# operator's end time from legacy_schedule survives.
REALIGNED_DEVICE_1_SPEC = {
    "interval": [{"interval": "43200s", "phase": "12620s"}],
    "jitter": "3600s",
    "endTime": "2027-01-01T00:00:00Z",
}


def assert_unchanged_outside_spec(
    schedule: schedule_pb.Schedule, described: schedule_pb.Schedule
) -> None:
    sent = schedule_pb.Schedule()
    sent.CopyFrom(schedule)
    sent.ClearField("spec")
    described.ClearField("spec")
    assert sent == described


def listing(*device_ids: str) -> AsyncMock:
    return AsyncMock(
        side_effect=lambda: async_schedule_listing(*(f"backup-{device}" for device in device_ids))
    )


@pytest.mark.asyncio
async def test_first_reconciliation_moves_kept_schedules_to_their_device_offset(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1", "device-2"}
    client.list_schedules = listing("device-1", "device-3")
    fake = FakeSchedules(
        client,
        {
            "backup-device-1": legacy_schedule(),
            "backup-device-3": legacy_schedule(),
        },
    )

    await BackupScheduler().reconcile_schedules()

    # device-2 is created with its offset and device-3 is deleted, so only the
    # kept device-1 schedule is realigned.
    (request,) = fake.requests
    assert request.namespace == "default"
    assert request.schedule_id == "backup-device-1"
    assert request.identity == "scheduler@test"
    assert request.request_id
    # The describe's conflict token makes Temporal drop the update if an
    # operator changed the schedule, such as pausing it, in between.
    assert request.conflict_token == b"token-backup-device-1"
    # Any later attempt must obtain its own ownership proof and conflict token.
    assert client.workflow_service.update_schedule.await_args.kwargs == {"retry": False}
    assert MessageToDict(request.schedule.spec) == REALIGNED_DEVICE_1_SPEC
    assert_unchanged_outside_spec(request.schedule, legacy_schedule())
    client.create_schedule.assert_awaited_once()
    assert client.create_schedule.await_args.args[0] == "backup-device-2"


@pytest.mark.asyncio
async def test_realignment_restores_the_execution_timeout_the_offset_assumes(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(
        client, {"backup-device-1": device_1_schedule(execution_timeout=timedelta(hours=2))}
    )

    await BackupScheduler().reconcile_schedules()

    # Temporal enforces the timeout stored on the schedule, so a schedule
    # created with another timeout is corrected even when its spec matches.
    (request,) = fake.requests
    start_workflow = request.schedule.action.start_workflow
    assert start_workflow.workflow_execution_timeout.ToTimedelta() == timedelta(minutes=30)
    assert MessageToDict(request.schedule.spec) == REALIGNED_DEVICE_1_SPEC
    assert_unchanged_outside_spec(request.schedule, legacy_schedule())


@pytest.mark.asyncio
async def test_realignment_skips_schedules_already_at_their_device_offset(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": device_1_schedule()})

    await BackupScheduler().reconcile_schedules()

    assert fake.described == ["backup-device-1"]
    assert fake.requests == []


@pytest.mark.parametrize("phase", [None, Duration()], ids=["omitted", "zero"])
def test_a_zero_offset_matches_whether_or_not_temporal_omits_the_phase(
    monkeypatch: pytest.MonkeyPatch, phase: Duration | None
) -> None:
    monkeypatch.setattr(
        BackupScheduler,
        "spec_for",
        classmethod(
            lambda cls, device_uuid, *, distribute: ScheduleSpec(
                intervals=[ScheduleIntervalSpec(every=timedelta(hours=12))],
                jitter=timedelta(hours=1),
            )
        ),
    )
    schedule = legacy_schedule(
        interval=[schedule_pb.IntervalSpec(interval=_hours(12), phase=phase)]
    )

    assert BackupScheduler.realigned_schedule("device-1", schedule, distribute=False) is None


def test_realignment_keeps_intervals_operators_added() -> None:
    schedule = legacy_schedule(
        interval=[
            schedule_pb.IntervalSpec(interval=_hours(6)),
            schedule_pb.IntervalSpec(interval=_hours(12)),
        ]
    )

    realigned = BackupScheduler.realigned_schedule("device-1", schedule, distribute=True)

    assert realigned is not None
    assert MessageToDict(realigned.spec)["interval"] == [
        {"interval": "21600s"},
        {"interval": "43200s", "phase": "12620s"},
    ]


def test_realignment_leaves_a_schedule_whose_cadence_an_operator_replaced() -> None:
    schedule = legacy_schedule(interval=[schedule_pb.IntervalSpec(interval=_hours(6))])

    assert BackupScheduler.realigned_schedule("device-1", schedule, distribute=True) is None


@pytest.mark.asyncio
async def test_realignment_confirms_each_update_once_and_then_stops(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.side_effect = [
        DCIMConnectivityError("unavailable"),
        {"device-1"},
        {"device-1"},
        {"device-1"},
    ]
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})
    scheduler = BackupScheduler()

    with pytest.raises(DCIMConnectivityError):
        await scheduler.reconcile_schedules()
    for _ in range(3):
        await scheduler.reconcile_schedules()

    # The first successful cycle updates the schedule, the next confirms
    # Temporal applied it, and later cycles leave it alone.
    assert fake.updated_ids == ["backup-device-1"]
    assert fake.described == ["backup-device-1", "backup-device-1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", ["missing", "unowned"])
async def test_ownership_loss_at_final_describe_resets_update_budget_for_same_id(
    monkeypatch: pytest.MonkeyPatch,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    replacement: str,
) -> None:
    schedule_id = "backup-device-1"
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = AsyncMock(
        return_value=async_schedule_entries(schedule_listing_entry(schedule_id, {}))
    )
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()}, memos={})
    monkeypatch.setattr(BackupScheduler, "MAX_REALIGNMENT_UPDATES", 1)
    scheduler = BackupScheduler()
    await scheduler.reconcile_schedules()
    assert fake.updated_ids == [schedule_id]
    fake.described.clear()

    if replacement == "missing":
        fake.errors[schedule_id] = RPCStatusCode.NOT_FOUND
    else:
        fake.schedules[schedule_id] = legacy_schedule(scheduler_user=None)
    await scheduler.reconcile_schedules()
    assert fake.updated_ids == [schedule_id]
    assert fake.described == [schedule_id]

    # A new, unmarked managed schedule reuses the ID before the next listing.
    fake.errors.clear()
    fake.schedules[schedule_id] = legacy_schedule()
    fake.described.clear()
    await scheduler.reconcile_schedules()

    # Prove the legacy cache was invalidated: inventory has to verify it again.
    assert fake.described == [schedule_id, schedule_id]
    assert fake.updated_ids == [schedule_id, schedule_id]
    assert MessageToDict(fake.schedules[schedule_id].spec) == REALIGNED_DEVICE_1_SPEC


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [RPCStatusCode.NOT_FOUND, RPCStatusCode.DEADLINE_EXCEEDED])
async def test_update_error_recovers_only_after_fresh_ownership_describe(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
    status: RPCStatusCode,
) -> None:
    schedule_id = "backup-device-1"
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {schedule_id: legacy_schedule()})
    fake.update_errors[schedule_id] = status
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    assert fake.updated_ids == [schedule_id]
    assert fake.described == [schedule_id]

    del fake.update_errors[schedule_id]
    fake.schedules[schedule_id] = legacy_schedule(scheduler_user=None)
    del fake.memos[schedule_id]
    await scheduler.reconcile_schedules()
    assert fake.described == [schedule_id, schedule_id]
    assert fake.updated_ids == [schedule_id]

    fake.schedules[schedule_id] = legacy_schedule()
    fake.memos[schedule_id] = ownership_memo()
    await scheduler.reconcile_schedules()
    assert fake.described == [schedule_id, schedule_id, schedule_id]
    assert fake.updated_ids == [schedule_id, schedule_id]
    assert MessageToDict(fake.schedules[schedule_id].spec) == REALIGNED_DEVICE_1_SPEC


@pytest.mark.asyncio
async def test_an_update_dropped_for_a_conflict_is_reapplied_on_the_next_cycle(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})
    fake.conflicting.add("backup-device-1")
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    fake.conflicting.clear()
    await scheduler.reconcile_schedules()
    await scheduler.reconcile_schedules()

    assert fake.updated_ids == ["backup-device-1", "backup-device-1"]
    assert MessageToDict(fake.schedules["backup-device-1"].spec) == REALIGNED_DEVICE_1_SPEC


@pytest.mark.asyncio
async def test_a_schedule_that_never_takes_the_update_is_left_after_the_update_limit(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})
    fake.conflicting.add("backup-device-1")
    scheduler = BackupScheduler()

    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        for _ in range(6):
            await scheduler.reconcile_schedules()

    assert fake.updated_ids == ["backup-device-1"] * BackupScheduler.MAX_REALIGNMENT_UPDATES
    assert len(fake.described) == BackupScheduler.MAX_REALIGNMENT_UPDATES + 1
    assert [record.getMessage() for record in caplog.records] == [
        "The backup schedule for device-1 still differs after 3 realignment updates, "
        "leaving it until the scheduler restarts."
    ]


@pytest.mark.asyncio
async def test_transient_realignment_errors_are_retried_on_the_next_reconciliation(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1", "device-2"}
    client.list_schedules = listing("device-1", "device-2")
    fake = FakeSchedules(
        client, {"backup-device-1": legacy_schedule(), "backup-device-2": legacy_schedule()}
    )
    fake.errors = {"backup-device-1": RPCStatusCode.UNAVAILABLE}
    scheduler = BackupScheduler()

    with caplog.at_level(logging.INFO, logger=backup_module.__name__):
        await scheduler.reconcile_schedules()
    assert fake.updated_ids == ["backup-device-2"]
    messages = [(record.levelno, record.getMessage()) for record in caplog.records]
    assert (
        logging.WARNING,
        "Temporal error realigning the backup schedule for device-1, "
        "retrying on the next reconciliation: rpc failed",
    ) in messages
    # An update request was sent, but Temporal may have dropped it, so the
    # summary does not claim the schedule was updated.
    assert (
        logging.INFO,
        "Checked 2 backup schedules for realignment: 1 update requests sent "
        "(unconfirmed until rechecked), 1 to retry.",
    ) in messages

    # device-1 recovers and is realigned. device-2's update is confirmed by
    # its recheck, so nothing else is logged at warning level.
    del fake.errors["backup-device-1"]
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=backup_module.__name__):
        await scheduler.reconcile_schedules()
        await scheduler.reconcile_schedules()

    assert fake.updated_ids == ["backup-device-2", "backup-device-1"]
    assert caplog.records == []


@pytest.mark.asyncio
async def test_non_transient_realignment_error_stops_the_scheduler(
    caplog: pytest.LogCaptureFixture,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})
    fake.errors = {"backup-device-1": RPCStatusCode.PERMISSION_DENIED}
    scheduler = BackupScheduler()

    with caplog.at_level(logging.ERROR, logger=backup_module.__name__):
        with pytest.raises(ExceptionGroup) as excinfo:
            await scheduler.reconcile_schedules()

    [error] = excinfo.value.exceptions
    assert isinstance(error, RPCError)
    assert error.status is RPCStatusCode.PERMISSION_DENIED
    assert [record.getMessage() for record in caplog.records] == [
        "Failed to realign the backup schedule for device-1 with a non-transient "
        "Temporal error; stopping the scheduler: rpc failed"
    ]
    assert fake.updated_ids == []


@pytest.mark.asyncio
async def test_non_transient_update_error_stops_the_scheduler(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.return_value = {"device-1"}
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})
    fake.update_errors = {"backup-device-1": RPCStatusCode.PERMISSION_DENIED}

    with pytest.raises(ExceptionGroup) as excinfo:
        await BackupScheduler().reconcile_schedules()

    [error] = excinfo.value.exceptions
    assert isinstance(error, RPCError)
    assert error.status is RPCStatusCode.PERMISSION_DENIED


@pytest.mark.asyncio
async def test_pending_realignment_stops_once_the_schedule_is_no_longer_kept(
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    builtin_runtime.desired_backup_devices.side_effect = [{"device-1"}, set()]
    client.list_schedules = listing("device-1")
    fake = FakeSchedules(client, {"backup-device-1": legacy_schedule()})
    fake.errors = {"backup-device-1": RPCStatusCode.UNAVAILABLE}
    scheduler = BackupScheduler()

    await scheduler.reconcile_schedules()
    del fake.errors["backup-device-1"]
    await scheduler.reconcile_schedules()

    # The pending realignment is dropped: the second pass only describes the
    # schedule to verify ownership for removal, never to update it.
    assert fake.described == ["backup-device-1", "backup-device-1"]
    assert fake.updated_ids == []
    assert fake.deleted == ["backup-device-1"]


@pytest.mark.asyncio
async def test_realignment_describes_schedules_with_bounded_concurrency(
    monkeypatch: pytest.MonkeyPatch,
    scheduler_runtime: SchedulerMocks,
    builtin_runtime: BackupMocks,
    client: Mock,
) -> None:
    devices = [f"device-{index}" for index in range(5)]
    builtin_runtime.desired_backup_devices.return_value = set(devices)
    client.list_schedules = listing(*devices)
    fake = FakeSchedules(client, {f"backup-{device}": legacy_schedule() for device in devices})
    monkeypatch.setattr(BackupScheduler, "REALIGNMENT_CONCURRENCY", 2)

    await BackupScheduler().reconcile_schedules()

    assert len(fake.described) == 5
    assert fake.max_in_flight == 2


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
    client.get_schedule_handle.assert_not_called()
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
