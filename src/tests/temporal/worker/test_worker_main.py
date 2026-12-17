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
"""Tests for Temporal worker startup composition."""

import asyncio
import json
import os
import signal
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import BaseModel
from pytest_mock import MockerFixture
from temporalio import workflow
from temporalio.common import MetricMeter
from temporalio.exceptions import ActivityError
from temporalio.exceptions import TimeoutError as ActivityTimeoutError
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner

from nv_config_manager.temporal.worker import main as worker_main
from nv_config_manager_workflows.activities.builtin import BUILTIN_ACTIVITIES
from nv_config_manager_workflows.activity_outcomes import ACTIVITY_OUTCOME_METRIC, ErrorClass
from nv_config_manager_workflows.device_outcomes import (
    DEVICE_OUTCOME_METRIC,
    DEVICE_OUTCOME_SERIES,
)
from nv_config_manager_workflows.metadata import WorkflowMetadataMixin
from nv_config_manager_workflows.registration import registry as registry_module
from nv_config_manager_workflows.registration.builtin import builtin_plugin
from nv_config_manager_workflows.registration.contract import activity_name, workflow_type_name
from nv_config_manager_workflows.registration.descriptor import WorkflowPluginDescriptor
from nv_config_manager_workflows.registration.errors import (
    WorkflowConflictError,
    WorkflowPluginDiscoveryError,
)
from nv_config_manager_workflows.registration.registry import WorkflowRegistry
from nv_config_manager_workflows.stage import StageMixin
from nv_config_manager_workflows.workflow_outcomes import WORKFLOW_OUTCOME_METRIC
from nv_config_manager_workflows.workflows.builtin import BUILTIN_WORKFLOWS
from nv_config_manager_workflows.workflows.hello_world import HelloWorldRunning

NAMESPACE = "default"
_REGISTERED_TYPE_NAMES = Path(__file__).parents[1] / "fixtures" / "registered_type_names.json"


@workflow.defn(name="HelloWorld")
class ConflictingHelloWorldWorkflow(WorkflowMetadataMixin, StageMixin):
    """Plugin workflow that claims the built-in HelloWorld Temporal type."""

    @workflow.run
    async def run(self, workflow_input: BaseModel) -> None: ...


def _counters_by_name() -> dict[str, Mock]:
    """Give the worker a meter that keeps each counter apart, and return them by name."""
    counters: dict[str, Mock] = {}
    meter = Mock(spec=MetricMeter)
    meter.create_counter.side_effect = lambda name, *_args, **_options: counters.setdefault(
        name, Mock()
    )
    cast(Mock, worker_main.setup_telemetry).return_value = Mock(metric_meter=meter)
    return counters


def _mock_worker_startup(mocker: MockerFixture) -> Mock:
    """Patch the external dependencies of main() and return the Worker constructor mock."""
    mocker.patch.object(worker_main, "configure_workflow_runtime")
    mocker.patch.object(
        worker_main, "setup_telemetry", return_value=Mock(metric_meter=MetricMeter.noop)
    )
    mocker.patch.object(worker_main, "temporal_address", return_value="temporal.example:7233")
    mocker.patch.object(worker_main, "client_connect_options", return_value={})
    mocker.patch.object(worker_main, "get_data_converter", return_value=mocker.sentinel.converter)
    mocker.patch.object(
        worker_main.Client,
        "connect",
        new=AsyncMock(return_value=Mock(namespace=NAMESPACE)),
    )
    worker_constructor = mocker.patch.object(worker_main, "Worker")
    worker_constructor.return_value.run = AsyncMock()
    return worker_constructor


@pytest.mark.parametrize("value", [None, "", "0", "false", "no", "off"])
def test_local_workflow_is_excluded_unless_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
    value: str | None,
) -> None:
    """The ten-year latency fixture never enters the normal built-in catalog."""
    if value is None:
        monkeypatch.delenv("NVCM_ENABLE_LOCAL_TEST_WORKFLOWS", raising=False)
    else:
        monkeypatch.setenv("NVCM_ENABLE_LOCAL_TEST_WORKFLOWS", value)

    workflows = worker_main._registered_workflows(
        WorkflowRegistry(
            all_workflows=list(BUILTIN_WORKFLOWS),
            all_activities=list(BUILTIN_ACTIVITIES),
        )
    )

    assert workflows == list(BUILTIN_WORKFLOWS)
    assert HelloWorldRunning not in workflows
    assert len({workflow_type_name(item) for item in workflows}) == 33


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on"])
def test_local_workflow_is_appended_only_when_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    """The opt-in catalog is appended to a copy of the registry's workflows."""
    monkeypatch.setenv("NVCM_ENABLE_LOCAL_TEST_WORKFLOWS", value)
    registry = WorkflowRegistry(
        all_workflows=list(BUILTIN_WORKFLOWS),
        all_activities=list(BUILTIN_ACTIVITIES),
    )

    workflows = worker_main._registered_workflows(registry)

    assert workflows == [*BUILTIN_WORKFLOWS, HelloWorldRunning]
    assert registry.all_workflows == list(BUILTIN_WORKFLOWS)
    assert len({workflow_type_name(item) for item in workflows}) == 34


async def test_runtime_is_configured_before_worker_construction(mocker: MockerFixture) -> None:
    """Activity dependencies are installed before the worker registers activities."""
    startup_events: list[str] = []
    mocker.patch.object(
        worker_main,
        "configure_workflow_runtime",
        side_effect=lambda: startup_events.append("configure-runtime"),
    )
    mocker.patch.object(
        worker_main, "setup_telemetry", return_value=Mock(metric_meter=MetricMeter.noop)
    )
    mocker.patch.object(worker_main, "temporal_address", return_value="temporal.example:7233")
    mocker.patch.object(worker_main, "client_connect_options", return_value={})
    mocker.patch.object(worker_main, "get_data_converter", return_value=mocker.sentinel.converter)

    async def connect(*args: Any, **kwargs: Any) -> Any:
        startup_events.append("connect-client")
        return Mock(namespace=NAMESPACE)

    mocker.patch.object(worker_main.Client, "connect", side_effect=connect)
    mocker.patch.object(
        worker_main,
        "log_workflow_registry",
        side_effect=lambda registry: startup_events.append("log-registry"),
    )
    worker = mocker.Mock()
    worker.run = AsyncMock(side_effect=lambda: startup_events.append("run-worker"))
    worker_options: dict[str, Any] = {}

    def build_worker(*args: Any, **kwargs: Any) -> Any:
        startup_events.append("construct-worker")
        worker_options.update(kwargs)
        return worker

    mocker.patch.object(worker_main, "Worker", side_effect=build_worker)

    await worker_main.main()

    assert startup_events == [
        "configure-runtime",
        "connect-client",
        "log-registry",
        "construct-worker",
        "run-worker",
    ]
    registered_activities = worker_options["activities"]
    assert {item for item in registered_activities if item in BUILTIN_ACTIVITIES} == set(
        BUILTIN_ACTIVITIES
    )
    assert all(registered_activities.count(item) == 1 for item in BUILTIN_ACTIVITIES)


async def test_plugin_claiming_a_builtin_temporal_type_fails_before_worker_construction(
    mocker: MockerFixture,
) -> None:
    """A plugin cannot claim the Temporal type of a built-in workflow."""
    worker_constructor = _mock_worker_startup(mocker)
    mocker.patch.object(
        registry_module,
        "discover_workflow_plugins",
        return_value={
            "builtin": builtin_plugin(),
            "conflicting": WorkflowPluginDescriptor(
                name="conflicting", workflows=[ConflictingHelloWorldWorkflow]
            ),
        },
    )
    log_registry = mocker.patch.object(worker_main, "log_workflow_registry")

    with pytest.raises(
        WorkflowConflictError,
        match='Duplicate Temporal workflow type "HelloWorld" contributed by workflow plugins '
        '"builtin" and "conflicting"',
    ):
        await worker_main.main()

    log_registry.assert_not_called()
    worker_constructor.assert_not_called()


async def test_registry_without_builtin_plugin_fails_before_worker_construction(
    mocker: MockerFixture,
) -> None:
    """The worker never polls Temporal with a registry missing the built-in plugin."""
    worker_constructor = _mock_worker_startup(mocker)
    mocker.patch.object(WorkflowRegistry, "build", return_value=WorkflowRegistry())
    log_registry = mocker.patch.object(worker_main, "log_workflow_registry")

    with pytest.raises(WorkflowPluginDiscoveryError, match='Workflow plugin "builtin"'):
        await worker_main.main()

    log_registry.assert_not_called()
    worker_constructor.assert_not_called()


@pytest.mark.parametrize("local_test_workflows", [False, True])
async def test_worker_registers_the_frozen_temporal_type_names(
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    local_test_workflows: bool,
) -> None:
    """The worker registers exactly the Temporal types recorded in workflow histories."""
    if local_test_workflows:
        monkeypatch.setenv("NVCM_ENABLE_LOCAL_TEST_WORKFLOWS", "1")
    else:
        monkeypatch.delenv("NVCM_ENABLE_LOCAL_TEST_WORKFLOWS", raising=False)
    worker_constructor = _mock_worker_startup(mocker)
    log_registry = mocker.patch.object(worker_main, "log_workflow_registry")
    frozen: dict[str, list[str]] = json.loads(_REGISTERED_TYPE_NAMES.read_text())
    expected_workflows = [
        name for name in frozen["workflows"] if local_test_workflows or name != "HelloWorldRunning"
    ]

    await worker_main.main()

    worker_constructor.assert_called_once()
    options = worker_constructor.call_args.kwargs
    assert options["task_queue"] == "default-task-queue"
    assert sorted(workflow_type_name(item) for item in options["workflows"]) == expected_workflows
    assert sorted(activity_name(item) for item in options["activities"]) == frozen["activities"]
    (logged_registry,) = log_registry.call_args.args
    assert HelloWorldRunning not in logged_registry.all_workflows


async def test_a_shutdown_request_drains_the_worker() -> None:
    """The worker stops taking tasks and lets running activities finish."""
    stopped = asyncio.Event()
    worker = Mock()
    worker.run = AsyncMock(side_effect=stopped.wait)
    worker.shutdown = AsyncMock(side_effect=stopped.set)
    shutdown = asyncio.Event()

    running = asyncio.create_task(worker_main._run_until_shutdown(worker, shutdown))
    await asyncio.sleep(0)
    worker.shutdown.assert_not_awaited()

    shutdown.set()
    await asyncio.wait_for(running, timeout=5.0)

    worker.shutdown.assert_awaited_once()


async def test_a_worker_that_stops_on_its_own_is_not_drained() -> None:
    """A worker failure has to surface, not wait for a shutdown request."""
    worker = Mock()
    worker.run = AsyncMock(side_effect=RuntimeError("worker failed"))
    worker.shutdown = AsyncMock()

    with pytest.raises(RuntimeError, match="worker failed"):
        await worker_main._run_until_shutdown(worker, asyncio.Event())

    worker.shutdown.assert_not_awaited()


async def test_a_startup_failure_during_a_drain_still_surfaces() -> None:
    """A worker that fails while starting never reports its shutdown complete."""
    failing = asyncio.Event()
    worker = Mock()

    async def run() -> None:
        await failing.wait()
        raise RuntimeError("namespace not found")

    async def shutdown() -> None:
        failing.set()
        await asyncio.Event().wait()

    worker.run = AsyncMock(side_effect=run)
    worker.shutdown = AsyncMock(side_effect=shutdown)
    requested = asyncio.Event()
    requested.set()

    with pytest.raises(RuntimeError, match="namespace not found"):
        await asyncio.wait_for(worker_main._run_until_shutdown(worker, requested), timeout=5.0)


async def test_a_shutdown_request_abandons_a_pending_connect(mocker: MockerFixture) -> None:
    """Connecting has no timeout, so a shutdown must not wait for it to return."""
    worker_constructor = _mock_worker_startup(mocker)
    connecting = asyncio.Event()
    abandoned = asyncio.Event()

    async def connect(*_args: Any, **_kwargs: Any) -> Any:
        connecting.set()
        try:
            await asyncio.Event().wait()
        finally:
            abandoned.set()

    mocker.patch.object(worker_main.Client, "connect", side_effect=connect)

    running = asyncio.create_task(worker_main.main())
    await asyncio.wait_for(connecting.wait(), timeout=5.0)
    os.kill(os.getpid(), signal.SIGTERM)
    await asyncio.wait_for(running, timeout=5.0)
    await asyncio.wait_for(abandoned.wait(), timeout=5.0)

    worker_constructor.assert_not_called()


async def test_a_failed_connect_still_surfaces() -> None:
    """Racing the connect against shutdown must not hide why startup failed."""

    async def connect() -> None:
        raise RuntimeError("temporal unreachable")

    with pytest.raises(RuntimeError, match="temporal unreachable"):
        await worker_main._unless_shutdown(connect(), asyncio.Event())


async def test_sigterm_drains_the_worker(mocker: MockerFixture) -> None:
    """The worker is PID 1, where a SIGTERM with no handler is dropped."""
    worker_constructor = _mock_worker_startup(mocker)
    worker = worker_constructor.return_value
    stopped = asyncio.Event()

    async def run() -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        await stopped.wait()

    worker.run = AsyncMock(side_effect=run)
    worker.shutdown = AsyncMock(side_effect=stopped.set)

    await asyncio.wait_for(worker_main.main(), timeout=5.0)

    worker.shutdown.assert_awaited_once()
    options = worker_constructor.call_args.kwargs
    assert options["graceful_shutdown_timeout"] == worker_main.GRACEFUL_SHUTDOWN_TIMEOUT


async def test_worker_counts_outcomes_on_the_runtime_meter(
    mocker: MockerFixture,
) -> None:
    """Only the worker runs activities and workflows, so only it registers the counters."""
    worker_constructor = _mock_worker_startup(mocker)
    meter = Mock(spec=MetricMeter)
    cast(Mock, worker_main.setup_telemetry).return_value = Mock(metric_meter=meter)

    await worker_main.main()

    activity_outcomes, workflow_outcomes = worker_constructor.call_args.kwargs["interceptors"]
    assert isinstance(activity_outcomes, worker_main.ActivityOutcomeInterceptor)
    assert isinstance(workflow_outcomes, worker_main.WorkflowOutcomeInterceptor)
    assert [created.args[0] for created in meter.create_counter.call_args_list] == [
        DEVICE_OUTCOME_METRIC,
        ACTIVITY_OUTCOME_METRIC,
        WORKFLOW_OUTCOME_METRIC,
    ]
    connect = cast(AsyncMock, worker_main.Client.connect)
    assert connect.await_args is not None
    assert not any(
        isinstance(
            client_interceptor,
            worker_main.ActivityOutcomeInterceptor | worker_main.WorkflowOutcomeInterceptor,
        )
        for client_interceptor in connect.await_args.kwargs["interceptors"]
    )


async def test_worker_starts_every_registered_workflow_series_at_zero(
    mocker: MockerFixture,
) -> None:
    """A series that first appears with a run already counted is invisible to increase()."""
    worker_constructor = _mock_worker_startup(mocker)
    counters = _counters_by_name()

    await worker_main.main()

    registered = {
        workflow_type_name(workflow)
        for workflow in worker_constructor.call_args.kwargs["workflows"]
    }
    samples = counters[WORKFLOW_OUTCOME_METRIC].add.call_args_list
    assert registered
    assert {sample.args[1]["workflow_type"] for sample in samples} == registered
    assert len(samples) == 33 * len(registered)
    assert {sample.args[0] for sample in samples} == {0}


async def test_worker_starts_every_device_outcome_series_at_zero(mocker: MockerFixture) -> None:
    """The zeros carry the labels the SDK adds to a workflow's own metric meter."""
    worker_constructor = _mock_worker_startup(mocker)
    counters = _counters_by_name()

    await worker_main.main()

    registered = {
        workflow_type_name(workflow)
        for workflow in worker_constructor.call_args.kwargs["workflows"]
    }
    # The built-in worker registers every workflow that records device outcomes.
    assert set(DEVICE_OUTCOME_SERIES) <= registered
    samples = counters[DEVICE_OUTCOME_METRIC].add.call_args_list
    assert {sample.args[0] for sample in samples} == {0}
    assert [sample.args[1] for sample in samples if sample.args[1]["outcome"] == "checked"] == [
        {
            "namespace": NAMESPACE,
            "task_queue": worker_constructor.call_args.kwargs["task_queue"],
            "workflow_type": "SiteCableValidationWorkflow",
            "operation": "site_cable_validation",
            "outcome": "checked",
        }
    ]
    assert len(samples) == sum(
        len(outcomes)
        for operations in DEVICE_OUTCOME_SERIES.values()
        for outcomes in operations.values()
    )


async def test_worker_attributes_workflow_failures_to_registered_activities(
    mocker: MockerFixture,
) -> None:
    """A failed activity is known to a workflow by name, so the worker supplies the callables."""
    worker_constructor = _mock_worker_startup(mocker)

    await worker_main.main()

    workflow_outcomes = worker_constructor.call_args.kwargs["interceptors"][1]
    timed_out = ActivityError(
        "Activity task timed out",
        scheduled_event_id=1,
        started_event_id=2,
        identity="worker",
        activity_type="validate_hostname",
        activity_id="1",
        retry_state=None,
    )
    timed_out.__cause__ = ActivityTimeoutError(
        "activity StartToClose timeout", type=None, last_heartbeat_details=[]
    )
    assert workflow_outcomes.attribute(timed_out) == ("device", ErrorClass.TIMEOUT)


def _worker_ini(**options: str) -> str:
    """Return an INI with only a [temporal.worker] section holding the given options."""
    return "[temporal.worker]\n" + "".join(f"{key} = {value}\n" for key, value in options.items())


async def test_worker_records_configured_failed_stage_retry_window(
    mocker: MockerFixture, custom_ini: Callable[[str], None]
) -> None:
    custom_ini(_worker_ini(failed_stage_retry_timeout_seconds="7200"))
    _mock_worker_startup(mocker)
    await worker_main.main()
    connect = cast(AsyncMock, worker_main.Client.connect)
    assert connect.await_args is not None
    (interceptor,) = [
        interceptor
        for interceptor in connect.await_args.kwargs["interceptors"]
        if isinstance(interceptor, worker_main.FailedStageRetryTimeoutInterceptor)
    ]
    assert interceptor.seconds == 7200


async def test_invalid_failed_stage_retry_window_prevents_worker_start(
    mocker: MockerFixture, custom_ini: Callable[[str], None]
) -> None:
    custom_ini(_worker_ini(failed_stage_retry_timeout_seconds="0"))
    worker = _mock_worker_startup(mocker)
    with pytest.raises(ValueError, match="must be a positive integer"):
        await worker_main.main()
    worker.assert_not_called()


async def test_worker_uses_bounded_cache_and_task_slots(mocker: MockerFixture) -> None:
    """Without [temporal.worker] settings the worker uses the default limits."""
    worker_constructor = _mock_worker_startup(mocker)
    mocker.patch.object(worker_main, "log_workflow_registry")

    await worker_main.main()

    options = worker_constructor.call_args.kwargs
    assert options["max_cached_workflows"] == worker_main.DEFAULT_MAX_CACHED_WORKFLOWS
    assert (
        options["max_concurrent_workflow_tasks"]
        == worker_main.DEFAULT_MAX_CONCURRENT_WORKFLOW_TASKS
    )


async def test_worker_reads_limits_from_ini(
    mocker: MockerFixture, custom_ini: Callable[[str], None]
) -> None:
    """The [temporal.worker] section sets the cache size and task slots."""
    custom_ini(_worker_ini(max_cached_workflows="400", max_concurrent_workflow_tasks="20"))
    worker_constructor = _mock_worker_startup(mocker)
    mocker.patch.object(worker_main, "log_workflow_registry")

    await worker_main.main()

    options = worker_constructor.call_args.kwargs
    assert options["max_cached_workflows"] == 400
    assert options["max_concurrent_workflow_tasks"] == 20


@pytest.mark.parametrize(
    ("cache", "slots", "expected"),
    [
        ("", "", (200, 10)),
        (" 50 ", " 25 ", (50, 25)),
        ("0", "1", (0, 1)),
        ("200", "2", (200, 2)),
    ],
)
def test_workflow_cache_and_task_limits_accept_valid_values(
    custom_ini: Callable[[str], None],
    cache: str,
    slots: str,
    expected: tuple[int, int],
) -> None:
    """Blank values use the defaults; one task slot is allowed only with the cache disabled."""
    custom_ini(_worker_ini(max_cached_workflows=cache, max_concurrent_workflow_tasks=slots))

    assert worker_main._workflow_cache_and_task_limits() == expected


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("max_cached_workflows", "-1"),
        ("max_cached_workflows", "many"),
        ("max_concurrent_workflow_tasks", "0"),
        ("max_concurrent_workflow_tasks", "-1"),
        ("max_concurrent_workflow_tasks", "many"),
    ],
)
def test_workflow_cache_and_task_limits_reject_invalid_values(
    custom_ini: Callable[[str], None], option: str, value: str
) -> None:
    """A malformed limit fails worker startup instead of silently using a default."""
    custom_ini(_worker_ini(**{option: value}))

    with pytest.raises(ValueError):
        worker_main._workflow_cache_and_task_limits()


async def test_one_task_slot_with_sticky_cache_fails_before_worker_construction(
    mocker: MockerFixture, custom_ini: Callable[[str], None]
) -> None:
    """A single task slot with the sticky cache enabled fails worker startup."""
    custom_ini(_worker_ini(max_concurrent_workflow_tasks="1"))
    worker_constructor = _mock_worker_startup(mocker)

    with pytest.raises(ValueError, match="must be >= 2 when max_cached_workflows is nonzero"):
        await worker_main.main()

    worker_constructor.assert_not_called()


async def test_worker_uses_sandbox_runner_with_passthrough_modules(mocker: MockerFixture) -> None:
    """The worker runs workflows in a sandbox that passes the worker-level modules through."""
    worker_constructor = _mock_worker_startup(mocker)
    mocker.patch.object(worker_main, "log_workflow_registry")

    await worker_main.main()

    runner = worker_constructor.call_args.kwargs["workflow_runner"]
    assert isinstance(runner, SandboxedWorkflowRunner)
    assert set(worker_main.SANDBOX_PASSTHROUGH_MODULES) <= runner.restrictions.passthrough_modules


@pytest.mark.parametrize("workflow_class", BUILTIN_WORKFLOWS, ids=workflow_type_name)
async def test_builtin_workflows_load_in_worker_sandbox(workflow_class: type[Any]) -> None:
    """Every built-in workflow passes validation in the worker's sandbox."""
    worker_main.workflow_runner().prepare_workflow(
        workflow._Definition.must_from_class(workflow_class)
    )
