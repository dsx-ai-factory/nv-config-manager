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
"""Tests for the bounded activity fan-out."""

import asyncio
import contextlib
import gc
import uuid
import weakref
from datetime import timedelta
from typing import Any

import pytest
from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from nv_config_manager_workflows.fanout import MAX_ACTIVITIES_IN_FLIGHT, gather_bounded

FAILING_ITEM = 3

_probe_runs: list[weakref.ref["FanOutProbe"]] = []


@workflow.defn(sandboxed=False)
class FanOutProbe:
    """Fan out one activity per item and report each result or failure."""

    @workflow.run
    async def run(self, count: int, return_exceptions: bool, stages: int) -> list[str]:
        _probe_runs.append(weakref.ref(self))
        stage_results = await asyncio.gather(
            *[self._stage(count, return_exceptions) for _ in range(stages)]
        )
        return [result for results in stage_results for result in results]

    async def _stage(self, count: int, return_exceptions: bool) -> list[str]:
        results = await gather_bounded(
            *[
                workflow.execute_activity(
                    "fanout_probe_item",
                    item,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
                for item in range(count)
            ],
            return_exceptions=return_exceptions,
        )
        return ["error" if isinstance(result, BaseException) else str(result) for result in results]


class _Tracker:
    """An activity that counts how many copies of itself run at once."""

    def __init__(self, fail_item: int | None = None) -> None:
        self.in_flight = 0
        self.peak = 0
        self.fail_item = fail_item
        # Each item holds its slot until MAX_ACTIVITIES_IN_FLIGHT are running
        # together, so the peak does not depend on activity delivery timing.
        self.limit_reached = asyncio.Event()

    @activity.defn(name="fanout_probe_item")
    async def item(self, item: int) -> int:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        if self.in_flight >= MAX_ACTIVITIES_IN_FLIGHT:
            self.limit_reached.set()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.limit_reached.wait(), timeout=10)
        await asyncio.sleep(0.05)
        self.in_flight -= 1
        if item == self.fail_item:
            raise ApplicationError("probe failure", non_retryable=True)
        return item


async def _run_probe(
    env: Any, tracker: _Tracker, count: int, return_exceptions: bool = False, stages: int = 1
) -> Any:
    task_queue = str(uuid.uuid4())
    async with Worker(
        env.client,
        task_queue=task_queue,
        workflows=[FanOutProbe],
        activities=[tracker.item],
        workflow_runner=UnsandboxedWorkflowRunner(),
        max_concurrent_activities=count * stages,
    ):
        return await env.client.execute_workflow(
            FanOutProbe.run,
            args=[count, return_exceptions, stages],
            id=str(uuid.uuid4()),
            task_queue=task_queue,
            run_timeout=timedelta(minutes=2),
        )


@pytest.mark.asyncio
async def test_runs_at_most_the_limit_and_keeps_result_order(env: Any) -> None:
    """More items than the limit run MAX_ACTIVITIES_IN_FLIGHT at a time, in input order."""
    count = MAX_ACTIVITIES_IN_FLIGHT + 20
    tracker = _Tracker()

    results = await _run_probe(env, tracker, count)

    assert results == [str(item) for item in range(count)]
    assert tracker.peak == MAX_ACTIVITIES_IN_FLIGHT


@pytest.mark.asyncio
async def test_return_exceptions_keeps_the_other_results(env: Any) -> None:
    """A failing item is returned in its place while the rest still run."""
    count = MAX_ACTIVITIES_IN_FLIGHT + 5
    tracker = _Tracker(fail_item=FAILING_ITEM)

    results = await _run_probe(env, tracker, count, return_exceptions=True)

    expected = [str(item) for item in range(count)]
    expected[FAILING_ITEM] = "error"
    assert results == expected


@pytest.mark.asyncio
async def test_concurrent_fan_outs_in_one_run_share_the_limit(env: Any) -> None:
    """Two stages fanning out together stay within one MAX_ACTIVITIES_IN_FLIGHT."""
    count = MAX_ACTIVITIES_IN_FLIGHT // 2 + 10
    tracker = _Tracker()

    results = await _run_probe(env, tracker, count, stages=2)

    assert results == [str(item) for item in range(count)] * 2
    assert tracker.peak == MAX_ACTIVITIES_IN_FLIGHT


@pytest.mark.asyncio
async def test_finished_runs_are_not_kept_alive_by_the_limiter(env: Any) -> None:
    """A run whose items waited for a slot can be freed once the worker drops it."""
    _probe_runs.clear()

    await _run_probe(env, _Tracker(), MAX_ACTIVITIES_IN_FLIGHT + 20)
    gc.collect()

    assert _probe_runs
    assert all(run() is None for run in _probe_runs)
