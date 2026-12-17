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
"""Run a stage workflow on a Temporal server and read the outcome counter.

The sandbox, the failure converter, the stage executor and the workflow
wrapper all sit between an activity's exception and the counter, so these
tests use the real ones.
"""

import asyncio
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from temporalio import activity, workflow
from temporalio.client import Client, WorkflowFailureError, WorkflowHandle
from temporalio.common import MetricMeter, RetryPolicy
from temporalio.exceptions import ApplicationError, CancelledError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

# The sandbox imports this module again to load ProbeWorkflow.
with workflow.unsafe.imports_passed_through():
    from nv_config_manager_dcim.errors import DCIMNotFoundError

    from nv_config_manager_workflows.activity_outcomes import (
        ActivityDependency,
        activity_dependency,
    )
    from nv_config_manager_workflows.decorators import run_nv_config_manager_workflow
    from nv_config_manager_workflows.retry_timeout import FailedStageRetryTimeoutInterceptor
    from nv_config_manager_workflows.stage import StageMixin, StageOutput, stage_executor
    from nv_config_manager_workflows.workflow_outcomes import WorkflowOutcomeInterceptor

PROBE_ACTIVITY = "probe_device"
# How long a failed stage waits for a retry before it closes the run.
RETRY_WINDOW_SECONDS = 1


@workflow.defn
class ProbeWorkflow(StageMixin):
    """One stage that runs one activity, without Temporal-level retries."""

    def __init__(self) -> None:
        """Define the stage."""
        StageMixin.__init__(self)
        self.define_stage(
            name="probe",
            description="Probe the device",
            depends_on=[],
            requires_approval=False,
        )

    @stage_executor("probe")
    async def probe(self) -> StageOutput:
        """Run the activity registered under the probe name."""
        result = await workflow.execute_activity(
            PROBE_ACTIVITY,
            start_to_close_timeout=timedelta(seconds=1),
            retry_policy=RetryPolicy(maximum_attempts=1),
            result_type=str,
        )
        return StageOutput(display=result)

    @run_nv_config_manager_workflow
    async def run(self) -> str:  # type: ignore[override, ty:invalid-method-override]
        """Run the stage."""
        return (await self.probe()).display


@workflow.defn
class OpenWorkflow:
    """Stays open, with no stages, until a signal or a cancellation ends it."""

    def __init__(self) -> None:
        """Start with nothing to return."""
        self._finished = False
        self._result: Any = None

    @workflow.run
    async def run(self) -> Any:
        """Wait to be told to finish."""
        await workflow.wait_condition(lambda: self._finished)
        return self._result

    @workflow.signal
    async def reject(self, reason: str) -> None:
        """Fail the run from a signal handler, which the run method never sees."""
        raise ApplicationError(reason, non_retryable=True)

    @workflow.signal
    async def finish_with_a_result_that_cannot_be_converted(self) -> None:
        """Let the run method return what no payload converter accepts."""
        self._result = object()
        self._finished = True


@activity.defn(name=PROBE_ACTIVITY)
@activity_dependency(ActivityDependency.DEVICE)
async def reachable_device() -> str:
    return "reachable"


@activity.defn(name=PROBE_ACTIVITY)
@activity_dependency(ActivityDependency.DEVICE)
async def unreachable_device() -> str:
    """Outlast the activity's one-second deadline, as a powered-off switch does."""
    await asyncio.sleep(3)
    return "too late"


@activity.defn(name=PROBE_ACTIVITY)
@activity_dependency(ActivityDependency.DCIM)
async def device_missing_from_dcim() -> str:
    """Fail the way the DCIM activities re-raise a provider error."""
    try:
        raise DCIMNotFoundError("no device record")
    except DCIMNotFoundError as error:
        raise ApplicationError(str(error), non_retryable=True) from error


def device_that_recovers() -> Callable[[], Any]:
    """Return an activity that fails its first call and succeeds after that."""
    calls = 0

    @activity.defn(name=PROBE_ACTIVITY)
    @activity_dependency(ActivityDependency.DEVICE)
    async def probe() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionRefusedError("device is rebooting")
        return "reachable"

    return probe


class _Probe:
    """A worker with the outcome counter, and the samples it recorded."""

    def __init__(self, client: Client, task_queue: str, counter: Mock) -> None:
        self._client = client
        self._task_queue = task_queue
        self._counter = counter

    async def start(self) -> WorkflowHandle[ProbeWorkflow, str]:
        return await self._client.start_workflow(
            ProbeWorkflow.run, id=str(uuid.uuid4()), task_queue=self._task_queue
        )

    async def start_open(self) -> WorkflowHandle[OpenWorkflow, Any]:
        return await self._client.start_workflow(
            OpenWorkflow.run, id=str(uuid.uuid4()), task_queue=self._task_queue
        )

    @property
    def closed_runs(self) -> list[dict[str, str]]:
        return [sample.args[1] for sample in self._counter.add.call_args_list if sample.args[0]]


@asynccontextmanager
async def _probe_worker(
    env: WorkflowEnvironment, probe: Callable[..., Any]
) -> AsyncGenerator[_Probe]:
    meter = Mock(spec=MetricMeter)
    # The worker's own client stamps the retry window on each run it starts.
    config = env.client.config()
    config["interceptors"] = [FailedStageRetryTimeoutInterceptor(RETRY_WINDOW_SECONDS)]
    client = Client(**config)
    task_queue = str(uuid.uuid4())
    async with Worker(
        client,
        task_queue=task_queue,
        workflows=[ProbeWorkflow, OpenWorkflow],
        activities=[probe],
        interceptors=[WorkflowOutcomeInterceptor(meter, [probe], [ProbeWorkflow, OpenWorkflow])],
    ):
        yield _Probe(client, task_queue, meter.create_counter.return_value)


def _closed(
    outcome: str,
    dependency: str = "none",
    error_class: str = "none",
    workflow_type: str = "ProbeWorkflow",
) -> dict[str, str]:
    return {
        "workflow_type": workflow_type,
        "outcome": outcome,
        "dependency": dependency,
        "error_class": error_class,
    }


async def _wait_for_stage_state(handle: WorkflowHandle[Any, Any], state: str) -> None:
    async with asyncio.timeout(30):
        while (await handle.query("stages"))[0]["state"] != state:
            await asyncio.sleep(0.1)


async def _wait_for_failed_workflow_task(handle: WorkflowHandle[Any, Any]) -> None:
    async with asyncio.timeout(30):
        while True:
            async for event in handle.fetch_history_events():
                if event.HasField("workflow_task_failed_event_attributes"):
                    return
            await asyncio.sleep(0.1)


async def test_successful_run(env: WorkflowEnvironment) -> None:
    async with _probe_worker(env, reachable_device) as probe:
        assert await (await probe.start()).result() == "reachable"
        assert probe.closed_runs == [_closed("success")]


async def test_device_activity_timeout_closes_the_run_as_a_device_failure(
    env: WorkflowEnvironment,
) -> None:
    """The stage fails on the timeout, nobody retries it, and the retry window closes the run."""
    async with _probe_worker(env, unreachable_device) as probe:
        handle = await probe.start()
        with pytest.raises(WorkflowFailureError) as failed:
            await handle.result()
        assert "was not retried" in str(failed.value.cause)
        assert probe.closed_runs == [_closed("failure", "device", "timeout")]


async def test_dcim_data_error_closes_the_run_as_a_dcim_failure(env: WorkflowEnvironment) -> None:
    async with _probe_worker(env, device_missing_from_dcim) as probe:
        handle = await probe.start()
        with pytest.raises(WorkflowFailureError):
            await handle.result()
        assert probe.closed_runs == [_closed("failure", "dcim", "dcim_data")]


async def test_failed_stage_that_is_retried_counts_one_success(env: WorkflowEnvironment) -> None:
    """A stage failure is not a closed run: only the result of the retry is counted."""
    async with _probe_worker(env, device_that_recovers()) as probe:
        handle = await probe.start()
        await _wait_for_stage_state(handle, "FAILED")
        assert probe.closed_runs == []

        await handle.signal("retry", "probe")

        assert await handle.result() == "reachable"
        assert probe.closed_runs == [_closed("success")]


async def test_requested_cancellation_closes_the_run_as_cancelled(env: WorkflowEnvironment) -> None:
    async with _probe_worker(env, reachable_device) as probe:
        handle = await probe.start_open()
        await handle.cancel()
        with pytest.raises(WorkflowFailureError) as failed:
            await handle.result()
        assert isinstance(failed.value.cause, CancelledError)
        assert probe.closed_runs == [_closed("cancelled", workflow_type="OpenWorkflow")]


async def test_signal_handler_failure_closes_the_run_as_a_failure(env: WorkflowEnvironment) -> None:
    """The run method is still waiting when the handler's error closes the run."""
    async with _probe_worker(env, reachable_device) as probe:
        handle = await probe.start_open()
        await handle.signal(OpenWorkflow.reject, "no such stage")
        with pytest.raises(WorkflowFailureError) as failed:
            await handle.result()
        assert "no such stage" in str(failed.value.cause)
        assert probe.closed_runs == [
            _closed("failure", "none", "validation", workflow_type="OpenWorkflow")
        ]


async def test_result_that_cannot_be_converted_is_not_counted_as_a_success(
    env: WorkflowEnvironment,
) -> None:
    """The workflow task fails on the result and is retried; the run never closes."""
    async with _probe_worker(env, reachable_device) as probe:
        handle = await probe.start_open()
        await handle.signal(OpenWorkflow.finish_with_a_result_that_cannot_be_converted)
        try:
            await _wait_for_failed_workflow_task(handle)
            assert probe.closed_runs == []
        finally:
            await handle.terminate()
