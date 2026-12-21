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
"""Temporal Worker — NVIDIA Config Manager."""

import asyncio
import logging
import os
import signal
from collections.abc import Awaitable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

from temporalio.client import Client
from temporalio.contrib.opentelemetry import TracingInterceptor
from temporalio.worker import Worker
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions

from nv_config_manager.common.config.loader import load_config
from nv_config_manager.common.config_watch import (
    SERVICE_DRAIN_SECONDS,
    restart_on_config_change,
)
from nv_config_manager.common.log import configure_logging
from nv_config_manager.temporal.client.connection import (
    client_connect_options,
    failed_stage_retry_timeout_seconds,
    temporal_address,
)
from nv_config_manager.temporal.converter import get_data_converter
from nv_config_manager.temporal.runtime import configure_workflow_runtime
from nv_config_manager.temporal.telemetry import setup_telemetry
from nv_config_manager.temporal.workflow_registry import (
    build_workflow_registry,
    log_workflow_registry,
)
from nv_config_manager_workflows.activity_outcomes import ActivityOutcomeInterceptor
from nv_config_manager_workflows.device_outcomes import start_device_outcome_series
from nv_config_manager_workflows.registration.contract import workflow_type_name
from nv_config_manager_workflows.registration.registry import WorkflowRegistry
from nv_config_manager_workflows.retry_timeout import FailedStageRetryTimeoutInterceptor
from nv_config_manager_workflows.workflow_outcomes import WorkflowOutcomeInterceptor
from nv_config_manager_workflows.workflows import LOCAL_TEST_WORKFLOWS

configure_logging(service="temporal-worker")

TASK_QUEUE = "default-task-queue"

DEFAULT_MAX_CACHED_WORKFLOWS = 200
# Workflow tasks are CPU-bound and share one event loop thread, so extra slots
# only time-slice the same CPU; a burst of 100 parallel first tasks can push
# every one past the 10s workflow task timeout and into retries.
DEFAULT_MAX_CONCURRENT_WORKFLOW_TASKS = 10
WORKER_CONFIG_SECTION = "temporal.worker"

# Pydantic imports annotated_types lazily while it builds a model class, after the
# workflow module's imports_passed_through() block has closed. Passing it through
# here covers every workflow module, including plugins, without each one adding an
# otherwise unused import to its block.
SANDBOX_PASSTHROUGH_MODULES = ("annotated_types",)

# After a shutdown request the worker stops taking new tasks and gives running
# activities this long to finish before cancelling them. It sits inside the
# default Kubernetes grace period, which is also how long the configuration
# watcher waits before stopping a process outright.
GRACEFUL_SHUTDOWN_TIMEOUT = timedelta(seconds=SERVICE_DRAIN_SECONDS)

logger = logging.getLogger(__name__)


def _enabled_env_flag(name: str) -> bool:
    """Return true when an environment flag is explicitly enabled."""
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _registered_workflows(registry: WorkflowRegistry) -> list[type[Any]]:
    """Return a copy of the registry's workflows, plus the local-test workflows when opted in."""
    workflows: list[type[Any]] = list(registry.all_workflows)
    if _enabled_env_flag("NVCM_ENABLE_LOCAL_TEST_WORKFLOWS"):
        workflows.extend(LOCAL_TEST_WORKFLOWS)
    return workflows


def _worker_int(option: str, default: int, minimum: int) -> int:
    """Return an integer from the worker INI section, or the default when unset."""
    raw = load_config().get(WORKER_CONFIG_SECTION, option, fallback="").strip()
    if not raw:
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"[{WORKER_CONFIG_SECTION}] {option} must be >= {minimum}, got {value}")
    return value


def _workflow_cache_and_task_limits() -> tuple[int, int]:
    """Return the validated sticky cache size and workflow task slot count."""
    max_cached_workflows = _worker_int(
        "max_cached_workflows", DEFAULT_MAX_CACHED_WORKFLOWS, minimum=0
    )
    max_concurrent_workflow_tasks = _worker_int(
        "max_concurrent_workflow_tasks", DEFAULT_MAX_CONCURRENT_WORKFLOW_TASKS, minimum=1
    )
    # The Temporal SDK documents a minimum of two workflow task slots while the
    # sticky cache is enabled; one slot is only valid with the cache disabled.
    if max_cached_workflows > 0 and max_concurrent_workflow_tasks < 2:
        raise ValueError(
            f"[{WORKER_CONFIG_SECTION}] max_concurrent_workflow_tasks must be >= 2 when "
            f"max_cached_workflows is nonzero, got {max_concurrent_workflow_tasks} "
            f"with a cache of {max_cached_workflows}"
        )
    return max_cached_workflows, max_concurrent_workflow_tasks


def workflow_runner() -> SandboxedWorkflowRunner:
    """Return the worker's sandboxed workflow runner."""
    return SandboxedWorkflowRunner(
        restrictions=SandboxRestrictions.default.with_passthrough_modules(
            *SANDBOX_PASSTHROUGH_MODULES
        )
    )


async def main() -> None:
    """Run the temporal worker."""
    # Installed before anything slow, so a request that arrives while the
    # worker is still connecting is kept rather than dropped.
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for process_signal in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(process_signal, shutdown.set)
    restart_on_config_change()
    max_cached_workflows, max_concurrent_workflow_tasks = _workflow_cache_and_task_limits()
    retry_timeout_seconds = failed_stage_retry_timeout_seconds()
    configure_workflow_runtime()
    runtime = setup_telemetry("nv-config-manager-temporal-worker")

    client = await _unless_shutdown(
        Client.connect(
            temporal_address(),
            **client_connect_options(),
            data_converter=get_data_converter(),
            interceptors=[
                TracingInterceptor(always_create_workflow_spans=True),
                FailedStageRetryTimeoutInterceptor(retry_timeout_seconds),
            ],
            runtime=runtime,
        ),
        shutdown,
    )
    if client is None:
        logger.info("Shutdown requested before the worker connected")
        return

    registry = build_workflow_registry()
    workflows = _registered_workflows(registry)
    log_workflow_registry(registry)
    # Exported before the worker polls, as the workflow outcome zeros are below.
    start_device_outcome_series(
        runtime.metric_meter,
        client.namespace,
        TASK_QUEUE,
        filter(None, map(workflow_type_name, workflows)),
    )

    # The TracingInterceptor is registered on the client above, which already
    # covers worker activity/workflow calls. Registering it again here would
    # double-instrument and emit duplicate spans.
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=workflows,
        activities=registry.all_activities,  # type: ignore[arg-type]
        activity_executor=ThreadPoolExecutor(100),
        workflow_runner=workflow_runner(),
        max_cached_workflows=max_cached_workflows,
        max_concurrent_workflow_tasks=max_concurrent_workflow_tasks,
        graceful_shutdown_timeout=GRACEFUL_SHUTDOWN_TIMEOUT,
        # Worker-only: both counters are recorded where activities and
        # workflows run, on the same exporter as the SDK's own metrics. The
        # workflow counter exports its zeros for every registered workflow
        # here, before the worker polls for its first task.
        interceptors=[
            ActivityOutcomeInterceptor(runtime.metric_meter),
            WorkflowOutcomeInterceptor(runtime.metric_meter, registry.all_activities, workflows),
        ],
    )

    await _run_until_shutdown(worker, shutdown)


async def _unless_shutdown[T](step: Awaitable[T], shutdown: asyncio.Event) -> T | None:
    """Wait for a startup step, giving up once a shutdown has been requested.

    Connecting has no timeout of its own, so against an unreachable server a
    shutdown request would otherwise go unanswered for as long as it hangs.
    """
    pending = asyncio.ensure_future(step)
    requested = asyncio.create_task(shutdown.wait())
    try:
        await asyncio.wait({pending, requested}, return_when=asyncio.FIRST_COMPLETED)
        if pending.done():
            return pending.result()
        pending.cancel()
        return None
    finally:
        requested.cancel()


async def _run_until_shutdown(worker: Worker, shutdown: asyncio.Event) -> None:
    """Run the worker, draining it once a shutdown has been requested.

    The worker is PID 1 in its container, where the kernel drops a SIGTERM
    that has no handler. Without one, a shutdown request left it polling for
    new tasks until it was killed with activities still in flight.
    """
    run = asyncio.create_task(worker.run())
    requested = asyncio.create_task(shutdown.wait())
    try:
        await asyncio.wait({run, requested}, return_when=asyncio.FIRST_COMPLETED)
        if not run.done():
            logger.info("Shutdown requested, draining the worker")
            # A worker that fails while starting never reports its shutdown
            # complete, so waiting on the drain alone would hide that failure.
            drain = asyncio.create_task(worker.shutdown())
            await asyncio.wait({run, drain}, return_when=asyncio.FIRST_COMPLETED)
            drain.cancel()
        await run
    finally:
        requested.cancel()


def cli_main() -> None:
    """CLI entrypoint for temporal worker."""
    asyncio.run(main())


if __name__ == "__main__":
    cli_main()
