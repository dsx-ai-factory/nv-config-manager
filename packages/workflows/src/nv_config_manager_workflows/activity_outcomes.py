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
"""Count activity outcomes by what the activity depends on and why it failed.

Temporal's SDK metrics include the activity type, workflow type, namespace,
and task queue. This counter adds two bounded labels to help operators
distinguish device connectivity problems from defects in activity code.

``dependency``
    What the activity talks to, declared next to its definition with
    :func:`activity_dependency`.
``error_class``
    Why an attempt failed, derived from the exception chain by
    :func:`classify_error`. Raw exception names never become label values.

:mod:`nv_config_manager_workflows.workflow_outcomes` reuses both to label each
closed workflow run with the activity that failed it.
"""

from __future__ import annotations

import asyncio
import builtins
import errno
import re
import socket
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final, NamedTuple, TypeVar

from nv_config_manager_dcim.errors import (
    DCIMAuthenticationError,
    DCIMAuthorizationError,
    DCIMConnectivityError,
    DCIMError,
    DCIMProviderError,
    DCIMReadCancelledError,
)
from pydantic import ValidationError
from temporalio import activity
from temporalio.common import MetricCounter, MetricMeter
from temporalio.exceptions import ApplicationError, CancelledError
from temporalio.worker import (
    ActivityInboundInterceptor,
    ExecuteActivityInput,
)
from temporalio.worker import Interceptor as WorkerInterceptor

from nv_config_manager_workflows.clients.device.exceptions import DeviceAuthenticationException

__all__ = [
    "ACTIVITY_OUTCOME_METRIC",
    "UNCLASSIFIED_DEPENDENCY",
    "ActivityDependency",
    "ActivityOutcome",
    "ActivityOutcomeInterceptor",
    "ErrorClass",
    "activity_dependency",
    "classify_error",
    "declared_dependency",
    "exception_chain",
]

ACTIVITY_OUTCOME_METRIC: Final = "nv_config_manager_activity_outcomes_total"
# Label value for an activity that declares nothing, such as one shipped in a
# third-party workflow package. Built-in activities must always declare one.
UNCLASSIFIED_DEPENDENCY: Final = "unclassified"

_DEPENDENCY_ATTRIBUTE: Final = "__nvcm_activity_dependency__"
_MAX_CHAIN_DEPTH: Final = 12

_ActivityT = TypeVar("_ActivityT", bound=Callable[..., Any])


class ActivityDependency(StrEnum):
    """What an activity needs to reach in order to succeed.

    An activity that touches more than one of these declares the one least
    under this service's control, in the order the members are listed: a
    device, then an external system, the DCIM, and finally the platform's own
    services. A device is hardware the platform manages, reached directly: a
    network device or a server's BMC.
    """

    DEVICE = "device"
    EXTERNAL = "external"
    DCIM = "dcim"
    INTERNAL = "internal"
    NONE = "none"


class ActivityOutcome(StrEnum):
    """How one activity attempt ended."""

    SUCCESS = "success"
    FAILURE = "failure"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


class ErrorClass(StrEnum):
    """Why an activity attempt did not succeed."""

    NONE = "none"
    TIMEOUT = "timeout"
    CONNECTION = "connection"
    DCIM_DATA = "dcim_data"
    VALIDATION = "validation"
    INTERNAL = "internal"


# Every (outcome, error_class) pair the interceptor can record. Each is
# exported at zero the first time an activity runs for a workflow type, so a
# later failure of a new kind is an increase from zero rather than a new
# series that rate() and increase() cannot see. A failure recorded before the
# zero has been scraped is still missed by those functions.
_RECORDED_COMBINATIONS: Final = (
    (ActivityOutcome.SUCCESS, ErrorClass.NONE),
    (ActivityOutcome.CANCELLED, ErrorClass.NONE),
    (ActivityOutcome.TIMEOUT, ErrorClass.TIMEOUT),
    (ActivityOutcome.FAILURE, ErrorClass.TIMEOUT),
    (ActivityOutcome.FAILURE, ErrorClass.CONNECTION),
    (ActivityOutcome.FAILURE, ErrorClass.DCIM_DATA),
    (ActivityOutcome.FAILURE, ErrorClass.VALIDATION),
    (ActivityOutcome.FAILURE, ErrorClass.INTERNAL),
)

# Client libraries are matched by class name so that classifying an error never
# imports a transport the deployment does not use.
_TIMEOUT_NAME_PARTS: Final = ("Timeout", "TimedOut")
_CONNECTION_NAME_PARTS: Final = (
    "ConnectionError",
    "ConnectError",
    "ConnectorError",
    "DisconnectedError",
    "SSHException",
    "SSHError",
    "AuthenticationException",
    "CredentialsRejectedError",
    "NoValidConnectionsError",
    "NoServersError",
    "TransportError",
    # requests raises these as ConnectionError subclasses, which a workflow
    # cannot see: it receives the name of the class alone.
    "SSLError",
    "SSLCertVerificationError",
    "ProxyError",
)
_MISCONFIGURATION_NAME_PARTS: Final = ("NotConfiguredError", "RuntimeConfigurationError")
# HTTP statuses a device, BMC or service answers with when it refuses credentials.
_REFUSED_CREDENTIALS_STATUSES: Final = frozenset({401, 403})
# Base class name that requests and httpx give an error raised for a response status.
_HTTP_ERROR_NAME: Final = "HTTPError"
# The names those errors reach a workflow under, and how each library words the
# status at the start of the message, which is all a workflow receives of it.
_HTTP_ERROR_NAME_PARTS: Final = (_HTTP_ERROR_NAME, "HTTPStatusError")
_STATUS_IN_MESSAGE: Final = re.compile(
    r"(?:(\d{3}) (?:Client|Server) Error: |(?:Client|Server) error '(\d{3}) )"
)
# Exceptions the interpreter raises for a defect in code, not for bad input.
_DEFECT_TYPES: Final = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    ImportError,
    LookupError,
    NameError,
    NotImplementedError,
    RecursionError,
    TypeError,
)
# A refused or unroutable socket surfaces as a bare OSError, not a ConnectionError.
_CONNECTION_ERRNOS: Final = frozenset(
    {
        errno.ECONNABORTED,
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.EHOSTDOWN,
        errno.EHOSTUNREACH,
        errno.ENETDOWN,
        errno.ENETUNREACH,
        errno.EPIPE,
    }
)

# Temporal hands a workflow every exception an activity raised as an
# ApplicationError whose ``type`` is the name of the original class. These are
# the classes that are always loaded; subclasses of the roots below, such as a
# DCIM provider's own errors or a plugin's own KeyError or TimeoutError, are
# found by name once their module is imported.
_BUILTIN_ERROR_TYPES: Final[dict[str, type[BaseException]]] = {
    **{
        name: kind
        for name, kind in vars(builtins).items()
        if isinstance(kind, type) and issubclass(kind, BaseException)
    },
    socket.gaierror.__name__: socket.gaierror,
    ValidationError.__name__: ValidationError,
}
# The classes that classification tests an exception against. OSError is the
# base of the timeout and connection errors and of every error with an errno.
_NAMED_ERROR_ROOTS: Final = (
    *_DEFECT_TYPES,
    OSError,
    ValidationError,
    DCIMError,
    ApplicationError,
)
# str(OSError(errno, message)) is all that is left of the errno in a failure.
_ERRNO_IN_MESSAGE: Final = re.compile(r"\[Errno (\d+)\]")
# What Temporal's failure converter puts in place of an empty message.
_EMPTY_FAILURE_MESSAGE: Final = "Application error"


def activity_dependency(dependency: ActivityDependency) -> Callable[[_ActivityT], _ActivityT]:
    """Declare what an activity depends on, next to its ``@activity.defn``."""
    resolved = ActivityDependency(dependency)

    def decorate(fn: _ActivityT) -> _ActivityT:
        setattr(fn, _DEPENDENCY_ATTRIBUTE, resolved)
        return fn

    return decorate


def declared_dependency(fn: Callable[..., Any]) -> ActivityDependency | None:
    """Return the dependency an activity callable declares, if it declares one."""
    seen = 0
    candidate: Any = fn
    while candidate is not None and seen < _MAX_CHAIN_DEPTH:
        declared = getattr(candidate, _DEPENDENCY_ATTRIBUTE, None)
        if isinstance(declared, ActivityDependency):
            return declared
        # functools.partial, functools.wraps and bound methods each keep the
        # callable they wrap under a different attribute.
        candidate = (
            getattr(candidate, "__wrapped__", None)
            or getattr(candidate, "func", None)
            or getattr(candidate, "__func__", None)
        )
        seen += 1
    return None


def _cause(error: BaseException) -> BaseException | None:
    """Return the exception that one was raised from, or while handling.

    An exception raised while another was being handled leads to that one as
    well, unless it was raised ``from None``: its author then said that the
    two are unrelated. Temporal delivers the same link to a workflow as the
    cause of the failure, and none for ``from None``.
    """
    if error.__cause__ is not None or error.__suppress_context__:
        return error.__cause__
    return error.__context__


def exception_chain(error: BaseException) -> Iterator[BaseException]:
    """Yield an exception and its causes, outermost first."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen and len(seen) < _MAX_CHAIN_DEPTH:
        seen.add(id(current))
        yield current
        current = _cause(current)


class _Origin(NamedTuple):
    """The class an exception was raised as, as far as this process can tell."""

    # None when only a name crossed Temporal and no loaded class has it.
    kind: type[BaseException] | None
    names: tuple[str, ...]
    errno: int | None
    # The status of the response an HTTP client raised the error for.
    status: int | None

    def is_a(self, *kinds: type[BaseException]) -> bool:
        return self.kind is not None and issubclass(self.kind, kinds)


def _class_names(kind: type[BaseException]) -> tuple[str, ...]:
    return tuple(cls.__name__ for cls in kind.__mro__)


def _has_name_part(names: tuple[str, ...], parts: tuple[str, ...]) -> bool:
    return any(part in name for name in names for part in parts)


def _response_status(error: BaseException, names: tuple[str, ...]) -> int | None:
    """Return the status of the response an HTTP client raised this error for.

    The HTTP error is matched by class name. Workflow modules load this module inside
    the workflow sandbox, which cannot import an HTTP client library.
    """
    if _HTTP_ERROR_NAME not in names:
        return None
    status = getattr(getattr(error, "response", None), "status_code", None)
    return status if isinstance(status, int) else None


def _delivered_status(failure_type: str, message: str) -> int | None:
    """Return the response status that a converted HTTP error's message starts with.

    Temporal delivers the message without the response. An HTTP error that was
    raised with a message of the caller's own has no status a workflow can read.
    """
    if not _has_name_part((failure_type,), _HTTP_ERROR_NAME_PARTS):
        return None
    found = _STATUS_IN_MESSAGE.match(message)
    return int(found.group(1) or found.group(2)) if found else None


def _error_type(name: str) -> type[BaseException] | None:
    """Find the loaded exception class that a Temporal failure type names."""
    known = _BUILTIN_ERROR_TYPES.get(name)
    if known is not None:
        return known
    pending: list[type[BaseException]] = list(_NAMED_ERROR_ROOTS)
    seen: set[type[BaseException]] = set()
    while pending:
        kind = pending.pop()
        if kind in seen:
            continue
        seen.add(kind)
        if kind.__name__ == name:
            return kind
        pending.extend(kind.__subclasses__())
    return None


def _origin(error: BaseException, converted: bool) -> _Origin:
    """Read an exception's class, or the class its Temporal failure names.

    A failure type is read as a class name only for a converted failure. Where
    the exception was raised, its own class is known, and a type set on an
    ``ApplicationError`` there is the author's label rather than a class.
    """
    if converted and type(error) is ApplicationError and error.type:
        kind = _error_type(error.type)
        status = _delivered_status(error.type, error.message)
        if kind is None:
            return _Origin(None, (error.type,), None, status)
        number = _ERRNO_IN_MESSAGE.match(error.message) if issubclass(kind, OSError) else None
        return _Origin(kind, _class_names(kind), int(number.group(1)) if number else None, status)
    names = _class_names(type(error))
    return _Origin(
        type(error),
        names,
        error.errno if isinstance(error, OSError) else None,
        _response_status(error, names),
    )


def _specific_class(origin: _Origin) -> ErrorClass | None:
    """Classify one exception, or return None when it says nothing specific."""
    if origin.is_a(DCIMError):
        if origin.is_a(DCIMProviderError):
            return ErrorClass.INTERNAL
        if origin.is_a(
            DCIMConnectivityError,
            DCIMReadCancelledError,
            DCIMAuthenticationError,
            DCIMAuthorizationError,
        ):
            return ErrorClass.CONNECTION
        return ErrorClass.DCIM_DATA
    # Checked before connection errors: a connect timeout in requests is both.
    if origin.is_a(TimeoutError) or _has_name_part(origin.names, _TIMEOUT_NAME_PARTS):
        return ErrorClass.TIMEOUT
    if (
        origin.is_a(ConnectionError, socket.gaierror, DeviceAuthenticationException)
        or origin.errno in _CONNECTION_ERRNOS
        or _has_name_part(origin.names, _CONNECTION_NAME_PARTS)
        or origin.status in _REFUSED_CREDENTIALS_STATUSES
    ):
        return ErrorClass.CONNECTION
    if _has_name_part(origin.names, _MISCONFIGURATION_NAME_PARTS):
        return ErrorClass.INTERNAL
    return None


def _ends_in_cause(message: str, cause: BaseException, converted: bool) -> bool:
    """Return whether a message ends in a colon, a space and its cause's text."""
    if not (converted and isinstance(cause, ApplicationError)):
        return message.endswith(f": {cause}")
    # A converted link prints its failure type before its message, so the
    # message alone is the text. Temporal replaces an empty one.
    texts = [cause.message]
    if cause.message == _EMPTY_FAILURE_MESSAGE:
        texts.append("")
    return any(message.endswith(f": {text}") for text in texts)


def _restated_error(error: BaseException, converted: bool) -> BaseException:
    """Return the error behind wrappers that only put a prefix on its message.

    ``except Exception as error: raise ApplicationError(f"Failed: {error}") from error``
    adds context to whatever went wrong, expected or not. Only that form
    counts, a message that ends in a colon, a space and the text of its
    cause, which may be empty. A handler written for one failure states it in
    its own words instead, such as a missing key reported as "No value
    configured for 'hostname'", and is left as it is even when it quotes the
    key.

    Every link of a converted failure is an ``ApplicationError``, so a wrapper
    there is a link that was raised as one.
    """
    current = error
    for _ in range(_MAX_CHAIN_DEPTH):
        cause = _cause(current)
        if not isinstance(current, ApplicationError) or cause is None:
            break
        if converted and not _origin(current, converted).is_a(ApplicationError):
            break
        if not _ends_in_cause(current.message, cause, converted):
            break
        current = cause
    return current


def classify_error(error: BaseException, *, converted: bool = False) -> ErrorClass:
    """Reduce an exception chain to one bounded reason.

    The outermost exception that names a specific cause wins, so a DCIM error
    re-raised as a plain ``ApplicationError`` is still a DCIM error. Without
    one, an error the activity raised on purpose is a validation failure and
    anything else is an internal error. A defect in code stays internal when
    a blanket handler re-raises it as ``"<context>: <error>"``. Any other
    exception re-raised that way, such as a ``ValueError``, is read as raised
    on purpose, because the two cannot be told apart.

    Pass ``converted=True`` for the failure a workflow receives. Temporal keeps
    the class name of each exception there, not the class, so every link is an
    ``ApplicationError``. A name that belongs to a loaded class is classified
    as that class. A name that does not is an exception this process cannot
    identify, which counts as internal rather than as raised on purpose.
    The defect rule holds there too: the wrapper keeps its message and the
    defect keeps its class name.
    """
    deliberate = False
    for link in exception_chain(error):
        origin = _origin(link, converted)
        specific = _specific_class(origin)
        if specific is not None:
            return specific
        if origin.is_a(ApplicationError, ValidationError):
            deliberate = True
    if _origin(_restated_error(error, converted), converted).is_a(*_DEFECT_TYPES):
        return ErrorClass.INTERNAL
    return ErrorClass.VALIDATION if deliberate else ErrorClass.INTERNAL


def _elapsed(since: datetime) -> timedelta:
    if since.tzinfo is None:
        since = since.replace(tzinfo=UTC)
    return datetime.now(UTC) - since


def _deadline_passed(info: activity.Info) -> bool:
    """Return whether the server has already timed this attempt out.

    The worker is not told about a timeout straight away: the SDK cancels the
    attempt a few seconds after the deadline, and code blocked in a client
    library only notices once that call returns. Whatever the attempt reports
    after its deadline is discarded by the server, so the deadline decides.
    """
    start_to_close = info.start_to_close_timeout
    if start_to_close is not None and _elapsed(info.started_time) > start_to_close:
        return True
    schedule_to_close = info.schedule_to_close_timeout
    return schedule_to_close is not None and _elapsed(info.scheduled_time) > schedule_to_close


def _timeout_reported() -> bool:
    """Return whether the SDK cancelled this attempt because it timed out.

    This is the only sign of a heartbeat timeout, which can fall well before
    the start-to-close deadline. The details stay set once the SDK has
    delivered them, so they also cover an activity that catches the
    cancellation and then returns or raises something else.
    """
    details = activity.cancellation_details()
    return details is not None and details.timed_out


class ActivityOutcomeInterceptor(WorkerInterceptor):
    """Count the activity outcomes this worker observes during execution."""

    def __init__(self, metric_meter: MetricMeter) -> None:
        """Create the counter once, on the meter of the worker's runtime."""
        self._counter: MetricCounter = metric_meter.create_counter(
            ACTIVITY_OUTCOME_METRIC,
            "Activity attempts by outcome, declared dependency and error class",
        )
        self._initialised: set[tuple[str, str, str]] = set()

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        """Wrap activity execution with outcome recording."""
        return _ActivityOutcomeInbound(next, self)

    def record(
        self,
        fn: Callable[..., Any],
        outcome: ActivityOutcome,
        error_class: ErrorClass,
    ) -> None:
        """Add one attempt of the current activity to the counter."""
        info = activity.info()
        declared = declared_dependency(fn)
        base = {
            "activity_type": info.activity_type,
            # Standalone activities have no workflow.
            "workflow_type": info.workflow_type or "none",
            "dependency": declared.value if declared else UNCLASSIFIED_DEPENDENCY,
        }
        key = (base["activity_type"], base["workflow_type"], base["dependency"])
        if key not in self._initialised:
            # Not locked: two threads racing here both add zero.
            self._initialised.add(key)
            for known_outcome, known_class in _RECORDED_COMBINATIONS:
                self._counter.add(
                    0, {**base, "outcome": known_outcome.value, "error_class": known_class.value}
                )
        self._counter.add(1, {**base, "outcome": outcome.value, "error_class": error_class.value})


class _ActivityOutcomeInbound(ActivityInboundInterceptor):
    def __init__(self, next: ActivityInboundInterceptor, root: ActivityOutcomeInterceptor) -> None:
        super().__init__(next)
        self._root = root

    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        try:
            result = await super().execute_activity(input)
        except (asyncio.CancelledError, CancelledError):
            self._record(input, ActivityOutcome.CANCELLED)
            raise
        except Exception as error:
            self._record(input, ActivityOutcome.FAILURE, error)
            raise
        self._record(input, ActivityOutcome.SUCCESS)
        return result

    def _record(
        self,
        input: ExecuteActivityInput,
        outcome: ActivityOutcome,
        error: BaseException | None = None,
    ) -> None:
        # Everything that can raise stays inside the guard, classification
        # included: it reads exception messages, which are arbitrary code.
        try:
            error_class = ErrorClass.NONE
            if _timeout_reported() or _deadline_passed(activity.info()):
                outcome, error_class = ActivityOutcome.TIMEOUT, ErrorClass.TIMEOUT
            elif error is not None:
                error_class = classify_error(error)
            self._root.record(input.fn, outcome, error_class)
        except Exception:  # pylint: disable=broad-exception-caught
            # Losing a sample must never change what the activity returns or raises.
            activity.logger.warning("Could not record the activity outcome", exc_info=True)
