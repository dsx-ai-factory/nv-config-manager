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
"""Bound how many activities one workflow schedules at once."""

import asyncio
from collections.abc import Coroutine
from typing import Any, Literal, overload

from temporalio import workflow

ACTIVITY_FANOUT_LIMIT_PATCH = "activity-fanout-limit-v1"
# Activities one workflow run keeps in flight across all of its gathers.
# Temporal hands each scheduled activity to matching under the scheduling
# workflow's lock, so hundreds scheduled together fail with BusyWorkflow and
# are retried, delaying every
# activity by seconds while workers sit idle. In load tests with 1 s
# activities, 100 finished a 900-activity fan-out fastest; 25 and 50 were
# slower overall, and 200 or more brought the throttling back.
MAX_ACTIVITIES_IN_FLIGHT = 100

# Kept on the workflow instance so concurrent stages share one limiter and it
# goes away with the run. A module-level map would keep finished runs alive:
# a semaphore that has made a caller wait holds the workflow's event loop,
# which holds the instance.
_LIMITER_ATTR = "_activity_fanout_limiter"

__all__ = ["ACTIVITY_FANOUT_LIMIT_PATCH", "MAX_ACTIVITIES_IN_FLIGHT", "gather_bounded"]


@overload
async def gather_bounded[T](
    *work: Coroutine[Any, Any, T], return_exceptions: Literal[False] = False
) -> list[T]: ...


@overload
async def gather_bounded[T](
    *work: Coroutine[Any, Any, T], return_exceptions: Literal[True]
) -> list[T | BaseException]: ...


@overload
async def gather_bounded[T](
    *work: Coroutine[Any, Any, T], return_exceptions: bool
) -> list[T] | list[T | BaseException]: ...


async def gather_bounded[T](
    *work: Coroutine[Any, Any, T], return_exceptions: bool = False
) -> list[T] | list[T | BaseException]:
    """Like ``asyncio.gather``, but keep at most MAX_ACTIVITIES_IN_FLIGHT activities running.

    The limit covers every ``gather_bounded`` call in the workflow run, so
    stages that fan out concurrently share it. Pass coroutines that have not
    started, such as ``workflow.execute_activity(...)`` calls; an activity is
    only scheduled when its coroutine first runs. Items must not call
    ``gather_bounded`` themselves: they would wait for slots their own caller
    holds. Results keep the order of ``work``.

    Temporal remembers the patch decision for the rest of a run, so a run that
    replays a gather recorded before the limit stays unbounded until it ends.
    """
    if not workflow.patched(ACTIVITY_FANOUT_LIMIT_PATCH):
        return await asyncio.gather(*work, return_exceptions=return_exceptions)
    run = workflow.instance()
    limiter: asyncio.Semaphore | None = getattr(run, _LIMITER_ATTR, None)
    if limiter is None:
        # FIFO, so the scheduling order stays deterministic.
        limiter = asyncio.Semaphore(MAX_ACTIVITIES_IN_FLIGHT)
        setattr(run, _LIMITER_ATTR, limiter)

    async def bounded(item: Coroutine[Any, Any, T]) -> T:
        async with limiter:
            return await item

    return await asyncio.gather(
        *(bounded(item) for item in work), return_exceptions=return_exceptions
    )
