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
"""Replay-safe device outcome counts independent of Temporal close status."""

from temporalio import workflow


def record_device_outcomes(operation: str, **counts: int) -> None:
    """Use fixed operation and outcome names only. Never attach device or workflow IDs."""
    counter = workflow.metric_meter().create_counter(
        "nv_config_manager_workflow_device_outcomes_total",
        description="Observed device outcomes from workflow stages",
    )
    for outcome, count in counts.items():
        counter.add(count, {"operation": operation, "outcome": outcome})
