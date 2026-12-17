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
# Activities a single gather keeps in flight. Temporal hands each scheduled
# activity to matching under the scheduling workflow's lock, so hundreds
# scheduled together fail with BusyWorkflow and are retried, delaying every
# activity by seconds while workers sit idle. In load tests with 1 s
# activities, 100 finished a 900-activity fan-out fastest; 25 and 50 were
# slower overall, and 200 or more brought the throttling back.
MAX_ACTIVITIES_IN_FLIGHT = 100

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
    """Like ``asyncio.gather``, but run at most MAX_ACTIVITIES_IN_FLIGHT of ``work`` at once.

    Pass coroutines that have not started, such as ``workflow.execute_activity(...)``
    calls; an activity is only scheduled when its coroutine first runs. Results
    keep the order of ``work``. Histories recorded before the limit replay the
    unbounded gather.
    """
    if not workflow.patched(ACTIVITY_FANOUT_LIMIT_PATCH):
        return await asyncio.gather(*work, return_exceptions=return_exceptions)
    # FIFO, so the scheduling order stays deterministic.
    limiter = asyncio.Semaphore(MAX_ACTIVITIES_IN_FLIGHT)

    async def bounded(item: Coroutine[Any, Any, T]) -> T:
        async with limiter:
            return await item

    return await asyncio.gather(
        *(bounded(item) for item in work), return_exceptions=return_exceptions
    )
