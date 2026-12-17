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
"""Tests for the device outcome series the worker starts at zero."""

import ast
import logging
from pathlib import Path
from unittest.mock import Mock

import pytest
from temporalio.common import MetricMeter

from nv_config_manager_workflows import workflows
from nv_config_manager_workflows.device_outcomes import (
    DEVICE_OUTCOME_METRIC,
    DEVICE_OUTCOME_SERIES,
    start_device_outcome_series,
)


def _recorded_series() -> dict[str, dict[str, set[str]]]:
    """Read every ``record_device_outcomes`` call in the workflow modules.

    The result has the shape of ``DEVICE_OUTCOME_SERIES``: the class a call is
    written in, the operation it names and the outcomes it passes.
    """
    recorded: dict[str, dict[str, set[str]]] = {}
    for module in Path(workflows.__file__).parent.glob("*.py"):
        for owner in ast.walk(ast.parse(module.read_text())):
            if not isinstance(owner, ast.ClassDef):
                continue
            for call in ast.walk(owner):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "record_device_outcomes"
                ):
                    operation = ast.literal_eval(call.args[0])
                    outcomes = recorded.setdefault(owner.name, {}).setdefault(operation, set())
                    outcomes.update(keyword.arg for keyword in call.keywords if keyword.arg)
    return recorded


def test_declared_series_are_exactly_what_the_workflows_record() -> None:
    """A series missing from the table would not start at zero with the worker."""
    declared = {
        workflow_type: {operation: set(outcomes) for operation, outcomes in operations.items()}
        for workflow_type, operations in DEVICE_OUTCOME_SERIES.items()
    }
    assert _recorded_series() == declared


def test_series_start_at_zero_for_the_listed_workflow_types() -> None:
    meter = Mock(spec=MetricMeter)

    start_device_outcome_series(
        meter, "default", "default-task-queue", ["BatchDeployWorkflow", "HelloWorldWorkflow"]
    )

    assert meter.create_counter.call_args.args == (DEVICE_OUTCOME_METRIC,)
    assert [sample.args for sample in meter.create_counter.return_value.add.call_args_list] == [
        (
            0,
            {
                "namespace": "default",
                "task_queue": "default-task-queue",
                "workflow_type": "BatchDeployWorkflow",
                "operation": operation,
                "outcome": outcome,
            },
        )
        for operation, outcome in (
            ("deploy", "applied"),
            ("deploy", "failed"),
            ("deploy", "rejected"),
            ("post_deploy_backup", "completed"),
            ("post_deploy_backup", "failed"),
        )
    ]


def test_fault_while_starting_does_not_stop_the_worker(caplog: pytest.LogCaptureFixture) -> None:
    meter = Mock(spec=MetricMeter)
    meter.create_counter.return_value.add.side_effect = RuntimeError("exporter is gone")

    with caplog.at_level(logging.WARNING):
        start_device_outcome_series(meter, "default", "default-task-queue", ["DeployWorkflow"])

    assert "Could not start the device outcome series" in caplog.text
