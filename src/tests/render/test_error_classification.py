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
"""Dependency classification and terminal accounting for the external render SLO."""

import json
import ssl
from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import nats.errors
import pytest
from nats.aio.msg import Msg
from nv_config_manager_clients.config_store import ConfigStoreException
from nv_config_manager_dcim import (
    DCIMAuthenticationError,
    DCIMAuthorizationError,
    DCIMConnectivityError,
    DCIMInvalidDataError,
    DCIMNotFoundError,
    DCIMOperationNotSupportedError,
    DCIMReadCancelledError,
    DCIMRenderEventProvider,
)
from nv_config_manager_templates.filters import FilterException
from redis.exceptions import ConnectionError as RedisConnectionError

from nv_config_manager.render.dispatch import (
    NAUTOBOT_CHANGE_FAILED_COUNTER,
    NAUTOBOT_CHANGE_PROCESSED_COUNTER,
    EventDispatcher,
)
from nv_config_manager.render.exceptions import (
    GIVE_UP_FAILURE_CLASSES,
    RenderEnqueueError,
    RenderNotEnabled,
    RenderScopeMismatch,
    give_up_failure_class,
    is_permanent_dependency_error,
    is_transient_dependency_error,
    render_failure_class,
)
from nv_config_manager.render.pull_consumer import CONSUMER_GIVEN_UP, PullDeviceChangeConsumer


def _http_error(status):
    return aiohttp.ClientResponseError(MagicMock(), (), status=status)


@pytest.mark.parametrize(
    "error",
    [
        DCIMConnectivityError("down"),
        DCIMReadCancelledError("cancelled"),
        TimeoutError("slow"),
        ConnectionError("reset"),
        aiohttp.ClientConnectionError("down"),
        aiohttp.ClientPayloadError("truncated"),
        ssl.SSLEOFError("handshake interrupted"),
        ssl.SSLError("handshake reset"),
        aiohttp.ClientConnectorSSLError(MagicMock(), ssl.SSLEOFError("reset")),
        _http_error(408),
        _http_error(429),
        _http_error(500),
        _http_error(503),
    ],
)
def test_transient_errors_survive_client_wrapping(error):
    """Existing Config Store wrappers preserve enough cause information to retry."""
    wrapped = ConfigStoreException("request failed")
    wrapped.__cause__ = error

    assert is_transient_dependency_error(wrapped)
    assert not is_permanent_dependency_error(wrapped)
    assert render_failure_class(wrapped) == type(error).__name__


@pytest.mark.parametrize(
    "error",
    [
        DCIMInvalidDataError("invalid"),
        DCIMNotFoundError("deleted"),
        DCIMAuthenticationError("unauthenticated"),
        DCIMAuthorizationError("forbidden"),
        DCIMOperationNotSupportedError("unsupported"),
        ssl.SSLCertVerificationError("certificate invalid"),
        aiohttp.ClientConnectorCertificateError(
            MagicMock(), ssl.SSLCertVerificationError("invalid")
        ),
        aiohttp.ServerFingerprintMismatch(b"expected", b"received", "host", 443),
        _http_error(400),
        _http_error(401),
        _http_error(403),
        _http_error(404),
        _http_error(422),
    ],
)
def test_permanent_errors_are_not_retried(error):
    wrapped = ConfigStoreException("request failed")
    wrapped.__cause__ = error

    assert not is_transient_dependency_error(wrapped)
    assert is_permanent_dependency_error(wrapped)


def test_cyclic_causes_do_not_loop():
    error = ConfigStoreException("failed")
    error.__cause__ = error

    assert not is_transient_dependency_error(error)
    assert not is_permanent_dependency_error(error)


def test_certificate_error_stays_permanent_inside_connectivity_wrapper():
    error = DCIMConnectivityError("failed")
    error.__cause__ = ssl.SSLCertVerificationError("bad certificate")

    assert not is_transient_dependency_error(error)


def _caused_by(cause: BaseException) -> ConfigStoreException:
    wrapped = ConfigStoreException("request failed")
    wrapped.__cause__ = cause
    return wrapped


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RenderEnqueueError("1 device not queued"), "RenderEnqueueError"),
        (DCIMConnectivityError("down"), "DCIMConnectivityError"),
        (DCIMReadCancelledError("cancelled"), "DCIMReadCancelledError"),
        (_caused_by(TimeoutError("slow")), "TimeoutError"),
        (nats.errors.TimeoutError(), "TimeoutError"),
        (aiohttp.ClientPayloadError("truncated"), "ClientPayloadError"),
        (aiohttp.ClientConnectionError("down"), "ConnectionError"),
        (ConnectionResetError("reset"), "ConnectionError"),
        (ssl.SSLEOFError("handshake interrupted"), "SSLError"),
        (_caused_by(RedisConnectionError("down")), "RedisError"),
        (nats.errors.NoServersError(), "NATSError"),
        (_caused_by(_http_error(503)), "HTTPStatusError"),
        (_http_error(408), "HTTPStatusError"),
        (ValueError("unexpected"), "unknown"),
        (None, "unknown"),
    ],
)
def test_give_up_class_is_one_of_a_fixed_set(error: BaseException | None, expected: str) -> None:
    """Subclasses and wrappers collapse onto classes a consumer can export in advance."""
    assert give_up_failure_class(error) == expected
    assert expected in GIVE_UP_FAILURE_CLASSES


@pytest.fixture
def worker():
    """Use the actual dispatcher and consumer with only execution and locking mocked."""
    dispatcher = EventDispatcher(MagicMock(spec=DCIMRenderEventProvider))
    lock = AsyncMock()
    lock.acquire.return_value = True
    with (
        patch("nv_config_manager.render.pull_consumer.EventDispatcher", return_value=dispatcher),
        patch("nv_config_manager.render.pull_consumer.create_lock", AsyncMock(return_value=lock)),
        patch("nv_config_manager.render.pull_consumer.clear_queued", AsyncMock()),
        patch("nv_config_manager.render.dispatch.execute_render", AsyncMock()) as execute,
    ):
        consumer = PullDeviceChangeConsumer()
        consumer.max_deliver = 3
        yield consumer, dispatcher, execute


def _message(delivery):
    msg = AsyncMock(spec=Msg)
    msg.data = json.dumps(
        {
            "device_id": "device",
            "commit_message": "test",
            "user": "user",
            "@timestamp": "2026-12-03T12:00:00Z",
        }
    ).encode()
    msg.metadata = MagicMock(num_delivered=delivery)
    return msg


def _counters(consumer, dispatcher):
    completed = NAUTOBOT_CHANGE_PROCESSED_COUNTER.labels(dispatcher.instance, dispatcher.namespace)
    return completed, partial(_failed_give_ups, consumer)


def _failed_give_ups(consumer):
    return sum(
        CONSUMER_GIVEN_UP.labels(
            consumer.queue, consumer.stream, consumer.namespace, "failed", exception_class
        )._value.get()
        for exception_class in GIVE_UP_FAILURE_CLASSES
    )


@pytest.mark.asyncio
async def test_recovered_render_counts_one_success_and_no_giveup(worker):
    consumer, dispatcher, execute = worker
    completed, exhausted = _counters(consumer, dispatcher)
    good_before, bad_before = completed._value.get(), exhausted()
    execute.side_effect = [DCIMConnectivityError("down"), None]
    first, second = _message(1), _message(2)

    await consumer.message_handler(first)
    await consumer.message_handler(second)

    first.nak.assert_awaited_once_with(delay=1)
    first.ack.assert_not_awaited()
    second.ack.assert_awaited_once()
    assert completed._value.get() == good_before + 1
    assert exhausted() == bad_before


@pytest.mark.asyncio
async def test_http_request_timeout_is_retried_until_the_render_recovers(
    worker: tuple[PullDeviceChangeConsumer, EventDispatcher, AsyncMock],
) -> None:
    """A 408 from a dependency is a timeout, not a rejected request."""
    consumer, _, execute = worker
    execute.side_effect = [_http_error(408), None]
    first, second = _message(1), _message(2)

    await consumer.message_handler(first)
    await consumer.message_handler(second)

    first.nak.assert_awaited_once_with(delay=1)
    first.ack.assert_not_awaited()
    second.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_retry_attempts_count_one_terminal_service_failure(worker):
    consumer, dispatcher, execute = worker
    completed, exhausted = _counters(consumer, dispatcher)
    attempts = NAUTOBOT_CHANGE_FAILED_COUNTER.labels(
        dispatcher.instance, "DCIMConnectivityError", dispatcher.namespace
    )
    good_before, bad_before, attempts_before = (
        completed._value.get(),
        exhausted(),
        attempts._value.get(),
    )
    execute.side_effect = DCIMConnectivityError("down")
    messages = [_message(delivery) for delivery in (1, 2, 3)]

    for msg in messages:
        await consumer.message_handler(msg)

    assert completed._value.get() == good_before
    assert attempts._value.get() == attempts_before + 3
    assert exhausted() == bad_before + 1
    messages[-1].term.assert_awaited_once()
    messages[-1].nak.assert_not_awaited()
    for msg in messages:
        msg.ack.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        DCIMInvalidDataError("invalid"),
        FilterException("invalid template"),
        RenderNotEnabled("disabled"),
        RenderScopeMismatch("outside scope"),
    ],
)
async def test_data_errors_and_intentional_skips_do_not_count_as_service_failures(worker, error):
    consumer, dispatcher, execute = worker
    completed, exhausted = _counters(consumer, dispatcher)
    good_before, bad_before = completed._value.get(), exhausted()
    execute.side_effect = error
    msg = _message(3)

    await consumer.message_handler(msg)

    msg.ack.assert_awaited_once()
    msg.nak.assert_not_awaited()
    msg.term.assert_not_awaited()
    assert completed._value.get() == good_before
    assert exhausted() == bad_before


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [ConfigStoreException("unknown"), RuntimeError("unknown")])
async def test_unknown_wrapped_errors_retry(worker, error):
    consumer, _, execute = worker
    execute.side_effect = error
    msg = _message(1)

    await consumer.message_handler(msg)

    msg.nak.assert_awaited_once_with(delay=1)
    msg.ack.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", ["bad timestamp", "2026-12-03T12:00:00", None])
async def test_invalid_timestamp_does_not_retry_successful_render(worker, timestamp):
    consumer, dispatcher, execute = worker
    completed, exhausted = _counters(consumer, dispatcher)
    good_before, bad_before = completed._value.get(), exhausted()
    msg = _message(1)
    data = json.loads(msg.data)
    data["@timestamp"] = timestamp
    msg.data = json.dumps(data).encode()

    await consumer.message_handler(msg)

    execute.assert_awaited_once()
    msg.ack.assert_awaited_once()
    msg.nak.assert_not_awaited()
    assert completed._value.get() == good_before + 1
    assert exhausted() == bad_before


@pytest.mark.parametrize(
    "reason",
    [
        "SSLV3_ALERT_CERTIFICATE_EXPIRED",
        "TLSV1_ALERT_UNKNOWN_CA",
        "TLSV13_ALERT_CERTIFICATE_REQUIRED",
    ],
)
def test_peer_certificate_rejections_are_permanent(reason):
    error = ssl.SSLError("peer rejected certificate")
    error.reason = reason
    wrapped = ConfigStoreException("failed")
    wrapped.__cause__ = error

    assert not is_transient_dependency_error(wrapped)
    assert is_permanent_dependency_error(wrapped)
