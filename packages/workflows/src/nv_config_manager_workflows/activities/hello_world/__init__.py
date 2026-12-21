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
"""Simple reusable Hello World activities."""

from nv_config_manager_workflows.activities.hello_world.activities import (
    hello_world_activity,
    hello_world_prompt_activity,
    hello_world_reject_activity,
    hello_world_slow_activity,
)

HELLO_WORLD_ACTIVITIES = (
    hello_world_activity,
    hello_world_prompt_activity,
    hello_world_reject_activity,
)

# Registered only with NVCM_ENABLE_LOCAL_TEST_WORKFLOWS, alongside LOCAL_TEST_WORKFLOWS.
LOCAL_TEST_ACTIVITIES = (hello_world_slow_activity,)

__all__ = [
    "HELLO_WORLD_ACTIVITIES",
    "LOCAL_TEST_ACTIVITIES",
    "hello_world_activity",
    "hello_world_prompt_activity",
    "hello_world_reject_activity",
    "hello_world_slow_activity",
]
