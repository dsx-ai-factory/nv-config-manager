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
"""Workflow configuration activity implementation."""

from temporalio import activity

from nv_config_manager_workflows.activity_outcomes import ActivityDependency, activity_dependency
from nv_config_manager_workflows.runtime import get_ui_base_url as configured_ui_base_url


@activity.defn
@activity_dependency(ActivityDependency.NONE)
def get_ui_base_url() -> str:
    """Return the configured NVCM UI base URL."""
    return configured_ui_base_url()
