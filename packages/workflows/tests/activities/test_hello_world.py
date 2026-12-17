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
"""Tests for the reusable hello-world activities."""

import dataclasses
import inspect

import pytest
from temporalio.testing import ActivityEnvironment

from nv_config_manager_workflows.activities.hello_world import (
    HELLO_WORLD_ACTIVITIES,
    LOCAL_TEST_ACTIVITIES,
    hello_world_activity,
    hello_world_prompt_activity,
    hello_world_reject_activity,
    hello_world_slow_activity,
)
from nv_config_manager_workflows.activities.hello_world import activities as activities_module


def test_hello_world_activity_signatures_are_stable() -> None:
    """Callable signatures remain compatible with existing workflow histories."""
    assert str(inspect.signature(hello_world_activity)) == "(name: str) -> str"
    assert str(inspect.signature(hello_world_prompt_activity)) == "() -> str"
    assert str(inspect.signature(hello_world_reject_activity)) == "() -> str"


async def test_hello_world_activity_results_are_stable() -> None:
    """Greeting, prompt, and rejection text remain unchanged."""
    assert await hello_world_activity("Ada") == "Hello, Ada!"
    assert await hello_world_prompt_activity() == "Would you like to be greeted?"
    assert await hello_world_reject_activity() == "Goodbye!"


def test_hello_world_activity_catalog_is_stable() -> None:
    """The domain catalog contains each reusable function exactly once."""
    assert HELLO_WORLD_ACTIVITIES == (
        hello_world_activity,
        hello_world_prompt_activity,
        hello_world_reject_activity,
    )
    assert len(HELLO_WORLD_ACTIVITIES) == len(set(HELLO_WORLD_ACTIVITIES))


def test_slow_activity_is_local_only() -> None:
    """The load fixture registers only through the local-test opt-in."""
    assert LOCAL_TEST_ACTIVITIES == (hello_world_slow_activity,)
    assert hello_world_slow_activity not in HELLO_WORLD_ACTIVITIES
    assert not inspect.iscoroutinefunction(hello_world_slow_activity)


def test_slow_activity_heartbeats_until_done_and_reports_its_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The activity holds its slot for the requested time, heartbeating every few seconds."""
    clock = [0.0]
    monkeypatch.setattr(activities_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        activities_module.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    env = ActivityEnvironment()
    env.info = dataclasses.replace(env.info, attempt=2)
    heartbeats: list[tuple[object, ...]] = []
    env.on_heartbeat = lambda *details: heartbeats.append(details)

    assert env.run(hello_world_slow_activity, 12.0) == 2
    assert clock[0] == 12.0
    assert len(heartbeats) == 3
