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
"""Render Service Exceptions."""

import ssl
from collections.abc import Iterator

import aiohttp
import nats.errors
from nv_config_manager_dcim import (
    DCIMAuthenticationError,
    DCIMAuthorizationError,
    DCIMConflictError,
    DCIMConnectivityError,
    DCIMInvalidDataError,
    DCIMNotFoundError,
    DCIMOperationNotSupportedError,
    DCIMReadCancelledError,
)
from redis.exceptions import RedisError

# Client-error statuses that report a timeout or throttling, not a rejected request.
RETRYABLE_CLIENT_STATUSES = frozenset({408, 429})


class RenderEnqueueError(Exception):
    """One or more render requests could not be published and need retrying."""


class RenderException(Exception):
    """Failure to render device configuration."""


class RenderScopeMismatch(RenderException):
    """The device is outside this deployment's aggregate-management scope."""


class RenderNotEnabled(RenderException):
    """A queued device is no longer enabled for rendering."""


def _error_chain(error: BaseException) -> Iterator[BaseException]:
    """Follow explicit dependency wrappers without looping over cyclic causes."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__


def _is_certificate_alert(error: BaseException) -> bool:
    """Peer rejection of an mTLS certificate uses a plain SSLError."""
    return isinstance(error, ssl.SSLError) and getattr(error, "reason", None) in {
        "SSLV3_ALERT_BAD_CERTIFICATE",
        "SSLV3_ALERT_UNSUPPORTED_CERTIFICATE",
        "SSLV3_ALERT_CERTIFICATE_REVOKED",
        "SSLV3_ALERT_CERTIFICATE_EXPIRED",
        "SSLV3_ALERT_CERTIFICATE_UNKNOWN",
        "TLSV1_ALERT_UNKNOWN_CA",
        "TLSV13_ALERT_CERTIFICATE_REQUIRED",
    }


def _transient_cause(error: BaseException) -> BaseException | None:
    chain = tuple(_error_chain(error))
    if any(
        isinstance(
            cause,
            (
                DCIMAuthenticationError,
                DCIMAuthorizationError,
                DCIMConflictError,
                DCIMInvalidDataError,
                DCIMNotFoundError,
                DCIMOperationNotSupportedError,
                ssl.SSLCertVerificationError,
                aiohttp.ClientConnectorCertificateError,
                aiohttp.ServerFingerprintMismatch,
            ),
        )
        or _is_certificate_alert(cause)
        for cause in chain
    ):
        return None
    for cause in chain:
        if isinstance(
            cause,
            (
                DCIMConnectivityError,
                DCIMReadCancelledError,
                aiohttp.ClientConnectionError,
                aiohttp.ClientPayloadError,
                ConnectionError,
                TimeoutError,
                ssl.SSLError,
            ),
        ):
            return cause
        # Existing provider and generated client exceptions expose either field.
        # No provider-specific imports or new client exception contracts are needed.
        status = getattr(cause, "status_code", None)
        if not isinstance(status, int):
            status = getattr(cause, "status", None)
        if isinstance(status, int) and status > 0:
            return cause if status in RETRYABLE_CLIENT_STATUSES or 500 <= status < 600 else None
    return None


def is_transient_dependency_error(error: BaseException) -> bool:
    """Recognize retryable transport, HTTP, and SDK errors through explicit causes."""
    return _transient_cause(error) is not None


def is_permanent_dependency_error(error: BaseException) -> bool:
    """Recognize known dependency errors a repeat delivery cannot fix."""
    if is_transient_dependency_error(error):
        return False
    for cause in _error_chain(error):
        if isinstance(
            cause,
            (
                DCIMAuthenticationError,
                DCIMAuthorizationError,
                DCIMConflictError,
                DCIMInvalidDataError,
                DCIMNotFoundError,
                DCIMOperationNotSupportedError,
                ssl.SSLCertVerificationError,
                aiohttp.ClientConnectorCertificateError,
                aiohttp.ServerFingerprintMismatch,
            ),
        ):
            return True
        if _is_certificate_alert(cause):
            return True
        status = getattr(cause, "status_code", None)
        if not isinstance(status, int):
            status = getattr(cause, "status", None)
        if (
            isinstance(status, int)
            and 400 <= status < 500
            and status not in RETRYABLE_CLIENT_STATUSES
        ):
            return True
    return False


def render_failure_class(error: BaseException) -> str:
    """Label failed attempts by their concrete transient cause where available."""
    cause = _transient_cause(error)
    return (cause if cause is not None else error).__class__.__name__


GIVE_UP_HTTP_STATUS = "HTTPStatusError"
GIVE_UP_UNKNOWN = "unknown"
_GIVE_UP_CLASSES: tuple[tuple[type[BaseException], str], ...] = (
    (RenderEnqueueError, "RenderEnqueueError"),
    (DCIMConnectivityError, "DCIMConnectivityError"),
    (DCIMReadCancelledError, "DCIMReadCancelledError"),
    (TimeoutError, "TimeoutError"),
    (aiohttp.ClientPayloadError, "ClientPayloadError"),
    (aiohttp.ClientConnectionError, "ConnectionError"),
    (ConnectionError, "ConnectionError"),
    (ssl.SSLError, "SSLError"),
    (RedisError, "RedisError"),
    (nats.errors.Error, "NATSError"),
)
# Every value give_up_failure_class can return. The set is fixed so a consumer
# can export each give-up series at 0 from startup; a series that first appears
# at 1 is an increase a rate() cannot see.
GIVE_UP_FAILURE_CLASSES: tuple[str, ...] = (
    *dict.fromkeys(name for _, name in _GIVE_UP_CLASSES),
    GIVE_UP_HTTP_STATUS,
    GIVE_UP_UNKNOWN,
)


def give_up_failure_class(error: BaseException | None) -> str:
    """Label a give-up with one of a fixed set of causes."""
    if error is None:
        return GIVE_UP_UNKNOWN
    transient = _transient_cause(error)
    for cause in (transient,) if transient is not None else _error_chain(error):
        for failure_type, name in _GIVE_UP_CLASSES:
            if isinstance(cause, failure_type):
                return name
    # A transient cause matched by no type was recognised by its HTTP status.
    return GIVE_UP_HTTP_STATUS if transient is not None else GIVE_UP_UNKNOWN
