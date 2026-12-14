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
"""Count closed workflow runs by outcome and by what failed them.

The activity counter in :mod:`nv_config_manager_workflows.activity_outcomes`
records every attempt, so an activity that Temporal retries three times adds
three samples for one failed workflow. The counter emitted here records one
sample for each run this worker closes, which is the unit a workflow success
objective is measured in. A failed run carries the ``dependency`` of the
activity that failed it and the same ``error_class`` the activity counter
would report, so failures against unreachable devices can be told apart from
failures the platform owns.

A run is counted when its run method returns or raises, not when a stage
fails: a stage that is retried and then completes belongs to a successful run.
Runs the server closes without the worker, by a workflow timeout or a
termination, are not counted here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from enum import StrEnum
from typing import Any, Final

from temporalio import workflow
from temporalio.common import MetricCounter, MetricMeter
from temporalio.exceptions import ActivityError, ChildWorkflowError, is_cancelled_exception
from temporalio.worker import (
    ExecuteWorkflowInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
)
from temporalio.worker import Interceptor as WorkerInterceptor

from nv_config_manager_workflows.activity_outcomes import (
    UNCLASSIFIED_DEPENDENCY,
    ActivityDependency,
    ErrorClass,
    classify_error,
    declared_dependency,
    exception_chain,
)
from nv_config_manager_workflows.registration.contract import activity_name, workflow_type_name

__all__ = [
    "WORKFLOW_OUTCOME_METRIC",
    "WorkflowOutcome",
    "WorkflowOutcomeInterceptor",
]

WORKFLOW_OUTCOME_METRIC: Final = "nv_config_manager_workflow_outcomes_total"

logger = logging.getLogger(__name__)

# A run that did not fail, and a failure that no activity caused.
_NO_DEPENDENCY: Final = ActivityDependency.NONE.value
_FAILURE_ERROR_CLASSES: Final = tuple(kind for kind in ErrorClass if kind is not ErrorClass.NONE)


class WorkflowOutcome(StrEnum):
    """How one workflow run closed."""

    SUCCESS = "success"
    FAILURE = "failure"
    CANCELLED = "cancelled"
    CONTINUED_AS_NEW = "continued_as_new"


def _closing_outcome(error: BaseException) -> WorkflowOutcome | None:
    """Return how an exception closes the run, or None when it does not.

    This follows the SDK's own handling of what a run method raises. Anything
    that is not a workflow failure fails the workflow task instead, which
    Temporal retries while the run stays open.
    """
    if isinstance(error, workflow.ContinueAsNewError):
        return WorkflowOutcome.CONTINUED_AS_NEW
    # The SDK only cancels a run that was asked to cancel, which workflow code
    # cannot see. A cancellation that reaches this far is all but always that.
    if is_cancelled_exception(error):
        return WorkflowOutcome.CANCELLED
    if workflow.is_failure_exception(error):
        return WorkflowOutcome.FAILURE
    return None


class WorkflowOutcomeInterceptor(WorkerInterceptor):
    """Worker interceptor that counts every workflow run it closes by outcome."""

    def __init__(
        self,
        metric_meter: MetricMeter,
        activities: Iterable[Callable[..., Any]],
        workflows: Iterable[type[Any]] = (),
    ) -> None:
        """Create the counter, read activity dependencies and export the zeros.

        A workflow sees a failed activity by its type name only, so the
        declarations are looked up here, where the callables are known.

        Every series of each workflow in ``workflows`` is exported at zero
        now, while the worker starts, so that Prometheus has scraped the zero
        before a run of that type closes. A type that is not listed, such as
        a dynamic workflow, gets its zeros when a run of it first starts.
        """
        self._counter: MetricCounter = metric_meter.create_counter(
            WORKFLOW_OUTCOME_METRIC,
            "Closed workflow runs by outcome, and by the dependency and error class "
            "of what failed them",
        )
        self._dependencies: dict[str, str] = {}
        for fn in activities:
            name = activity_name(fn)
            if name is not None:
                declared = declared_dependency(fn)
                self._dependencies[name] = declared.value if declared else UNCLASSIFIED_DEPENDENCY
        self._initialised: set[str] = set()
        for registered in workflows:
            workflow_type = workflow_type_name(registered)
            if workflow_type is None:
                continue
            try:
                self.start_series(workflow_type)
            except Exception:  # pylint: disable=broad-exception-caught
                # A metrics fault must not stop the worker. The type is left
                # unmarked, so its first run exports the zeros instead.
                logger.warning(
                    "Could not start the outcome series of workflow type %s",
                    workflow_type,
                    exc_info=True,
                )

    def workflow_interceptor_class(
        self, input: WorkflowInterceptorClassInput
    ) -> type[WorkflowInboundInterceptor]:
        """Return an inbound interceptor bound to this counter.

        The SDK instantiates the class itself, so the binding is a class
        attribute on a subclass rather than a constructor argument.
        """
        return type("_BoundWorkflowOutcomeInbound", (_WorkflowOutcomeInbound,), {"root": self})

    def attribute(self, error: BaseException) -> tuple[str, ErrorClass]:
        """Return the dependency and error class of what failed a run.

        The stage and workflow wrappers chain the original error as the cause,
        including when a failed stage closes the run because nobody retried
        it, so the activity that failed is still on the chain. A failure with
        no activity on it came from workflow code, and its root cause decides
        the class.

        Only what Temporal delivered is read as a converted failure: the cause
        of a failed activity or child workflow. An exception this run raised
        itself still has its own class, and a type set on it is not one.
        """
        chain = list(exception_chain(error))
        for link in chain:
            if isinstance(link, ActivityError):
                dependency = self._dependencies.get(link.activity_type, UNCLASSIFIED_DEPENDENCY)
                return dependency, classify_error(link.cause or link, converted=True)
        delivered = any(isinstance(link, ChildWorkflowError) for link in chain[:-1])
        return _NO_DEPENDENCY, classify_error(chain[-1], converted=delivered)

    def start_series(self, workflow_type: str) -> None:
        """Export every series of a workflow type at zero, once.

        A run that closes is then an increase from zero rather than a new
        series that rate() and increase() cannot see. A run that closes before
        the zero has been scraped is still missed by those functions, which
        is why registered types are started with the worker and not with
        their first run.
        """
        if workflow_type in self._initialised:
            return
        for outcome in (
            WorkflowOutcome.SUCCESS,
            WorkflowOutcome.CANCELLED,
            WorkflowOutcome.CONTINUED_AS_NEW,
        ):
            self._add(0, workflow_type, outcome, _NO_DEPENDENCY, ErrorClass.NONE)
        for dependency in (*ActivityDependency, UNCLASSIFIED_DEPENDENCY):
            for error_class in _FAILURE_ERROR_CLASSES:
                self._add(0, workflow_type, WorkflowOutcome.FAILURE, str(dependency), error_class)
        # Marked last, so a type whose zeros could not all be exported is tried
        # again when a run of it next starts. Not locked: two workflow threads
        # racing here both add zero.
        self._initialised.add(workflow_type)

    def record(self, workflow_type: str, error: BaseException | None) -> None:
        """Add the run that just closed to the counter.

        Nothing is recorded during replay, which also covers a run evicted
        from the worker's cache: the SDK cancels it under replay and the run
        itself is still open.
        """
        if workflow.unsafe.is_replaying():
            return
        if error is None:
            self._add(1, workflow_type, WorkflowOutcome.SUCCESS, _NO_DEPENDENCY, ErrorClass.NONE)
            return
        outcome = _closing_outcome(error)
        if outcome is None:
            return
        dependency, error_class = _NO_DEPENDENCY, ErrorClass.NONE
        if outcome is WorkflowOutcome.FAILURE:
            dependency, error_class = self.attribute(error)
        self._add(1, workflow_type, outcome, dependency, error_class)

    def _add(
        self,
        value: int,
        workflow_type: str,
        outcome: WorkflowOutcome,
        dependency: str,
        error_class: ErrorClass,
    ) -> None:
        self._counter.add(
            value,
            {
                "workflow_type": workflow_type,
                "outcome": outcome.value,
                "dependency": dependency,
                "error_class": error_class.value,
            },
        )


class _WorkflowOutcomeInbound(WorkflowInboundInterceptor):
    root: WorkflowOutcomeInterceptor

    async def execute_workflow(self, input: ExecuteWorkflowInput) -> Any:
        workflow_type = workflow.info().workflow_type
        self._safely(self.root.start_series, workflow_type)
        try:
            result = await super().execute_workflow(input)
        # ContinueAsNewError and asyncio.CancelledError are not Exceptions.
        except (Exception, asyncio.CancelledError, workflow.ContinueAsNewError) as error:
            self._safely(self.root.record, workflow_type, error)
            raise
        self._safely(self.root.record, workflow_type, None)
        return result

    @staticmethod
    def _safely(step: Callable[..., None], *args: Any) -> None:
        try:
            step(*args)
        except Exception:  # pylint: disable=broad-exception-caught
            # Losing a sample must never change how the run closes.
            workflow.logger.warning("Could not record the workflow outcome", exc_info=True)
