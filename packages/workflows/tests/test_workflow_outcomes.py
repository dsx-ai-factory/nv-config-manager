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
"""Tests for the workflow outcome counter and how it attributes a failed run.

These drive the interceptor directly, with errors shaped the way a workflow
receives them. ``workflows/test_workflow_outcomes_execution.py`` runs the same
cases through a Temporal test server.
"""

import asyncio
import errno
import itertools
import logging
import socket
import ssl
from collections.abc import Awaitable, Callable, Iterable, Sequence
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, call

import pytest
import requests
from nv_config_manager_dcim.errors import (
    DCIMConnectivityError,
    DCIMError,
    DCIMInvalidDataError,
    DCIMNotFoundError,
    DCIMProviderConfigurationError,
)
from pydantic import BaseModel, ValidationError
from temporalio import activity, workflow
from temporalio.api.failure.v1 import Failure
from temporalio.common import MetricMeter, RawValue
from temporalio.converter import DefaultFailureConverter, DefaultPayloadConverter
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    ChildWorkflowError,
    FailureError,
    RetryState,
    TimeoutType,
)
from temporalio.exceptions import TimeoutError as TemporalTimeoutError
from temporalio.worker import (
    ExecuteWorkflowInput,
    HandleSignalInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
)

from nv_config_manager_workflows.activities.ufm import get_ib_ports
from nv_config_manager_workflows.activity_outcomes import (
    ActivityDependency,
    ErrorClass,
    activity_dependency,
    classify_error,
)
from nv_config_manager_workflows.clients.device.exceptions import (
    ConfigSyntaxException,
    DeviceAuthenticationException,
    NetworkDeviceException,
)
from nv_config_manager_workflows.clients.ufm import UFMAuthError, UFMCredentialsRejectedError
from nv_config_manager_workflows.decorators.workflow import WorkflowRuntimeFailure
from nv_config_manager_workflows.stage.exceptions import StageRuntimeFailure
from nv_config_manager_workflows.workflow_outcomes import (
    WORKFLOW_OUTCOME_METRIC,
    WorkflowOutcomeInterceptor,
)

WORKFLOW_TYPE = "DeviceCableValidationWorkflow"


@activity.defn(name="validate_hostname")
@activity_dependency(ActivityDependency.DEVICE)
async def _validate_hostname() -> None: ...


@activity.defn(name="get_device_intended_neighbors")
@activity_dependency(ActivityDependency.DCIM)
async def _get_device_intended_neighbors() -> None: ...


@activity.defn(name="third_party_activity")
async def _third_party_activity() -> None: ...


REGISTERED_ACTIVITIES = (_validate_hostname, _get_device_intended_neighbors, _third_party_activity)


class ProviderRecordError(DCIMInvalidDataError):
    """Stands in for an error class that a DCIM provider plugin defines."""


class VendorLibraryError(Exception):
    """Stands in for a client library error with nothing telling in its name."""


class _ContinueAsNew(workflow.ContinueAsNewError):
    """The SDK raises its own subclass; the base class cannot be instantiated."""


class _Model(BaseModel):
    count: int


def _pydantic_error() -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _Model(count="many")  # type: ignore[arg-type]
    return caught.value


def _chained(outer: BaseException, cause: BaseException) -> BaseException:
    outer.__cause__ = cause
    return outer


def _through_temporal(raised: BaseException) -> BaseException:
    """Return an activity's exception as Temporal delivers it to a workflow."""
    failure = Failure()
    converter, payloads = DefaultFailureConverter(), DefaultPayloadConverter()
    converter.to_failure(raised, payloads, failure)
    return converter.from_failure(failure, payloads)


def _activity_error(
    activity_type: str,
    cause: BaseException,
    retry_state: RetryState = RetryState.MAXIMUM_ATTEMPTS_REACHED,
) -> ActivityError:
    error = ActivityError(
        "Activity task failed",
        scheduled_event_id=5,
        started_event_id=6,
        identity="worker",
        activity_type=activity_type,
        activity_id="1",
        retry_state=retry_state,
    )
    error.__cause__ = cause
    return error


def _activity_timeout(activity_type: str = "validate_hostname") -> ActivityError:
    return _activity_error(
        activity_type,
        TemporalTimeoutError(
            "activity StartToClose timeout",
            type=TimeoutType.START_TO_CLOSE,
            last_heartbeat_details=[],
        ),
        retry_state=RetryState.TIMEOUT,
    )


def _activity_failure(activity_type: str, raised: BaseException) -> ActivityError:
    return _activity_error(activity_type, _through_temporal(raised))


def _dcim_lookup_failure() -> ActivityError:
    """The DCIM activities re-raise provider errors as a non-retryable ApplicationError."""
    missing = DCIMNotFoundError("no intended neighbors recorded")
    return _activity_failure(
        "get_device_intended_neighbors",
        _chained(ApplicationError(str(missing), non_retryable=True), missing),
    )


def _stage_failure(cause: BaseException) -> StageRuntimeFailure:
    """A stage that failed for good, as the stage executor raises it."""
    failure = StageRuntimeFailure("Stage validate has failed and cannot be retried", True)
    failure.__cause__ = cause
    return failure


def _stage_retry_timeout(cause: BaseException) -> StageRuntimeFailure:
    """A failed stage that nobody retried before the retry window closed."""
    failure = StageRuntimeFailure(
        "Stage validate failed and was not retried within 10800 seconds; "
        "closing the workflow as failed.",
        type="StageRetryTimeout",
        non_retryable=True,
    )
    failure.__cause__ = cause
    # The executor raises it while handling the wait's own timeout.
    failure.__context__ = TimeoutError()
    return failure


def _workflow_failure(cause: BaseException) -> WorkflowRuntimeFailure:
    """What run_nv_config_manager_workflow raises for any error in a run."""
    failure = WorkflowRuntimeFailure(f"Workflow failed: {cause}")
    failure.__cause__ = cause
    return failure


def _child_workflow_failure(child_error: BaseException) -> ChildWorkflowError:
    error = ChildWorkflowError(
        "Child Workflow execution failed",
        namespace="default",
        workflow_id="child",
        run_id="run",
        workflow_type="DeviceBackupWorkflow",
        initiated_event_id=7,
        started_event_id=8,
        retry_state=RetryState.NON_RETRYABLE_FAILURE,
    )
    error.__cause__ = _through_temporal(child_error)
    return error


@pytest.mark.parametrize(
    "raised",
    [
        TimeoutError("timed out"),
        requests.exceptions.ConnectTimeout("connect"),
        requests.exceptions.SSLError("handshake failed"),
        requests.exceptions.ProxyError("proxy refused"),
        ssl.SSLCertVerificationError("self-signed certificate"),
        ConnectionRefusedError("refused"),
        OSError(errno.EHOSTUNREACH, "No route to host"),
        socket.gaierror("Name or service not known"),
        DCIMConnectivityError("unavailable"),
        DCIMNotFoundError("missing"),
        DCIMInvalidDataError("bad record"),
        ProviderRecordError("bad record"),
        DCIMProviderConfigurationError("no url"),
        _chained(ApplicationError("GraphQL errors", non_retryable=True), DCIMError("GraphQL")),
        ApplicationError("hostname does not match", non_retryable=True),
        ConfigSyntaxException("rejected by the device"),
        _pydantic_error(),
        FileNotFoundError(errno.ENOENT, "missing"),
        KeyError("device"),
        VendorLibraryError("unexpected"),
        _chained(ApplicationError("render failed"), VendorLibraryError("unexpected")),
    ],
    ids=lambda raised: type(raised).__name__,
)
def test_workflow_and_activity_agree_on_the_error_class(raised: BaseException) -> None:
    """Both counters report one reason for an error, on either side of Temporal."""
    delivered = _through_temporal(raised)
    assert classify_error(delivered, converted=True) is classify_error(raised)


@pytest.mark.parametrize(
    "raised",
    [
        requests.exceptions.SSLError("handshake failed"),
        requests.exceptions.ProxyError("proxy refused"),
        ssl.SSLCertVerificationError("self-signed certificate"),
    ],
    ids=lambda raised: type(raised).__name__,
)
def test_tls_and_proxy_failures_are_connection_errors_on_both_counters(
    raised: BaseException,
) -> None:
    """Seen on a lab switch: the activity said connection and the workflow said internal."""
    assert classify_error(raised) is ErrorClass.CONNECTION
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.CONNECTION


def test_failure_type_that_names_no_loaded_class_is_internal() -> None:
    """A name alone cannot show an error was raised on purpose, so it is not assumed."""
    delivered = _through_temporal(ApplicationError("invalid render input", type="RenderInputError"))
    assert classify_error(delivered, converted=True) is ErrorClass.INTERNAL
    # Where it was raised, the same error is known to be deliberate.
    assert classify_error(delivered) is ErrorClass.VALIDATION


@pytest.mark.parametrize("failure_type", ["ValueError", "DCIMNotFoundError", "RequestTimeout"])
def test_failure_type_is_a_class_name_only_for_a_converted_failure(failure_type: str) -> None:
    """Where it is raised, an ApplicationError is deliberate whatever its type says."""
    raised = ApplicationError("rejected", type=failure_type)
    assert classify_error(raised) is ErrorClass.VALIDATION
    assert classify_error(_through_temporal(raised), converted=True) is not ErrorClass.VALIDATION


def test_unresolved_failure_type_is_validation_when_the_activity_reraised_it() -> None:
    """The activity's own ApplicationError around the error is still seen as deliberate."""
    unloaded = ApplicationError("no such record", type="ProviderErrorNotLoadedHere")
    delivered = _through_temporal(
        _chained(ApplicationError("no such record", non_retryable=True), unloaded)
    )
    assert classify_error(delivered, converted=True) is ErrorClass.VALIDATION


def test_failure_type_is_matched_by_name_when_its_class_is_not_loaded() -> None:
    delivered = ApplicationError("ssh", type="NetmikoTimeoutException")
    assert classify_error(delivered, converted=True) is ErrorClass.TIMEOUT


def _blanket(context: str, cause: BaseException) -> BaseException:
    """Re-raise the way ``except Exception`` handlers in activities do."""
    return _chained(ApplicationError(f"{context}: {cause!s}"), cause)


@pytest.mark.parametrize(
    "defect",
    [
        AttributeError("'NoneType' object has no attribute 'items'"),
        KeyError("actual-firmware"),
        TypeError("string indices must be integers, not 'str'"),
        # Raised without a message. Temporal delivers a placeholder for its text.
        AssertionError(),
    ],
)
def test_defect_behind_a_blanket_wrapper_is_internal_on_both_counters(defect: Exception) -> None:
    raised = _blanket("Failed to get running firmware", defect)
    assert classify_error(raised) is ErrorClass.INTERNAL
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.INTERNAL


def test_defect_behind_nested_blanket_wrappers_is_internal_when_converted() -> None:
    inner = _blanket("Failed to get device firmware bundle", AttributeError("no attribute 'id'"))
    middle = _blanket("Failed to get desired firmware and OS", inner)
    delivered = _through_temporal(_blanket("Failed to compare versions", middle))
    assert classify_error(delivered, converted=True) is ErrorClass.INTERNAL


def test_validation_error_behind_a_blanket_wrapper_stays_validation_when_converted() -> None:
    deliberate = ApplicationError("No reported version found for bmc", non_retryable=True)
    delivered = _through_temporal(_blanket("Failed to get desired firmware and OS", deliberate))
    assert classify_error(delivered, converted=True) is ErrorClass.VALIDATION


def test_lookup_failure_reported_in_its_own_words_stays_validation_when_converted() -> None:
    """A handler written for a missing key raises a validation error on purpose."""
    raised = _chained(
        ApplicationError("No hostname configured for leaf1", non_retryable=True),
        KeyError("hostname"),
    )
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.VALIDATION


def test_authored_message_that_quotes_the_missing_key_stays_validation_when_converted() -> None:
    raised = _chained(
        ApplicationError("No value configured for 'hostname' on leaf1", non_retryable=True),
        KeyError("hostname"),
    )
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.VALIDATION


def test_other_exception_behind_a_blanket_wrapper_is_validation_on_both_counters() -> None:
    raised = _blanket("Failed to get current OS", ValueError("No version information found"))
    assert classify_error(raised) is ErrorClass.VALIDATION
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.VALIDATION


class _MissingFirmwareField(KeyError):
    """A defect type that a plugin defines, loaded in the process that classifies it."""


def test_loaded_subclass_of_a_defect_type_is_internal_on_both_counters() -> None:
    defect = _MissingFirmwareField("actual-firmware")
    assert classify_error(defect) is ErrorClass.INTERNAL
    assert classify_error(_through_temporal(defect), converted=True) is ErrorClass.INTERNAL
    raised = _blanket("Failed to get running firmware", defect)
    assert classify_error(raised) is ErrorClass.INTERNAL
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.INTERNAL


class _DeadlineExceeded(TimeoutError):
    """A timeout that a plugin defines, with no known fragment in its name."""


class _LinkLost(ConnectionError):
    """A connection error that a plugin defines, with no known fragment in its name."""


class _SocketFailure(OSError):
    """An operating system error that a plugin defines, told apart by its errno."""


class _StrictSchemaError(ValidationError):
    """A Pydantic validation error that a plugin defines."""


@pytest.mark.parametrize(
    ("raised", "expected"),
    [
        (_DeadlineExceeded("no answer from leaf1"), ErrorClass.TIMEOUT),
        (_LinkLost("leaf1 closed the session"), ErrorClass.CONNECTION),
        (_SocketFailure(errno.ECONNREFUSED, "Connection refused"), ErrorClass.CONNECTION),
        (_SocketFailure(errno.ENOSPC, "No space left on device"), ErrorClass.INTERNAL),
    ],
)
def test_loaded_subclass_of_an_os_error_is_classified_alike_on_both_counters(
    raised: OSError, expected: ErrorClass
) -> None:
    assert classify_error(raised) is expected
    assert classify_error(_through_temporal(raised), converted=True) is expected
    wrapped = _chained(ApplicationError("Failed to read the firmware version"), raised)
    on_activity = classify_error(wrapped)
    assert classify_error(_through_temporal(wrapped), converted=True) is on_activity


def test_loaded_subclass_of_a_validation_error_is_validation_when_converted() -> None:
    delivered = ApplicationError("1 validation error for Device", type=_StrictSchemaError.__name__)
    assert classify_error(delivered, converted=True) is ErrorClass.VALIDATION


def test_name_of_no_loaded_class_is_internal_when_converted() -> None:
    delivered = ApplicationError("no answer from leaf1", type="DeadlineExceededElsewhere")
    assert classify_error(delivered, converted=True) is ErrorClass.INTERNAL


def test_unmatched_name_behind_a_blanket_wrapper_stays_validation_when_converted() -> None:
    """Most such names are a library's own errors, which the activity counter reads so too."""
    wrapper = ApplicationError("Failed to parse the template: mapping values are not allowed")
    delivered = _chained(
        wrapper, ApplicationError("mapping values are not allowed", type="ScannerError")
    )
    assert classify_error(delivered, converted=True) is ErrorClass.VALIDATION


def test_wrapper_walk_stops_at_what_was_not_raised_as_an_application_error() -> None:
    """Every converted link is an ApplicationError, but only a real one is a wrapper."""
    restated = _chained(RuntimeError("unexpected state: 'hostname'"), KeyError("hostname"))
    raised = _blanket("Failed to validate the device", restated)
    assert classify_error(raised) is ErrorClass.VALIDATION
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.VALIDATION


def test_refused_device_credentials_are_a_connection_error_for_the_run() -> None:
    """The error carries its class name as its failure type, which a workflow can read."""
    raised = _chained(
        NetworkDeviceException("All passwords failed for device leaf1"),
        DeviceAuthenticationException("Authentication failed: HTTP 401"),
    )
    assert classify_error(raised) is ErrorClass.CONNECTION
    delivered = _through_temporal(raised)
    assert classify_error(delivered, converted=True) is ErrorClass.CONNECTION
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), REGISTERED_ACTIVITIES, [])
    failed = _activity_error("validate_hostname", delivered)
    assert interceptor.attribute(failed) == ("device", ErrorClass.CONNECTION)


def test_rejected_ufm_credentials_are_a_connection_error_for_the_run() -> None:
    """The class name is all that marks the rejection, and it reaches a workflow."""
    raised = _chained(
        UFMCredentialsRejectedError("All 2 password attempts failed for UFM at ufm-1"),
        UFMCredentialsRejectedError("UFM rejected the credentials: HTTP 401"),
    )
    assert classify_error(raised) is ErrorClass.CONNECTION
    delivered = _through_temporal(raised)
    assert classify_error(delivered, converted=True) is ErrorClass.CONNECTION
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), [get_ib_ports], [])
    failed = _activity_error("get_ib_ports", delivered)
    assert interceptor.attribute(failed) == ("external", ErrorClass.CONNECTION)


def test_missing_ufm_passwords_are_internal_for_the_run() -> None:
    raised = UFMAuthError("No UFM passwords configured")
    assert classify_error(raised) is ErrorClass.INTERNAL
    delivered = _through_temporal(raised)
    assert classify_error(delivered, converted=True) is ErrorClass.INTERNAL
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), [get_ib_ports], [])
    failed = _activity_error("get_ib_ports", delivered)
    assert interceptor.attribute(failed) == ("external", ErrorClass.INTERNAL)


def _raised_while_handling(handled: BaseException, *, suppress: bool) -> BaseException:
    """Return what a handler of ``handled`` raises, with or without ``from None``."""
    try:
        try:
            raise handled
        except ActivityError:
            if suppress:
                raise ApplicationError("Request names no device") from None
            raise ApplicationError("Stage validate failed")
    except ApplicationError as raised:
        return raised


def test_error_raised_from_none_after_a_failed_activity_is_the_runs_own() -> None:
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), REGISTERED_ACTIVITIES, [])
    failed = _activity_error("validate_hostname", ApplicationError("ssh", type="TimeoutError"))
    raised = _raised_while_handling(failed, suppress=True)
    assert interceptor.attribute(raised) == ("none", ErrorClass.VALIDATION)


def test_error_raised_while_handling_a_failed_activity_is_attributed_to_it() -> None:
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), REGISTERED_ACTIVITIES, [])
    failed = _activity_error("validate_hostname", ApplicationError("ssh", type="TimeoutError"))
    raised = _raised_while_handling(failed, suppress=False)
    assert interceptor.attribute(raised) == ("device", ErrorClass.TIMEOUT)


def test_error_raised_from_none_in_an_activity_is_classified_alike_on_both_counters() -> None:
    """Temporal delivers no cause for it, so the activity counter reads none either."""
    try:
        try:
            raise ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")
        except OSError:
            raise ApplicationError("No management address for leaf1") from None
    except ApplicationError as raised:
        assert classify_error(raised) is ErrorClass.VALIDATION
        assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.VALIDATION


def _status_error(status: int) -> requests.HTTPError:
    """Return what requests raises for a response with this status."""
    response = requests.Response()
    response.status_code = status
    response.reason = "Unauthorized" if status == 401 else "Other"
    response.url = "https://bmc.example/redfish/v1/Systems"
    with pytest.raises(requests.HTTPError) as raised:
        response.raise_for_status()
    return raised.value


@pytest.mark.parametrize("status", [401, 403])
def test_refused_http_credentials_are_a_connection_error_on_both_counters(status: int) -> None:
    raised = _status_error(status)
    assert classify_error(raised) is ErrorClass.CONNECTION
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.CONNECTION
    wrapped = _blanket("Failed to read the firmware inventory", _status_error(status))
    assert classify_error(wrapped) is ErrorClass.CONNECTION
    assert classify_error(_through_temporal(wrapped), converted=True) is ErrorClass.CONNECTION


def test_refused_http_credentials_are_a_connection_error_for_the_run() -> None:
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), REGISTERED_ACTIVITIES, [])
    failed = _activity_error("validate_hostname", _through_temporal(_status_error(401)))
    assert interceptor.attribute(failed) == ("device", ErrorClass.CONNECTION)


def test_refused_credentials_are_read_from_the_message_httpx_delivers() -> None:
    delivered = ApplicationError(
        "Client error '401 Unauthorized' for url 'https://bmc.example/redfish/v1/Systems'",
        type="HTTPStatusError",
    )
    assert classify_error(delivered, converted=True) is ErrorClass.CONNECTION


def test_other_http_status_is_not_a_connection_error_on_either_counter() -> None:
    raised = _status_error(500)
    assert classify_error(raised) is ErrorClass.INTERNAL
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.INTERNAL


def test_status_in_the_message_of_another_error_is_not_read_as_refused_credentials() -> None:
    delivered = ApplicationError("401 Client Error: Unauthorized for url: x", type="ParseError")
    assert classify_error(delivered, converted=True) is ErrorClass.INTERNAL


def test_refused_credentials_raised_with_another_message_reach_a_workflow_without_a_status() -> (
    None
):
    """The response does not cross Temporal, so only the activity counter sees the status."""
    response = requests.Response()
    response.status_code = 401
    raised = requests.HTTPError("BMC rejected the session", response=response)
    assert classify_error(raised) is ErrorClass.CONNECTION
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.INTERNAL


def _reraised_in_handler(defect: Exception, *, suppress: bool) -> BaseException:
    """Return a blanket wrapper raised without ``from``, or ``from None``."""
    try:
        try:
            raise defect
        except Exception as error:
            if suppress:
                raise ApplicationError(f"Failed to get running firmware: {error}") from None
            raise ApplicationError(f"Failed to get running firmware: {error}")
    except ApplicationError as raised:
        return raised


def test_defect_reraised_without_from_is_internal_on_both_counters() -> None:
    """Temporal delivers the handled error as the cause, so both counters must peel to it."""
    raised = _reraised_in_handler(KeyError("actual-firmware"), suppress=False)
    assert classify_error(raised) is ErrorClass.INTERNAL
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.INTERNAL


def test_defect_reraised_from_none_is_validation_on_both_counters() -> None:
    raised = _reraised_in_handler(KeyError("actual-firmware"), suppress=True)
    assert classify_error(raised) is ErrorClass.VALIDATION
    assert classify_error(_through_temporal(raised), converted=True) is ErrorClass.VALIDATION


def test_defect_an_activity_reraised_is_internal_for_the_run() -> None:
    raised = _blanket("Failed to get running firmware", KeyError("actual-firmware"))
    interceptor = WorkflowOutcomeInterceptor(Mock(spec=MetricMeter), REGISTERED_ACTIVITIES, [])
    failed = _activity_error("get_firmware", _through_temporal(raised))
    assert interceptor.attribute(failed)[1] is ErrorClass.INTERNAL


class _Run(WorkflowInboundInterceptor):
    """Innermost interceptor: stands in for the workflow's run method and signal handlers."""

    def __init__(self, run: Callable[[], Awaitable[Any]]) -> None:
        self._run = run

    async def execute_workflow(self, input: ExecuteWorkflowInput) -> Any:
        return await self._run()

    async def handle_signal(self, input: HandleSignalInput) -> None:
        """Raise what the signal carries, as a handler that rejects it does."""
        for raised in input.args:
            raise raised


@workflow.defn(name=WORKFLOW_TYPE)
class _RegisteredValidation:
    @workflow.run
    async def run(self) -> None:
        """Registered with the worker under the type the tests close runs of."""


@workflow.defn(name="BackupWorkflow")
class _RegisteredBackup:
    @workflow.run
    async def run(self) -> None:
        """A second registered type."""


@workflow.defn(dynamic=True)
class _RegisteredDynamic:
    @workflow.run
    async def run(self, args: Sequence[RawValue]) -> None:
        """The catch-all workflow has no type name of its own."""


class _NotAWorkflow:
    """A class a registry could hand over that carries no ``@workflow.defn``."""


class _CurrentRun:
    """The run whose code is executing, which ``workflow.info()`` describes.

    The ``runtime`` fixture starts both attributes afresh for each test.
    """

    numbers = itertools.count(1)
    run_id = "run-0"


class _StartedRun:
    """One workflow instance, which the SDK gives one inbound interceptor."""

    def __init__(
        self,
        inbound: WorkflowInboundInterceptor,
        run: Callable[[], Awaitable[Any]],
        run_id: str,
    ) -> None:
        self._inbound = inbound
        self._run = run
        self._run_id = run_id

    async def signal(self, raised: BaseException | None = None) -> None:
        """Deliver a signal whose handler raises ``raised``, or returns without it."""
        _CurrentRun.run_id = self._run_id
        await self._inbound.handle_signal(
            HandleSignalInput(signal="retry", args=[raised] if raised else [], headers={})
        )

    async def finish(self) -> Any:
        """Let the run method return or raise."""
        _CurrentRun.run_id = self._run_id
        return await self._inbound.execute_workflow(
            ExecuteWorkflowInput(type=object, run_fn=self._run, args=(), headers={})
        )


class _Recorder:
    """An interceptor wired to a meter whose counter remembers every sample."""

    def __init__(
        self,
        workflows: Iterable[type[Any]] = (),
        export: Callable[..., None] | None = None,
    ) -> None:
        self.meter = Mock(spec=MetricMeter)
        self.counter = self.meter.create_counter.return_value
        # Set before the interceptor exists, to fault what it exports as it starts.
        self.counter.add.side_effect = export
        self.interceptor = WorkflowOutcomeInterceptor(self.meter, REGISTERED_ACTIVITIES, workflows)

    def start(self, outcome: Any = "done", run_id: str | None = None) -> _StartedRun:
        """Start a run that returns ``outcome``, or raises it when it is an exception.

        Each call is a new workflow instance. Pass the ``run_id`` of an earlier
        one for the instance the SDK creates to run the same run's code again.
        """

        async def run() -> Any:
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        inbound_class = self.interceptor.workflow_interceptor_class(
            WorkflowInterceptorClassInput(unsafe_extern_functions={})
        )
        return _StartedRun(
            inbound_class(_Run(run)), run, run_id or f"run-{next(_CurrentRun.numbers)}"
        )

    async def close(self, outcome: Any = "done", run_id: str | None = None) -> Any:
        """Run a workflow to the end of its run method."""
        return await self.start(outcome, run_id).finish()

    @property
    def increments(self) -> list[dict[str, str]]:
        return [sample.args[1] for sample in self.counter.add.call_args_list if sample.args[0] == 1]

    @property
    def zeroes(self) -> list[dict[str, str]]:
        return [sample.args[1] for sample in self.counter.add.call_args_list if sample.args[0] == 0]


def _labels(
    outcome: str,
    dependency: str = "none",
    error_class: str = "none",
    workflow_type: str = WORKFLOW_TYPE,
) -> dict[str, str]:
    return {
        "workflow_type": workflow_type,
        "outcome": outcome,
        "dependency": dependency,
        "error_class": error_class,
    }


class _WorkflowRuntime:
    """The parts of the Temporal workflow runtime that the interceptor reads."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.workflow_type = WORKFLOW_TYPE
        self.replaying = False
        # None until the server asks the run to cancel, as the SDK reports it.
        self.cancellation_reason: str | None = None
        # Run IDs start again with each test, whatever ran before it.
        monkeypatch.setattr(_CurrentRun, "numbers", itertools.count(1))
        monkeypatch.setattr(_CurrentRun, "run_id", "run-0")
        monkeypatch.setattr(
            workflow,
            "info",
            lambda: SimpleNamespace(workflow_type=self.workflow_type, run_id=_CurrentRun.run_id),
        )
        monkeypatch.setattr(workflow.unsafe, "is_replaying", lambda: self.replaying)
        # Read by the workflow logger, which stays quiet during replay.
        monkeypatch.setattr(workflow.unsafe, "is_replaying_history_events", lambda: self.replaying)
        # The SDK's rule for a worker with no extra failure exception types.
        monkeypatch.setattr(
            workflow,
            "is_failure_exception",
            lambda error: isinstance(error, FailureError | asyncio.TimeoutError),
        )
        monkeypatch.setattr(workflow, "cancellation_reason", lambda: self.cancellation_reason)
        monkeypatch.setattr(workflow, "payload_converter", DefaultPayloadConverter)


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> _WorkflowRuntime:
    return _WorkflowRuntime(monkeypatch)


@pytest.mark.usefixtures("runtime")
class TestWorkflowOutcomeInterceptor:
    def test_counter_is_created_once_with_the_published_name(self) -> None:
        recorder = _Recorder()
        recorder.meter.create_counter.assert_called_once()
        assert recorder.meter.create_counter.call_args.args[0] == WORKFLOW_OUTCOME_METRIC

    async def test_success(self) -> None:
        recorder = _Recorder()
        assert await recorder.close("done") == "done"
        assert recorder.increments == [_labels("success")]

    async def test_device_activity_timeout_fails_the_run(self) -> None:
        """An unreachable switch: the stage fails, nobody retries it, and the run closes."""
        recorder = _Recorder()
        error = _workflow_failure(_stage_retry_timeout(_activity_timeout()))
        with pytest.raises(WorkflowRuntimeFailure) as caught:
            await recorder.close(error)
        assert caught.value is error
        assert recorder.increments == [_labels("failure", "device", "timeout")]

    async def test_dcim_data_error_fails_the_run(self) -> None:
        recorder = _Recorder()
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_stage_failure(_dcim_lookup_failure())))
        assert recorder.increments == [_labels("failure", "dcim", "dcim_data")]

    async def test_failure_is_attributed_to_the_activity_not_the_error_alone(self) -> None:
        """A device activity that fails on a DCIM record is still a device failure."""
        recorder = _Recorder()
        failed = _activity_failure("validate_hostname", DCIMNotFoundError("no such device"))
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_stage_failure(failed)))
        assert recorder.increments == [_labels("failure", "device", "dcim_data")]

    async def test_child_workflow_failure_is_attributed_to_the_childs_activity(self) -> None:
        recorder = _Recorder()
        child = _workflow_failure(_stage_retry_timeout(_activity_timeout()))
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_stage_failure(_child_workflow_failure(child))))
        assert recorder.increments == [_labels("failure", "device", "timeout")]

    async def test_unregistered_or_undeclared_activity_is_unclassified(self) -> None:
        recorder = _Recorder()
        for activity_type in ("third_party_activity", "activity_on_another_worker"):
            with pytest.raises(WorkflowRuntimeFailure):
                await recorder.close(_workflow_failure(_activity_timeout(activity_type)))
        assert recorder.increments == [_labels("failure", "unclassified", "timeout")] * 2

    async def test_error_in_workflow_code_is_internal(self) -> None:
        """The wrappers every run adds do not make a defect look deliberate."""
        recorder = _Recorder()
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_stage_failure(KeyError("device"))))
        assert recorder.increments == [_labels("failure", "none", "internal")]

    async def test_error_raised_on_purpose_by_workflow_code_is_validation(self) -> None:
        recorder = _Recorder()
        rejected = ApplicationError("no devices matched the request", non_retryable=True)
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(rejected))
        assert recorder.increments == [_labels("failure", "none", "validation")]

    async def test_type_set_by_workflow_code_is_not_read_as_a_class_name(self) -> None:
        """The run raised it, so its class is known and the type is the author's label."""
        recorder = _Recorder()
        rejected = ApplicationError("invalid selection", type="ValueError", non_retryable=True)
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(rejected))
        assert recorder.increments == [_labels("failure", "none", "validation")]

    async def test_error_from_a_childs_workflow_code_is_read_as_delivered(self) -> None:
        """A child's failure arrives converted, so its type does name the class raised."""
        recorder = _Recorder()
        child = _workflow_failure(_stage_failure(ValueError("bad interface name")))
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_stage_failure(_child_workflow_failure(child))))
        assert recorder.increments == [_labels("failure", "none", "internal")]

    @pytest.mark.parametrize("reason", ["operator stopped the rollout", ""])
    async def test_cancelled(self, runtime: _WorkflowRuntime, reason: str) -> None:
        """A request with an empty reason is still a request."""
        runtime.cancellation_reason = reason
        recorder = _Recorder()
        with pytest.raises(asyncio.CancelledError):
            await recorder.close(asyncio.CancelledError())
        with pytest.raises(CancelledError):
            await recorder.close(CancelledError("Workflow cancelled"))
        with pytest.raises(ActivityError):
            await recorder.close(_activity_error("validate_hostname", CancelledError("Cancelled")))
        assert recorder.increments == [_labels("cancelled")] * 3

    async def test_cancellation_nobody_requested_fails_the_run(self) -> None:
        """Workflow code cancelled its own work, which the SDK closes as a failure."""
        recorder = _Recorder()
        with pytest.raises(asyncio.CancelledError):
            await recorder.close(asyncio.CancelledError())
        with pytest.raises(CancelledError):
            await recorder.close(CancelledError("Cancelled"))
        with pytest.raises(ActivityError):
            await recorder.close(_activity_error("validate_hostname", CancelledError("Cancelled")))
        assert recorder.increments == [
            _labels("failure", "none", "internal"),
            _labels("failure", "none", "internal"),
            _labels("failure", "device", "internal"),
        ]

    async def test_signal_handler_failure_closes_the_run(self) -> None:
        """The SDK fails the run on what a signal handler raises; the run method never sees it."""
        recorder = _Recorder()
        run = recorder.start()
        with pytest.raises(ApplicationError):
            await run.signal(ApplicationError("no such stage", non_retryable=True))
        assert recorder.increments == [_labels("failure", "none", "validation")]

    async def test_run_closed_by_a_signal_handler_is_counted_once(self) -> None:
        """The run method can still return in the workflow task the handler failed in."""
        recorder = _Recorder()
        run = recorder.start()
        with pytest.raises(ApplicationError):
            await run.signal(ApplicationError("no such stage", non_retryable=True))
        with pytest.raises(ApplicationError):
            await run.signal(ApplicationError("no such stage", non_retryable=True))
        await run.finish()
        assert recorder.increments == [_labels("failure", "none", "validation")]

    async def test_signal_that_does_not_close_the_run_is_not_counted(self) -> None:
        """A handler that returns, or that fails only its workflow task, leaves the run open."""
        recorder = _Recorder()
        run = recorder.start()
        await run.signal()
        with pytest.raises(KeyError):
            await run.signal(KeyError("stage"))
        assert recorder.increments == []
        await run.finish()
        assert recorder.increments == [_labels("success")]

    async def test_signal_handler_can_cancel_or_continue_the_run(
        self, runtime: _WorkflowRuntime
    ) -> None:
        recorder = _Recorder()
        with pytest.raises(workflow.ContinueAsNewError):
            await recorder.start().signal(_ContinueAsNew())
        runtime.cancellation_reason = ""
        with pytest.raises(asyncio.CancelledError):
            await recorder.start().signal(asyncio.CancelledError())
        assert recorder.increments == [_labels("continued_as_new"), _labels("cancelled")]

    async def test_result_that_cannot_be_converted_is_not_a_closed_run(self) -> None:
        """The SDK fails the workflow task on such a result, and the run stays open."""
        recorder = _Recorder()
        unconvertible = object()
        assert await recorder.close(unconvertible) is unconvertible
        assert recorder.increments == []

    async def test_continued_as_new(self) -> None:
        recorder = _Recorder()
        with pytest.raises(workflow.ContinueAsNewError):
            await recorder.close(_ContinueAsNew())
        assert recorder.increments == [_labels("continued_as_new")]

    async def test_workflow_task_failure_is_not_a_closed_run(self) -> None:
        """Temporal retries the task after an unexpected exception; the run stays open."""
        recorder = _Recorder()
        with pytest.raises(KeyError):
            await recorder.close(KeyError("device"))
        assert recorder.increments == []

    async def test_close_run_again_by_the_same_worker_is_counted_once(self) -> None:
        """The server rejected the first close, so the SDK runs the closing task again."""
        recorder = _Recorder()
        await recorder.close("done", run_id="rejected-close")
        await recorder.close("done", run_id="rejected-close")
        assert recorder.increments == [_labels("success")]

    async def test_close_run_again_keeps_the_outcome_of_the_first_attempt(self) -> None:
        """The counter cannot take back a sample, so the second attempt adds nothing."""
        recorder = _Recorder()
        await recorder.close("done", run_id="rejected-close")
        failed = _workflow_failure(_stage_failure(KeyError("device")))
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(failed, run_id="rejected-close")
        assert recorder.increments == [_labels("success")]

    async def test_distinct_runs_of_one_workflow_type_are_each_counted(self) -> None:
        recorder = _Recorder()
        for _ in range(3):
            await recorder.close("done")
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_stage_failure(KeyError("device"))))
        assert recorder.increments == [
            *[_labels("success")] * 3,
            _labels("failure", "none", "internal"),
        ]

    async def test_close_run_again_after_a_failed_export_is_counted(self) -> None:
        """A run is remembered only once its sample is in."""
        faults = [RuntimeError("exporter is down")]

        def export(value: int, labels: dict[str, str]) -> None:
            if value == 1 and faults:
                raise faults.pop()

        recorder = _Recorder(export=export)
        await recorder.close("done", run_id="rejected-close")
        assert not faults
        await recorder.close("done", run_id="rejected-close")
        await recorder.close("done", run_id="rejected-close")
        # The first sample was lost with the export, the second went in.
        assert recorder.increments == [_labels("success")] * 2

    async def test_remembered_runs_stay_bounded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A long-lived worker forgets the oldest run once it remembers the limit."""
        monkeypatch.setattr("nv_config_manager_workflows.workflow_outcomes._REMEMBERED_RUNS", 3)
        recorder = _Recorder()
        for number in range(5):
            await recorder.close("done", run_id=f"closed-{number}")
        assert len(recorder.increments) == 5

        for remembered in ("closed-2", "closed-3", "closed-4"):
            await recorder.close("done", run_id=remembered)
        assert len(recorder.increments) == 5

        for forgotten in ("closed-0", "closed-1"):
            await recorder.close("done", run_id=forgotten)
        assert len(recorder.increments) == 7

    async def test_replay_and_cache_eviction_record_nothing(
        self, runtime: _WorkflowRuntime
    ) -> None:
        """The SDK evicts a run by cancelling it under replay; the run is still open."""
        runtime.replaying = True
        recorder = _Recorder()
        await recorder.close("done")
        with pytest.raises(asyncio.CancelledError):
            await recorder.close(asyncio.CancelledError())
        with pytest.raises(WorkflowRuntimeFailure):
            await recorder.close(_workflow_failure(_activity_timeout()))
        assert recorder.increments == []

    async def test_every_series_starts_at_zero_once(self) -> None:
        """The first failure must be an increase from zero, not a new series."""
        recorder = _Recorder()
        await recorder.close()
        await recorder.close()

        dependencies = ("device", "external", "dcim", "internal", "none", "unclassified")
        error_classes = ("timeout", "connection", "dcim_data", "validation", "internal")
        assert recorder.zeroes == [
            _labels("success"),
            _labels("cancelled"),
            _labels("continued_as_new"),
            *(
                _labels("failure", dependency, error_class)
                for dependency in dependencies
                for error_class in error_classes
            ),
        ]
        # Zeroes are exported before the first real sample.
        assert recorder.counter.add.call_args_list[len(recorder.zeroes)] == call(
            1, _labels("success")
        )
        assert len(recorder.increments) == 2

    async def test_series_start_at_zero_per_workflow_type(self, runtime: _WorkflowRuntime) -> None:
        recorder = _Recorder()
        await recorder.close()
        runtime.workflow_type = "BackupWorkflow"
        await recorder.close()
        assert {labels["workflow_type"] for labels in recorder.zeroes} == {
            WORKFLOW_TYPE,
            "BackupWorkflow",
        }
        assert recorder.increments[1] == _labels("success", workflow_type="BackupWorkflow")

    async def test_series_are_started_again_after_a_failed_first_attempt(self) -> None:
        """A type is not marked as started until every zero has been exported."""
        recorder = _Recorder()
        recorder.counter.add.side_effect = [None, None, RuntimeError("exporter is gone")]
        await recorder.close()
        recorder.counter.add.reset_mock(side_effect=True)

        await recorder.close()

        assert len(recorder.zeroes) == 33
        assert recorder.increments == [_labels("success")]

    async def test_registered_workflows_start_at_zero_with_the_worker(self) -> None:
        """Prometheus must have scraped the zero before the first run of a type closes."""
        recorder = _Recorder([_RegisteredValidation, _RegisteredBackup])
        assert len(recorder.zeroes) == 66
        assert [labels["workflow_type"] for labels in recorder.zeroes] == (
            [WORKFLOW_TYPE] * 33 + ["BackupWorkflow"] * 33
        )

        await recorder.close()

        # The run found its series already there.
        assert len(recorder.zeroes) == 66
        assert recorder.increments == [_labels("success")]

    async def test_unregistered_type_still_starts_at_zero_with_its_first_run(
        self, runtime: _WorkflowRuntime
    ) -> None:
        recorder = _Recorder([_RegisteredBackup])
        runtime.workflow_type = "WorkflowTheRegistryDidNotList"
        await recorder.close()
        assert [labels["workflow_type"] for labels in recorder.zeroes] == (
            ["BackupWorkflow"] * 33 + ["WorkflowTheRegistryDidNotList"] * 33
        )

    def test_classes_without_a_workflow_type_are_skipped_at_start(self) -> None:
        recorder = _Recorder([_RegisteredDynamic, _NotAWorkflow, _RegisteredBackup])
        assert {labels["workflow_type"] for labels in recorder.zeroes} == {"BackupWorkflow"}

    async def test_fault_while_starting_does_not_stop_the_worker(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The worker still starts, and the first run of the type exports its zeros."""
        faults = iter([None, None, RuntimeError("exporter is gone")])

        def export(*_sample: Any) -> None:
            fault = next(faults, None)
            if fault is not None:
                raise fault

        with caplog.at_level(logging.WARNING):
            recorder = _Recorder([_RegisteredValidation], export)
        assert WORKFLOW_TYPE in caplog.text
        recorder.counter.add.reset_mock()

        await recorder.close()

        assert len(recorder.zeroes) == 33
        assert recorder.increments == [_labels("success")]

    async def test_recording_failure_does_not_change_the_result(self) -> None:
        recorder = _Recorder()
        recorder.counter.add.side_effect = RuntimeError("exporter is gone")
        assert await recorder.close("done") == "done"

    async def test_recording_failure_does_not_mask_the_workflow_error(self) -> None:
        recorder = _Recorder()
        recorder.counter.add.side_effect = RuntimeError("exporter is gone")
        error = _workflow_failure(_activity_timeout())
        with pytest.raises(WorkflowRuntimeFailure) as caught:
            await recorder.close(error)
        assert caught.value is error
