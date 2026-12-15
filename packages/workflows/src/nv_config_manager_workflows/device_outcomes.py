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

import logging
from collections.abc import Iterable, Mapping
from typing import Final

from temporalio import workflow
from temporalio.common import MetricMeter

__all__ = [
    "DEVICE_OUTCOME_METRIC",
    "DEVICE_OUTCOME_SERIES",
    "record_device_outcomes",
    "start_device_outcome_series",
]

DEVICE_OUTCOME_METRIC: Final = "nv_config_manager_workflow_device_outcomes_total"
_DESCRIPTION: Final = "Observed device outcomes from workflow stages"

# Every series a workflow records, by workflow type and then operation. The
# worker exports each one at zero when it starts, so a workflow that records a
# new operation or outcome needs it added here.
DEVICE_OUTCOME_SERIES: Final[Mapping[str, Mapping[str, tuple[str, ...]]]] = {
    "DeployWorkflow": {"deploy": ("applied", "failed", "rejected", "no_change")},
    "BatchDeployWorkflow": {
        "deploy": ("applied", "failed", "rejected"),
        "post_deploy_backup": ("completed", "failed"),
    },
    "SiteCableValidationWorkflow": {"site_cable_validation": ("checked", "failed")},
}

logger = logging.getLogger(__name__)


def record_device_outcomes(operation: str, **counts: int) -> None:
    """Use fixed operation and outcome names only. Never attach device or workflow IDs."""
    counter = workflow.metric_meter().create_counter(
        DEVICE_OUTCOME_METRIC,
        description=_DESCRIPTION,
    )
    for outcome, count in counts.items():
        counter.add(count, {"operation": operation, "outcome": outcome})


def start_device_outcome_series(
    metric_meter: MetricMeter,
    namespace: str,
    task_queue: str,
    workflow_types: Iterable[str],
) -> None:
    """Export the series of the given workflow types at zero, as the worker starts.

    A series that first appears with devices already counted is invisible to
    ``rate()`` and ``increase()``, so Prometheus has to scrape the zero before
    a workflow records anything. The namespace, task queue and workflow type
    repeat what the SDK adds to a workflow's own metric meter, which makes the
    zero and the later counts one series.

    A metrics fault must not stop the worker, so one is logged and the series
    it did not reach start with their first count instead.
    """
    try:
        counter = metric_meter.create_counter(DEVICE_OUTCOME_METRIC, description=_DESCRIPTION)
        for workflow_type in workflow_types:
            for operation, outcomes in DEVICE_OUTCOME_SERIES.get(workflow_type, {}).items():
                for outcome in outcomes:
                    counter.add(
                        0,
                        {
                            "namespace": namespace,
                            "task_queue": task_queue,
                            "workflow_type": workflow_type,
                            "operation": operation,
                            "outcome": outcome,
                        },
                    )
    except Exception:  # pylint: disable=broad-exception-caught
        logger.warning("Could not start the device outcome series", exc_info=True)
