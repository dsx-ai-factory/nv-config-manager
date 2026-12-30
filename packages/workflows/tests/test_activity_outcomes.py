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
"""Tests for the activity outcome counter and its dependency declarations."""

import asyncio
import dataclasses
import errno
import functools
import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock, call

import pytest
import requests
import responses
from aioresponses import aioresponses
from nv_config_manager_dcim.errors import (
    DCIMConnectivityError,
    DCIMError,
    DCIMInvalidDataError,
    DCIMNotFoundError,
    DCIMProviderConfigurationError,
    DCIMReadCancelledError,
)
from pydantic import BaseModel, ValidationError
from temporalio import activity
from temporalio.common import MetricMeter
from temporalio.exceptions import ApplicationError, CancelledError
from temporalio.testing import ActivityEnvironment
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput

from nv_config_manager_workflows.activities.bmc import (
    RedfishHostInput,
    power_on_host,
    set_redfish_password,
)
from nv_config_manager_workflows.activities.builtin import BUILTIN_ACTIVITIES
from nv_config_manager_workflows.activities.device import validate_hostname
from nv_config_manager_workflows.activities.ufm import GetUFMPortsInput, get_ib_ports
from nv_config_manager_workflows.activity_outcomes import (
    ACTIVITY_OUTCOME_METRIC,
    UNCLASSIFIED_DEPENDENCY,
    ActivityDependency,
    ActivityOutcomeInterceptor,
    ErrorClass,
    activity_dependency,
    classify_error,
    declared_dependency,
)
from nv_config_manager_workflows.clients.device.cumulus import CumulusConnection
from nv_config_manager_workflows.clients.device.exceptions import (
    DeviceAuthenticationException,
    NetworkDeviceException,
)
from nv_config_manager_workflows.clients.redfish.bluefield import Bluefield3RedfishConnection
from nv_config_manager_workflows.clients.redfish.models import RedfishHost, RedfishVendor
from nv_config_manager_workflows.clients.ufm import (
    UFMAuthError,
    UFMClient,
    UFMCredentialsRejectedError,
)
from nv_config_manager_workflows.registration.contract import activity_name
from nv_config_manager_workflows.runtime import (
    DeviceConnectionNotConfiguredError,
    configure_redfish_connection,
    configure_ufm_client,
)


class _RunActivity(ActivityInboundInterceptor):
    """Innermost interceptor: call the activity the way the worker would."""

    def __init__(self) -> None:
        pass

    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        result = input.fn(*input.args)
        if asyncio.iscoroutine(result):
            return await result
        return result


class _Recorder:
    """An interceptor wired to a meter whose counter remembers every sample."""

    def __init__(self) -> None:
        self.meter = Mock(spec=MetricMeter)
        self.interceptor = ActivityOutcomeInterceptor(self.meter)
        self.counter = self.meter.create_counter.return_value

    async def run(self, fn: Callable[..., Any], *, env: ActivityEnvironment | None = None) -> Any:
        environment = env or _environment()
        inbound = self.interceptor.intercept_activity(_RunActivity())

        async def invoke() -> Any:
            return await inbound.execute_activity(
                ExecuteActivityInput(fn=fn, args=(), executor=None, headers={})
            )

        return await environment.run(invoke)

    @property
    def increments(self) -> list[dict[str, str]]:
        return [sample.args[1] for sample in self.counter.add.call_args_list if sample.args[0] == 1]

    @property
    def zeroes(self) -> list[dict[str, str]]:
        return [sample.args[1] for sample in self.counter.add.call_args_list if sample.args[0] == 0]


def _environment(
    activity_type: str = "validate_hostname",
    workflow_type: str | None = "DeviceCableValidationWorkflow",
) -> ActivityEnvironment:
    env = ActivityEnvironment()
    now = datetime.now(UTC)
    env.info = dataclasses.replace(
        env.info,
        activity_type=activity_type,
        workflow_type=workflow_type,
        scheduled_time=now,
        started_time=now,
        start_to_close_timeout=timedelta(minutes=1),
        schedule_to_close_timeout=None,
    )
    return env


def _past_its_deadline(**overrides: Any) -> ActivityEnvironment:
    env = _environment()
    env.info = dataclasses.replace(env.info, **overrides)
    return env


def _labels(outcome: str, error_class: str, dependency: str = "device") -> dict[str, str]:
    return {
        "activity_type": "validate_hostname",
        "workflow_type": "DeviceCableValidationWorkflow",
        "dependency": dependency,
        "outcome": outcome,
        "error_class": error_class,
    }


@activity_dependency(ActivityDependency.DEVICE)
async def _device_activity() -> str:
    return "ok"


def _raising(error: BaseException) -> Callable[[], Any]:
    @activity_dependency(ActivityDependency.DEVICE)
    async def fail() -> None:
        raise error

    return fail


class TestDependencyDeclarations:
    def test_every_builtin_activity_declares_a_dependency(self) -> None:
        """A new activity cannot ship without saying what it depends on."""
        undeclared = sorted(
            str(activity_name(fn)) for fn in BUILTIN_ACTIVITIES if declared_dependency(fn) is None
        )
        assert undeclared == [], (
            "Declare each with @activity_dependency(ActivityDependency.<...>) "
            "directly under its @activity.defn"
        )

    def test_declaration_keeps_the_temporal_definition(self) -> None:
        assert activity_name(validate_hostname) == "validate_hostname"
        assert declared_dependency(validate_hostname) is ActivityDependency.DEVICE

    def test_declaration_is_found_through_wrappers_and_bound_methods(self) -> None:
        class Activities:
            @activity_dependency(ActivityDependency.EXTERNAL)
            def reset(self) -> None: ...

        @functools.wraps(_device_activity)
        async def wrapped() -> str:
            return await _device_activity()

        del wrapped.__dict__["__nvcm_activity_dependency__"]

        assert declared_dependency(Activities().reset) is ActivityDependency.EXTERNAL
        assert declared_dependency(functools.partial(_device_activity)) is ActivityDependency.DEVICE
        assert declared_dependency(wrapped) is ActivityDependency.DEVICE

    def test_undeclared_callable_has_no_dependency(self) -> None:
        assert declared_dependency(len) is None

    def test_declaration_rejects_an_unknown_dependency(self) -> None:
        with pytest.raises(ValueError, match="switch"):
            activity_dependency("switch")  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]


def _chained(outer: BaseException, cause: BaseException) -> BaseException:
    outer.__cause__ = cause
    return outer


class _Model(BaseModel):
    count: int


def _pydantic_error() -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        _Model(count="many")  # type: ignore[arg-type]
    return caught.value


class NetmikoTimeoutException(Exception):
    """Stands in for a client library that this package does not import."""


class NoValidConnectionsError(Exception):
    """Stands in for paramiko's error, which is not a ConnectionError subclass."""


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError("timed out"), ErrorClass.TIMEOUT),
        (requests.exceptions.ConnectTimeout("connect"), ErrorClass.TIMEOUT),
        (requests.exceptions.ReadTimeout("read"), ErrorClass.TIMEOUT),
        (NetmikoTimeoutException("ssh"), ErrorClass.TIMEOUT),
        (ConnectionRefusedError("refused"), ErrorClass.CONNECTION),
        (requests.exceptions.ConnectionError("pool"), ErrorClass.CONNECTION),
        (OSError(errno.EHOSTUNREACH, "No route to host"), ErrorClass.CONNECTION),
        (socket.gaierror("Name or service not known"), ErrorClass.CONNECTION),
        (NoValidConnectionsError("ssh"), ErrorClass.CONNECTION),
        (DCIMConnectivityError("unavailable"), ErrorClass.CONNECTION),
        (DCIMReadCancelledError("cancelled"), ErrorClass.CONNECTION),
        (DCIMError("GraphQL errors"), ErrorClass.DCIM_DATA),
        (DCIMNotFoundError("missing"), ErrorClass.DCIM_DATA),
        (DCIMInvalidDataError("bad record"), ErrorClass.DCIM_DATA),
        (DCIMProviderConfigurationError("no url"), ErrorClass.INTERNAL),
        (DeviceConnectionNotConfiguredError("no provider"), ErrorClass.INTERNAL),
        (ApplicationError("hostname does not match", non_retryable=True), ErrorClass.VALIDATION),
        (_pydantic_error(), ErrorClass.VALIDATION),
        (FileNotFoundError(errno.ENOENT, "missing"), ErrorClass.INTERNAL),
        (KeyError("device"), ErrorClass.INTERNAL),
        (ValueError("unexpected"), ErrorClass.INTERNAL),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, BaseException) else value.value,
)
def test_classify_error(error: BaseException, expected: ErrorClass) -> None:
    assert classify_error(error) is expected


def test_classify_error_reads_the_cause_behind_a_generic_wrapper() -> None:
    """Activities re-raise provider errors as ApplicationError; the cause still decides."""
    wrapped = _chained(
        ApplicationError("GraphQL errors", non_retryable=True), DCIMError("GraphQL errors")
    )
    assert classify_error(wrapped) is ErrorClass.DCIM_DATA


def test_classify_error_prefers_the_outermost_specific_error() -> None:
    wrapped = _chained(DCIMConnectivityError("unavailable"), KeyError("payload"))
    assert classify_error(wrapped) is ErrorClass.CONNECTION


def _blanket(context: str, cause: BaseException) -> ApplicationError:
    """Re-raise the way ``except Exception`` handlers in activities do."""
    wrapper = ApplicationError(f"{context}: {cause!s}")
    wrapper.__cause__ = cause
    return wrapper


@pytest.mark.parametrize(
    "defect",
    [
        AttributeError("'NoneType' object has no attribute 'items'"),
        KeyError("actual-firmware"),
        TypeError("string indices must be integers, not 'str'"),
        # str() of an exception raised without a message is empty.
        AssertionError(),
    ],
)
def test_classify_error_keeps_a_defect_internal_behind_a_blanket_wrapper(
    defect: Exception,
) -> None:
    wrapped = _blanket("Failed to get running firmware", defect)
    assert classify_error(wrapped) is ErrorClass.INTERNAL


def test_classify_error_keeps_a_defect_internal_behind_nested_blanket_wrappers() -> None:
    inner = _blanket("Failed to get device firmware bundle", AttributeError("no attribute 'id'"))
    middle = _blanket("Failed to get desired firmware and OS", inner)
    assert classify_error(_blanket("Failed to compare versions", middle)) is ErrorClass.INTERNAL


def test_classify_error_keeps_a_validation_error_behind_a_blanket_wrapper() -> None:
    deliberate = ApplicationError("No reported version found for bmc", non_retryable=True)
    wrapped = _blanket("Failed to get desired firmware and OS", deliberate)
    assert classify_error(wrapped) is ErrorClass.VALIDATION


def test_classify_error_keeps_a_connection_error_behind_a_blanket_wrapper() -> None:
    wrapped = _blanket("Failed to get current OS", ConnectionResetError("reset by peer"))
    assert classify_error(wrapped) is ErrorClass.CONNECTION


def test_classify_error_keeps_a_lookup_failure_reported_in_its_own_words() -> None:
    """A handler written for a missing key raises a validation error on purpose."""
    wrapped = _chained(
        ApplicationError("No hostname configured for leaf1", non_retryable=True),
        KeyError("hostname"),
    )
    assert classify_error(wrapped) is ErrorClass.VALIDATION


def test_classify_error_keeps_an_authored_message_that_quotes_the_missing_key() -> None:
    wrapped = _chained(
        ApplicationError("No value configured for 'hostname' on leaf1", non_retryable=True),
        KeyError("hostname"),
    )
    assert classify_error(wrapped) is ErrorClass.VALIDATION


def test_classify_error_reads_other_exceptions_behind_a_blanket_wrapper_as_validation() -> None:
    """A ValueError is raised on purpose too often to be counted as a defect."""
    wrapped = _blanket("Failed to get current OS", ValueError("No version information found"))
    assert classify_error(wrapped) is ErrorClass.VALIDATION


def test_classify_error_needs_an_application_error_to_call_a_wrapper_deliberate() -> None:
    wrapped = _chained(RuntimeError("Failed: bad value"), ValueError("bad value"))
    assert classify_error(wrapped) is ErrorClass.INTERNAL


def test_classify_error_keeps_a_translated_client_error_as_validation() -> None:
    class RenderRejected(Exception):
        pass

    cause = RenderRejected("422 unknown variable")
    wrapped = _chained(
        ApplicationError(
            f"Invalid render input for device leaf1: {cause}", type="RenderInputError"
        ),
        cause,
    )
    assert classify_error(wrapped) is ErrorClass.VALIDATION


@responses.activate
@pytest.mark.parametrize("status", [401, 403])
def test_classify_error_counts_refused_cumulus_credentials_as_connection(status: int) -> None:
    connection = CumulusConnection(
        "192.0.2.1", settings={"username": "admin", "passwords": ["old", "new"], "mock": False}
    )
    responses.add(responses.GET, "https://192.0.2.1:8765/nvue_v1/bridge/domain", status=status)

    with pytest.raises(NetworkDeviceException, match="All passwords failed") as caught:
        connection.get_mac_table()
    connection.close()

    assert len(responses.calls) == 2
    assert isinstance(caught.value.__cause__, DeviceAuthenticationException)
    assert classify_error(caught.value) is ErrorClass.CONNECTION


@responses.activate
def test_classify_error_leaves_other_cumulus_failures_as_they_were() -> None:
    connection = CumulusConnection(
        "192.0.2.1", settings={"username": "admin", "passwords": ["password"], "mock": False}
    )
    connection.disable_retries()
    responses.add(responses.GET, "https://192.0.2.1:8765/nvue_v1/bridge/domain", status=500)

    with pytest.raises(NetworkDeviceException, match="HTTP500") as caught:
        connection.get_mac_table()
    connection.close()

    assert classify_error(caught.value) is ErrorClass.VALIDATION


def test_classify_error_survives_a_cyclic_chain() -> None:
    first = RuntimeError("first")
    second = RuntimeError("second")
    first.__cause__ = second
    second.__cause__ = first
    assert classify_error(first) is ErrorClass.INTERNAL


class TestActivityOutcomeInterceptor:
    def test_counter_is_created_once_with_the_published_name(self) -> None:
        recorder = _Recorder()
        recorder.meter.create_counter.assert_called_once()
        assert recorder.meter.create_counter.call_args.args[0] == ACTIVITY_OUTCOME_METRIC

    async def test_success(self) -> None:
        recorder = _Recorder()
        assert await recorder.run(_device_activity) == "ok"
        assert recorder.increments == [_labels("success", "none")]

    async def test_sync_activity(self) -> None:
        @activity_dependency(ActivityDependency.NONE)
        def format_report() -> int:
            return 3

        recorder = _Recorder()
        assert await recorder.run(format_report) == 3
        assert recorder.increments == [_labels("success", "none", dependency="none")]

    async def test_failure_is_classified_and_reraised(self) -> None:
        recorder = _Recorder()
        error = requests.exceptions.ConnectionError("No route to host")
        with pytest.raises(requests.exceptions.ConnectionError) as caught:
            await recorder.run(_raising(error))
        assert caught.value is error
        assert recorder.increments == [_labels("failure", "connection")]

    async def test_server_timeout(self) -> None:
        env = _environment()

        @activity_dependency(ActivityDependency.DEVICE)
        async def hang() -> None:
            env.cancel(activity.ActivityCancellationDetails(timed_out=True))
            await asyncio.sleep(3600)

        recorder = _Recorder()
        with pytest.raises(asyncio.CancelledError):
            await recorder.run(hang, env=env)
        assert recorder.increments == [_labels("timeout", "timeout")]

    async def test_server_timeout_raised_into_a_sync_activity_thread(self) -> None:
        """The SDK raises its own CancelledError inside threaded activities."""
        env = _environment()

        @activity_dependency(ActivityDependency.DEVICE)
        def blocked_on_a_socket() -> None:
            env.cancel(activity.ActivityCancellationDetails(timed_out=True))
            raise CancelledError("Cancelled") from TimeoutError("timed out")

        recorder = _Recorder()
        with pytest.raises(CancelledError):
            await recorder.run(blocked_on_a_socket, env=env)
        assert recorder.increments == [_labels("timeout", "timeout")]

    async def test_result_returned_after_a_reported_timeout_is_a_timeout(self) -> None:
        """A heartbeat timeout cancels the attempt before its start-to-close deadline."""
        env = _environment()

        @activity_dependency(ActivityDependency.DEVICE)
        async def falls_back() -> str:
            env.cancel(activity.ActivityCancellationDetails(timed_out=True))
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                return "fallback"
            return "finished"

        recorder = _Recorder()
        assert await recorder.run(falls_back, env=env) == "fallback"
        assert recorder.increments == [_labels("timeout", "timeout")]

    async def test_error_raised_after_a_reported_timeout_is_a_timeout(self) -> None:
        env = _environment()

        @activity_dependency(ActivityDependency.DEVICE)
        async def cleanup_fails() -> None:
            env.cancel(activity.ActivityCancellationDetails(timed_out=True))
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                raise RuntimeError("cleanup failed") from None

        recorder = _Recorder()
        with pytest.raises(RuntimeError, match="cleanup failed"):
            await recorder.run(cleanup_fails, env=env)
        assert recorder.increments == [_labels("timeout", "timeout")]

    async def test_result_returned_after_a_requested_cancellation_is_a_success(self) -> None:
        env = _environment()

        @activity_dependency(ActivityDependency.DEVICE)
        async def finishes_anyway() -> str:
            env.cancel(activity.ActivityCancellationDetails(cancel_requested=True))
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                return "finished"
            return "unreachable"

        recorder = _Recorder()
        assert await recorder.run(finishes_anyway, env=env) == "finished"
        assert recorder.increments == [_labels("success", "none")]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"started_time": datetime.now(UTC) - timedelta(minutes=2)},
            {
                "start_to_close_timeout": None,
                "schedule_to_close_timeout": timedelta(minutes=5),
                "scheduled_time": datetime.now(UTC) - timedelta(minutes=6),
            },
            # The SDK hands out aware datetimes; a naive one is read as UTC.
            {"started_time": datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=2)},
        ],
        ids=["start_to_close", "schedule_to_close", "naive_start"],
    )
    async def test_result_after_the_deadline_is_a_timeout(self, overrides: dict[str, Any]) -> None:
        """The server discards a late result, so the workflow saw a timeout."""
        recorder = _Recorder()
        assert await recorder.run(_device_activity, env=_past_its_deadline(**overrides)) == "ok"
        assert recorder.increments == [_labels("timeout", "timeout")]

    async def test_error_after_the_deadline_is_a_timeout(self) -> None:
        """A client library that gives up after the deadline did not cause the failure."""
        recorder = _Recorder()
        env = _past_its_deadline(started_time=datetime.now(UTC) - timedelta(minutes=2))
        with pytest.raises(requests.exceptions.ConnectionError):
            await recorder.run(_raising(requests.exceptions.ConnectionError("gone")), env=env)
        assert recorder.increments == [_labels("timeout", "timeout")]

    async def test_no_deadline_is_never_a_timeout(self) -> None:
        env = _past_its_deadline(
            start_to_close_timeout=None,
            schedule_to_close_timeout=None,
            started_time=datetime.now(UTC) - timedelta(days=1),
        )
        recorder = _Recorder()
        await recorder.run(_device_activity, env=env)
        assert recorder.increments == [_labels("success", "none")]

    async def test_requested_cancellation(self) -> None:
        env = _environment()

        @activity_dependency(ActivityDependency.DEVICE)
        async def hang() -> None:
            env.cancel()
            await asyncio.sleep(3600)

        recorder = _Recorder()
        with pytest.raises(asyncio.CancelledError):
            await recorder.run(hang, env=env)
        assert recorder.increments == [_labels("cancelled", "none")]

    async def test_undeclared_activity_is_unclassified(self) -> None:
        async def third_party() -> None: ...

        recorder = _Recorder()
        await recorder.run(third_party)
        assert recorder.increments == [
            _labels("success", "none", dependency=UNCLASSIFIED_DEPENDENCY)
        ]

    async def test_activity_without_a_workflow(self) -> None:
        recorder = _Recorder()
        await recorder.run(_device_activity, env=_environment(workflow_type=None))
        assert recorder.increments[0]["workflow_type"] == "none"

    async def test_every_series_starts_at_zero_once(self) -> None:
        """The first failure must be an increase from zero, not a new series."""
        recorder = _Recorder()
        await recorder.run(_device_activity)
        await recorder.run(_device_activity)

        assert recorder.zeroes == [
            _labels("success", "none"),
            _labels("cancelled", "none"),
            _labels("timeout", "timeout"),
            _labels("failure", "timeout"),
            _labels("failure", "connection"),
            _labels("failure", "dcim_data"),
            _labels("failure", "validation"),
            _labels("failure", "internal"),
        ]
        # Zeroes are exported before the first real sample.
        assert recorder.counter.add.call_args_list[8] == call(1, _labels("success", "none"))
        assert len(recorder.increments) == 2

    async def test_series_start_at_zero_per_workflow_type(self) -> None:
        recorder = _Recorder()
        await recorder.run(_device_activity)
        await recorder.run(_device_activity, env=_environment(workflow_type="BackupWorkflow"))
        assert {labels["workflow_type"] for labels in recorder.zeroes} == {
            "DeviceCableValidationWorkflow",
            "BackupWorkflow",
        }

    async def test_recording_failure_does_not_change_the_result(self) -> None:
        recorder = _Recorder()
        recorder.counter.add.side_effect = RuntimeError("exporter is gone")
        assert await recorder.run(_device_activity) == "ok"

    async def test_classification_failure_does_not_mask_the_activity_error(self) -> None:
        class Unprintable(Exception):
            def __str__(self) -> str:
                raise RuntimeError("cannot format this error")

        error = _chained(ApplicationError("Failed to read the device"), Unprintable())
        recorder = _Recorder()
        with pytest.raises(ApplicationError) as caught:
            await recorder.run(_raising(error))
        assert caught.value is error
        assert recorder.increments == []

    async def test_recording_failure_does_not_mask_the_activity_error(self) -> None:
        recorder = _Recorder()
        recorder.counter.add.side_effect = RuntimeError("exporter is gone")
        with pytest.raises(KeyError):
            await recorder.run(_raising(KeyError("device")))


_BMC = RedfishHost(address="192.0.2.20", vendor=RedfishVendor.BLUEFIELD)
_REDFISH = "https://192.0.2.20:443/redfish/v1"


def _use_bluefield_bmc() -> None:
    """Serve real BlueField Redfish clients, so the HTTP layer raises what it does in a worker."""
    configure_redfish_connection(
        lambda host, _role: Bluefield3RedfishConnection(
            host=host,
            username="root",
            password="initial",
            config_manager_password=lambda: "managed",
        )
    )


class TestRedfishCredentialFailures:
    """Credentials a BMC refuses are a connection failure, not a defect or a validation error."""

    @responses.activate
    @pytest.mark.parametrize("status", [401, 403])
    async def test_power_on_with_refused_credentials_is_a_connection_failure(
        self, status: int
    ) -> None:
        _use_bluefield_bmc()
        responses.add(responses.GET, f"{_REDFISH}/Systems/Bluefield", status=status)
        recorder = _Recorder()

        with pytest.raises(requests.exceptions.HTTPError):
            await recorder.run(functools.partial(power_on_host, RedfishHostInput(host=_BMC)))

        assert recorder.increments == [_labels("failure", "connection")]

    @responses.activate
    async def test_password_refused_by_both_accounts_is_a_connection_failure(self) -> None:
        _use_bluefield_bmc()
        responses.add(responses.PATCH, f"{_REDFISH}/AccountService/Accounts/root", status=401)
        responses.add(responses.GET, f"{_REDFISH}/Managers/Bluefield_BMC", status=401)
        recorder = _Recorder()

        with pytest.raises(ApplicationError, match="non-default root password"):
            await recorder.run(functools.partial(set_redfish_password, RedfishHostInput(host=_BMC)))

        assert len(responses.calls) == 2
        assert recorder.increments == [_labels("failure", "connection")]

    @responses.activate
    async def test_password_fallback_to_the_managed_account_is_a_success(self) -> None:
        _use_bluefield_bmc()
        responses.add(responses.PATCH, f"{_REDFISH}/AccountService/Accounts/root", status=401)
        responses.add(responses.GET, f"{_REDFISH}/Managers/Bluefield_BMC", json={}, status=200)
        recorder = _Recorder()

        result = await recorder.run(
            functools.partial(set_redfish_password, RedfishHostInput(host=_BMC))
        )

        assert result.host is None
        assert len(responses.calls) == 2
        assert recorder.increments == [_labels("success", "none")]

    @responses.activate
    async def test_an_unrelated_http_error_is_not_reclassified(self) -> None:
        _use_bluefield_bmc()
        responses.add(responses.GET, f"{_REDFISH}/Systems/Bluefield", status=500)
        recorder = _Recorder()

        with pytest.raises(requests.exceptions.HTTPError):
            await recorder.run(functools.partial(power_on_host, RedfishHostInput(host=_BMC)))

        assert recorder.increments == [_labels("failure", "internal")]


_UFM_PORTS = "https://ufm.example.test/ufmRest/resources/ports"
_UFM_INPUT = GetUFMPortsInput(host="ufm.example.test", site="site-1", unhealthy=False)


def _use_ufm(passwords: list[str]) -> None:
    configure_ufm_client(
        lambda _host, _site: UFMClient(
            base_url="https://ufm.example.test/ufmRest",
            username="ufm-user",
            passwords=passwords,
        )
    )


class TestUFMCredentialFailures:
    """Credentials UFM rejects are a connection failure; a missing password is not."""

    @pytest.mark.parametrize("status", [401, 403])
    async def test_credentials_rejected_for_every_password_are_a_connection_failure(
        self, status: int
    ) -> None:
        _use_ufm(["new-password", "old-password"])
        recorder = _Recorder()

        with aioresponses() as mocked:
            mocked.get(_UFM_PORTS, status=status)
            mocked.get(_UFM_PORTS, status=status)

            with pytest.raises(UFMCredentialsRejectedError, match="All 2 password attempts"):
                await recorder.run(functools.partial(get_ib_ports, _UFM_INPUT))

        assert recorder.increments == [_labels("failure", "connection", "external")]

    async def test_missing_passwords_stay_an_internal_failure(self) -> None:
        _use_ufm([])
        recorder = _Recorder()

        with aioresponses() as mocked:
            with pytest.raises(UFMAuthError, match="No UFM passwords configured"):
                await recorder.run(functools.partial(get_ib_ports, _UFM_INPUT))

            mocked.assert_not_called()

        assert recorder.increments == [_labels("failure", "internal", "external")]

    async def test_fallback_to_the_second_password_is_a_success(self) -> None:
        _use_ufm(["new-password", "old-password"])
        recorder = _Recorder()

        with aioresponses() as mocked:
            mocked.get(_UFM_PORTS, status=401)
            mocked.get(_UFM_PORTS, payload=[{"system_name": "ufm-1", "number": "1"}])

            result = await recorder.run(functools.partial(get_ib_ports, _UFM_INPUT))

        assert [port["system_name"] for port in result.ports] == ["ufm-1"]
        assert recorder.increments == [_labels("success", "none", "external")]
