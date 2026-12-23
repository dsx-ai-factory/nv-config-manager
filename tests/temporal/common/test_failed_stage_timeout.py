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
"""Exercise the failed-stage retry deadline with Temporal's durable timers."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from temporalio import activity, workflow
from temporalio.api.enums.v1 import EventType
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowFailureError
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError
from temporalio.worker import Replayer, UnsandboxedWorkflowRunner, Worker

from nv_config_manager_workflows.converter import get_data_converter
from nv_config_manager_workflows.decorators import run_nv_config_manager_workflow
from nv_config_manager_workflows.retry_timeout import (
    FAILED_STAGE_RETRY_TIMEOUT_HEADER,
    FailedStageRetryTimeoutInterceptor,
)
from nv_config_manager_workflows.stage import StageMixin, StageOutput, StateEnum, stage_executor

pytestmark = pytest.mark.timeout(120)


@activity.defn
async def _fails_until_retries_exhausted() -> None:
    raise ApplicationError("transient activity failure")


@workflow.defn
class _FailingChild:
    @workflow.run
    async def run(self, time_out: bool = False) -> None:
        if time_out:
            await workflow.sleep(timedelta(seconds=10))
        raise ApplicationError("transient child failure")


@workflow.defn
class _FailedStageProbe(StageMixin):
    """Fail an activity or child, then wait for a manual stage retry."""

    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0
        self.finish_retry = False
        self.define_stage("probe", "Probe", requires_approval=False, depends_on=[])

    @workflow.signal
    def allow_retry_to_finish(self) -> None:
        self.finish_retry = True

    @stage_executor("probe")
    async def probe(self) -> StageOutput:
        self.attempts += 1
        if self.attempts > 1:
            if self.mode == "observe-output":
                await workflow.wait_condition(lambda: self.finish_retry)
            return StageOutput(display="recovered")
        if self.mode == "observe-output":
            self.set_stage_output("probe", StageOutput(display="previous attempt"))
        policy = RetryPolicy(maximum_attempts=2)
        if self.mode in {"child", "child-timeout"}:
            await workflow.execute_child_workflow(
                _FailingChild.run,
                self.mode == "child-timeout",
                run_timeout=timedelta(seconds=1) if self.mode == "child-timeout" else None,
                retry_policy=policy,
            )
        else:
            await workflow.execute_activity(
                _fails_until_retries_exhausted,
                start_to_close_timeout=timedelta(seconds=5),
                retry_policy=policy,
            )
        return StageOutput(display="unexpected success")

    @run_nv_config_manager_workflow
    async def run(self, mode: str) -> str:
        self.mode = mode
        if mode == "delayed-activity":
            await workflow.sleep(timedelta(hours=4))
        await self.probe()
        return "recovered"


@pytest.mark.parametrize("mode", ["activity", "child", "child-timeout", "delayed-activity"])
async def test_exhausted_retries_close_as_failed_after_three_hours(time_skipping_env, mode):
    """The server records a three-hour timer followed by a non-retryable failure."""
    async with time_skipping_env() as env:
        queue = str(uuid4())
        async with Worker(
            env.client,
            task_queue=queue,
            workflows=[_FailedStageProbe, _FailingChild],
            activities=[_fails_until_retries_exhausted],
            workflow_runner=UnsandboxedWorkflowRunner(),
        ):
            handle = await env.client.start_workflow(
                _FailedStageProbe.run,
                mode,
                id=str(uuid4()),
                task_queue=queue,
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            with pytest.raises(WorkflowFailureError) as caught:
                await handle.result()
            assert caught.value.cause.non_retryable is True
            assert caught.value.cause.cause.type == "StageRetryTimeout"
            assert (await handle.describe()).status == WorkflowExecutionStatus.FAILED
            history = await handle.fetch_history()
            timers = [
                event
                for event in history.events
                if event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
                and event.timer_started_event_attributes.start_to_fire_timeout.seconds == 10800
            ]
            assert len(timers) == 1
            elapsed = history.events[-1].event_time.ToDatetime() - timers[0].event_time.ToDatetime()
            assert elapsed >= timedelta(hours=3)
            if mode == "delayed-activity":
                before_failure = (
                    timers[0].event_time.ToDatetime() - history.events[0].event_time.ToDatetime()
                )
                assert before_failure >= timedelta(hours=4)


async def test_manual_retry_before_deadline_completes_and_cancels_timer(time_skipping_env):
    """Successful recovery before three hours does not later fail the workflow."""
    async with time_skipping_env() as env:
        queue = str(uuid4())
        async with Worker(
            env.client,
            task_queue=queue,
            workflows=[_FailedStageProbe],
            activities=[_fails_until_retries_exhausted],
            workflow_runner=UnsandboxedWorkflowRunner(),
        ):
            handle = await env.client.start_workflow(
                _FailedStageProbe.run, "activity", id=str(uuid4()), task_queue=queue
            )
            async with asyncio.timeout(10):
                while (await handle.query("stages"))[0]["state"] != StateEnum.FAILED:
                    await asyncio.sleep(0.01)
            await env.sleep(timedelta(hours=2))
            assert (await handle.describe()).status == WorkflowExecutionStatus.RUNNING
            await handle.signal("retry", "probe")
            assert await handle.result() == "recovered"
            assert (await handle.describe()).status == WorkflowExecutionStatus.COMPLETED
            history = await handle.fetch_history()
            assert any(
                event.event_type == EventType.EVENT_TYPE_TIMER_CANCELED for event in history.events
            )


async def test_retry_query_clears_stale_output_until_the_stage_completes(time_skipping_env):
    async with time_skipping_env() as env:
        queue = str(uuid4())
        async with Worker(
            env.client,
            task_queue=queue,
            workflows=[_FailedStageProbe],
            activities=[_fails_until_retries_exhausted],
            workflow_runner=UnsandboxedWorkflowRunner(),
        ):
            handle = await env.client.start_workflow(
                _FailedStageProbe.run, "observe-output", id=str(uuid4()), task_queue=queue
            )
            async with asyncio.timeout(10):
                while (stage := (await handle.query("stages"))[0])["state"] != StateEnum.FAILED:
                    await asyncio.sleep(0.01)
            assert stage["output"] == {"display": "previous attempt"}

            await handle.signal("retry", "probe")
            stage = (await handle.query("stages"))[0]
            assert stage["state"] == StateEnum.IN_PROGRESS
            assert stage["traceback"] is None
            assert stage["output"] is None

            await handle.signal(_FailedStageProbe.allow_retry_to_finish)
            assert await handle.result() == "recovered"
            stage = (await handle.query("stages"))[0]
            assert stage["state"] == StateEnum.COMPLETE
            assert stage["output"] == {"display": "recovered"}


async def test_retry_deadline_survives_worker_restart(time_skipping_env):
    """Replaying a parked workflow preserves its original durable retry timer."""
    async with time_skipping_env() as env:
        queue = str(uuid4())
        options = {
            "task_queue": queue,
            "workflows": [_FailedStageProbe],
            "activities": [_fails_until_retries_exhausted],
            "workflow_runner": UnsandboxedWorkflowRunner(),
            # Avoid the time-skipping server's dead sticky-queue wait and
            # require a full history replay by the replacement worker.
            "max_cached_workflows": 0,
        }
        async with Worker(env.client, **options):
            handle = await env.client.start_workflow(
                _FailedStageProbe.run, "activity", id=str(uuid4()), task_queue=queue
            )
            async with asyncio.timeout(10):
                while (await handle.query("stages"))[0]["state"] != StateEnum.FAILED:
                    await asyncio.sleep(0.01)
            await env.sleep(timedelta(hours=2))
        restarted_at = await env.get_current_time()
        async with Worker(env.client, **options):
            async with asyncio.timeout(20):
                with pytest.raises(WorkflowFailureError):
                    await handle.result()
            assert (await handle.describe()).status == WorkflowExecutionStatus.FAILED
            history = await handle.fetch_history()
            closed_at = history.events[-1].event_time.ToDatetime()
            assert closed_at - restarted_at.replace(tzinfo=None) < timedelta(hours=2)
            assert (
                sum(
                    event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
                    and event.timer_started_event_attributes.start_to_fire_timeout.seconds == 10800
                    for event in history.events
                )
                == 1
            )


@pytest.mark.parametrize("mode", ["activity", "child"])
async def test_configured_retry_window_is_pinned_and_replays_after_config_change(
    time_skipping_env, mode
):
    """Use the start-time value even when a later worker has different configuration."""
    async with time_skipping_env() as env:
        client = Client(
            **{
                **env.client.config(),
                "interceptors": [
                    *env.client.config()["interceptors"],
                    FailedStageRetryTimeoutInterceptor(5400),
                ],
            }
        )
        queue = str(uuid4())
        async with Worker(
            env.client,
            task_queue=queue,
            workflows=[_FailedStageProbe, _FailingChild],
            activities=[_fails_until_retries_exhausted],
            interceptors=[FailedStageRetryTimeoutInterceptor(60)],
            workflow_runner=UnsandboxedWorkflowRunner(),
        ):
            handle = await client.start_workflow(
                _FailedStageProbe.run, mode, id=str(uuid4()), task_queue=queue
            )
            with pytest.raises(WorkflowFailureError) as caught:
                await handle.result()
            assert "within 5400 seconds" in str(caught.value.cause.cause)
            assert (await handle.describe()).status == WorkflowExecutionStatus.FAILED
            history = await handle.fetch_history()
            started = history.events[0].workflow_execution_started_event_attributes
            assert started.header.fields[FAILED_STAGE_RETRY_TIMEOUT_HEADER].data == b"5400"
            timers = [
                event.timer_started_event_attributes.start_to_fire_timeout.seconds
                for event in history.events
                if event.event_type == EventType.EVENT_TYPE_TIMER_STARTED
            ]
            assert 5400 in timers
            assert 10800 not in timers
            if mode == "child":
                child_starts = [
                    event.start_child_workflow_execution_initiated_event_attributes
                    for event in history.events
                    if event.event_type
                    == EventType.EVENT_TYPE_START_CHILD_WORKFLOW_EXECUTION_INITIATED
                ]
                assert (
                    child_starts[0].header.fields[FAILED_STAGE_RETRY_TIMEOUT_HEADER].data == b"5400"
                )

        await Replayer(
            workflows=[_FailedStageProbe, _FailingChild],
            interceptors=[FailedStageRetryTimeoutInterceptor(1)],
            workflow_runner=UnsandboxedWorkflowRunner(),
            data_converter=get_data_converter(),
        ).replay_workflow(history)
