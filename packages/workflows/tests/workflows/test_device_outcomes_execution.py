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
"""Record device outcomes from a workflow on a Temporal server and read the SDK's metrics.

The zeros the worker exports only help when they land on the series a workflow
later counts on, and the SDK chooses that series' labels. These tests read what
the SDK really emits.
"""

import uuid

from temporalio import workflow
from temporalio.client import Client
from temporalio.runtime import MetricBuffer, Runtime, TelemetryConfig
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

# The sandbox imports this module again to load the workflow.
with workflow.unsafe.imports_passed_through():
    from nv_config_manager_workflows.device_outcomes import (
        DEVICE_OUTCOME_METRIC,
        record_device_outcomes,
        start_device_outcome_series,
    )


@workflow.defn(name="DeployWorkflow")
class RecordsOneApply:
    """Stands in for a workflow type that the series table declares."""

    @workflow.run
    async def run(self) -> None:
        """Count one applied device."""
        record_device_outcomes("deploy", applied=1)


async def test_workflow_counts_on_the_series_the_worker_started(env: WorkflowEnvironment) -> None:
    """The zero and the count must be one series, or increase() still misses the count."""
    buffer = MetricBuffer(10_000)
    runtime = Runtime(telemetry=TelemetryConfig(metrics=buffer))
    client = await Client.connect(
        env.client.service_client.config.target_host,
        namespace=env.client.namespace,
        data_converter=env.client.data_converter,
        runtime=runtime,
    )
    task_queue = str(uuid.uuid4())
    start_device_outcome_series(
        runtime.metric_meter, client.namespace, task_queue, ["DeployWorkflow"]
    )

    async with Worker(client, task_queue=task_queue, workflows=[RecordsOneApply]):
        await client.execute_workflow(
            RecordsOneApply.run, id=str(uuid.uuid4()), task_queue=task_queue
        )

    applied = [
        (update.value, dict(update.attributes))
        for update in buffer.retrieve_updates()
        if update.metric.name == DEVICE_OUTCOME_METRIC and update.attributes["outcome"] == "applied"
    ]
    series = {
        "namespace": client.namespace,
        "task_queue": task_queue,
        "workflow_type": "DeployWorkflow",
        "operation": "deploy",
        "outcome": "applied",
    }
    assert [value for value, _ in applied] == [0, 1]
    zero, count = (attributes for _, attributes in applied)
    # The SDK adds labels of its own to both, so compare them with each other.
    assert zero == count
    assert series.items() <= count.items()
