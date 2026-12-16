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
"""Tests for the NATS pull consumer module."""

import asyncio
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import nats.errors
import pytest
from nats.aio.msg import Msg
from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy
from nats.js.errors import FetchTimeoutError, NotFoundError
from nv_config_manager_templates.filters import FilterException
from redis.asyncio.lock import Lock as AsyncRedisLock

from nv_config_manager.common.lock import LOCK_TIMEOUT_SECONDS
from nv_config_manager.common.nats_admin import CONSUMER_MAX_DELIVER
from nv_config_manager.render import pull_consumer
from nv_config_manager.render.events.util import DeviceNotEnabledError
from nv_config_manager.render.exceptions import RenderEnqueueError, RenderException
from nv_config_manager.render.pull_consumer import (
    CONSUMER_ACK_PENDING,
    CONSUMER_ACK_WAIT_SECONDS,
    CONSUMER_GIVEN_UP,
    CONSUMER_GIVEN_UP_BY_CAUSE,
    CONSUMER_LAST_NATS_SUCCESS,
    CONSUMER_LAST_PROGRESS,
    CONSUMER_NATS_FAILURES,
    CONSUMER_NATS_RECONNECTS,
    CONSUMER_PENDING,
    CONSUMER_PROCESSING_DURATION,
    CONSUMER_PROCESSING_STARTED,
    CONSUMER_REDELIVERED,
    CONSUMER_WAITING,
    PullConsumer,
    PullDCIMConsumer,
    PullDeviceChangeConsumer,
    PullNautobotConsumer,
    _event_key,
    _lock_retry_delay,
)

# Test NATS configuration - mock credentials for testing only
TEST_NATS_CONFIG = """
[nats]
server=nats://ruser:T0pS3cr3t@nats.nv-config-manager-render-service.svc.cluster.local:4222
queue=nv-config-manager-render-service-local
password=T0pS3cr3t  # NOSONAR - mock password for testing
auth_method=password
local=false
config_manager_stream=nv-config-manager
config_manager_api_prefix=$JS.API
config_manager_consumer_name=nv-config-manager-device
config_manager_subjects=nv-config-manager.nautobotchange,nv-config-manager.devicechange,nv-config-manager.workflow.result
render_change_stream=nv-config-manager
render_change_subject=nv-config-manager.nautobotchange
device_change_stream=nv-config-manager
device_change_subject=nv-config-manager.devicechange
nautobot_stream=nautobot
nautobot_api_prefix=$JS.CUSTOM.API
nautobot_consumer_name=nv-config-manager-nautobot
nautobot_subjects=nautobot
nautobot_subject=nautobot
"""


@pytest.fixture
def mock_dispatcher():
    """Mock event dispatcher."""
    with patch("nv_config_manager.render.pull_consumer.EventDispatcher") as mock:
        mock_instance = MagicMock()
        mock_instance.dcim_event_dispatch = AsyncMock()
        mock_instance.nautobot_event_dispatch = AsyncMock()
        mock_instance.nautobot_change_dispatch = MagicMock()
        mock.return_value = mock_instance
        yield mock_instance


@pytest.fixture
def mock_lock():
    """Mock async lock."""
    with patch("nv_config_manager.render.pull_consumer.create_lock") as mock:
        mock_lock_instance = MagicMock(spec=AsyncRedisLock)
        mock_lock_instance.acquire = AsyncMock(return_value=True)
        mock_lock_instance.release = AsyncMock(return_value=True)
        # create_lock is now async, so we need an AsyncMock
        mock.return_value = mock_lock_instance
        yield mock_lock_instance


@pytest.fixture
def mock_jetstream():
    """Mock JetStream context."""
    mock_js = MagicMock()
    mock_js.pull_subscribe = AsyncMock()
    mock_js.pull_subscribe_bind = AsyncMock()
    mock_js.consumer_info = AsyncMock()
    mock_js.add_consumer = AsyncMock()
    mock_js.delete_consumer = AsyncMock()
    return mock_js


@pytest.fixture
def mock_pull_subscription():
    """Mock pull subscription."""
    mock_sub = MagicMock()
    mock_sub.fetch = AsyncMock()
    mock_sub.unsubscribe = AsyncMock()
    return mock_sub


@pytest.mark.asyncio
async def test_pull_consumer_initialization(custom_ini):
    """Test pull consumer initialization."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    assert consumer.stream == "test_stream"
    assert consumer.subject == "test_subject"
    assert "test_queue" in consumer.queue
    assert consumer.running is False
    assert consumer.heartbeat_interval == 1.0
    assert consumer.idle_wait == 1.0
    assert consumer.error_backoff == 2.0


@pytest.mark.asyncio
async def test_pull_consumer_can_process_message(custom_ini):
    """Test default can_process_message behavior."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    # Default implementation should always return True
    assert await consumer.can_process_message() is True


def test_liveness_fails_once_fetches_stop_completing(custom_ini: Callable[[str], None]) -> None:
    """A consumer that cannot complete a fetch must report itself unhealthy."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    live, _ = consumer.liveness()
    assert live is True

    # A wedged connection leaves the retry loop running but never completes a
    # fetch, which is the only state that distinguishes it from an idle queue.
    consumer._last_round_trip -= consumer.liveness_timeout + 1
    live, detail = consumer.liveness()
    assert live is False
    assert "no successful fetch" in detail

    # A fetch that returns no messages still proves the connection works
    consumer._record_round_trip()
    live, _ = consumer.liveness()
    assert live is True


def test_liveness_budget_outlasts_one_slow_message(custom_ini: Callable[[str], None]) -> None:
    """A render that is slow but working must not be mistaken for a wedged loop."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    # Synchronous render work blocks the event loop and with it the consumer
    # info lookups. A budget below the ack wait would restart the pod mid-render, and
    # the redelivery would be just as slow.
    assert consumer.liveness_timeout > CONSUMER_ACK_WAIT_SECONDS


@pytest.mark.parametrize("timeout", ["0", "-5", str(CONSUMER_ACK_WAIT_SECONDS)])
def test_liveness_timeout_at_or_below_ack_wait_is_rejected(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch, timeout: str
) -> None:
    """An override that would restart the pod mid-render fails at startup instead."""
    custom_ini(TEST_NATS_CONFIG)
    monkeypatch.setenv("CONSUMER_LIVENESS_TIMEOUT_SECONDS", timeout)

    with pytest.raises(ValueError, match="must exceed the consumer ack wait"):
        PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")


@pytest.mark.parametrize("timeout", ["nan", "inf", "-inf"])
def test_non_finite_liveness_timeout_is_rejected(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch, timeout: str
) -> None:
    """A budget that never expires would leave a stalled consumer running forever."""
    custom_ini(TEST_NATS_CONFIG)
    monkeypatch.setenv("CONSUMER_LIVENESS_TIMEOUT_SECONDS", timeout)

    with pytest.raises(ValueError, match="must be a finite number of seconds"):
        PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")


def test_liveness_timeout_above_ack_wait_is_accepted(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Operators can still lengthen or shorten the budget within the safe range."""
    custom_ini(TEST_NATS_CONFIG)
    monkeypatch.setenv("CONSUMER_LIVENESS_TIMEOUT_SECONDS", str(CONSUMER_ACK_WAIT_SECONDS + 1))

    consumer = PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")

    assert consumer.liveness_timeout == CONSUMER_ACK_WAIT_SECONDS + 1


def _metrics_loop_consumer(mock_jetstream: MagicMock, *, handling: bool) -> PullConsumer:
    """Return a consumer past its liveness budget whose metrics loop runs one lookup."""
    consumer = PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")
    consumer.jetstream = mock_jetstream
    consumer.nats_conn = MagicMock()
    consumer.nats_conn.is_closed = False
    consumer.running = True
    consumer.metrics_refresh_interval = 0
    consumer._handler_started = time.monotonic() if handling else None
    consumer._last_round_trip -= consumer.liveness_timeout + 1
    return consumer


def _info_once(consumer: PullConsumer, error: Exception | None = None) -> AsyncMock:
    """Return a consumer_info mock that answers once, then stops the metrics loop."""

    async def consumer_info(*_args: object, **_kwargs: object) -> MagicMock:
        consumer.running = False
        if error is not None:
            raise error
        return MagicMock(num_pending=0, num_ack_pending=1, num_redelivered=0, num_waiting=0)

    return AsyncMock(side_effect=consumer_info)


@pytest.mark.asyncio
async def test_consumer_info_keeps_a_long_handler_live(
    custom_ini: Callable[[str], None], mock_jetstream: MagicMock
) -> None:
    """A config context batch that runs past the budget is not mistaken for a wedged loop."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _metrics_loop_consumer(mock_jetstream, handling=True)
    mock_jetstream.consumer_info = _info_once(consumer)

    await consumer._record_consumer_metrics_loop()

    live, _ = consumer.liveness()
    assert live is True


@pytest.mark.asyncio
async def test_consumer_info_does_not_stand_in_for_fetches_while_idle(
    custom_ini: Callable[[str], None], mock_jetstream: MagicMock
) -> None:
    """An idle loop has to prove itself by fetching, so a stuck fetch loop is still restarted."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _metrics_loop_consumer(mock_jetstream, handling=False)
    mock_jetstream.consumer_info = _info_once(consumer)

    await consumer._record_consumer_metrics_loop()

    live, _ = consumer.liveness()
    assert live is False


@pytest.mark.asyncio
async def test_failed_consumer_info_does_not_keep_a_handler_live(
    custom_ini: Callable[[str], None], mock_jetstream: MagicMock
) -> None:
    """A wedged connection fails the lookup too, so the pod is restarted mid-handler."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _metrics_loop_consumer(mock_jetstream, handling=True)
    mock_jetstream.consumer_info = _info_once(consumer, nats.errors.TimeoutError())

    await consumer._record_consumer_metrics_loop()

    live, _ = consumer.liveness()
    assert live is False


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True], ids=["returns", "raises"])
async def test_handling_is_set_only_while_the_handler_runs(
    custom_ini: Callable[[str], None], fails: bool
) -> None:
    """The handler start time clears however the handler ends, so idle liveness relies on fetches."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")
    consumer.nak = AsyncMock()  # type: ignore[method-assign]
    seen: list[bool] = []

    async def handler(_msg: Msg) -> None:
        seen.append(consumer._handler_started is not None)
        if fails:
            raise RuntimeError("boom")

    consumer.message_handler = handler  # type: ignore[method-assign]

    await consumer._resilient_message_handler(AsyncMock(spec=Msg))

    assert seen == [True]
    assert consumer._handler_started is None


def _stalled_cycle_consumer(
    mock_jetstream: MagicMock, mock_pull_subscription: MagicMock, fetch_error: Exception
) -> PullConsumer:
    """Return a consumer past its liveness budget whose next fetch raises fetch_error."""
    consumer = PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")
    consumer.jetstream = mock_jetstream
    consumer.nats_conn = MagicMock()
    consumer.nats_conn.is_closed = False
    consumer.running = True
    consumer.idle_wait = 0
    consumer._ensure_consumer_exists = AsyncMock()  # type: ignore[method-assign]
    mock_jetstream.pull_subscribe_bind.return_value = mock_pull_subscription

    async def fetch_once(*_args: object, **_kwargs: object) -> None:
        consumer.running = False
        raise fetch_error

    mock_pull_subscription.fetch.side_effect = fetch_once
    consumer._last_round_trip -= consumer.liveness_timeout + 1
    return consumer


@pytest.mark.asyncio
async def test_fetch_timeout_with_heartbeats_keeps_consumer_live(
    custom_ini: Callable[[str], None],
    mock_jetstream: MagicMock,
    mock_pull_subscription: MagicMock,
) -> None:
    """nats-py raises FetchTimeoutError when heartbeats arrived but no message did: idle, not broken."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stalled_cycle_consumer(mock_jetstream, mock_pull_subscription, FetchTimeoutError())

    await consumer._run_consumer_cycle()

    live, _ = consumer.liveness()
    assert live is True
    mock_pull_subscription.unsubscribe.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fetch_error",
    [nats.errors.TimeoutError(), TimeoutError()],
    ids=["nats-timeout", "asyncio-timeout"],
)
async def test_fetch_timeout_without_response_does_not_refresh_liveness(
    custom_ini: Callable[[str], None],
    mock_jetstream: MagicMock,
    mock_pull_subscription: MagicMock,
    fetch_error: Exception,
) -> None:
    """A plain TimeoutError means nothing came back, so it must not count as a completed fetch."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stalled_cycle_consumer(mock_jetstream, mock_pull_subscription, fetch_error)

    with pytest.raises(TimeoutError):
        await consumer._run_consumer_cycle()

    live, _ = consumer.liveness()
    assert live is False
    mock_pull_subscription.unsubscribe.assert_awaited_once()


def _stall_metrics_consumer(monkeypatch: pytest.MonkeyPatch, namespace: str) -> PullConsumer:
    """Return a consumer whose stall metrics have their own label set."""
    monkeypatch.setenv("NV_CONFIG_MANAGER_K8S_NAMESPACE", namespace)
    return PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")


@pytest.mark.asyncio
async def test_stuck_handler_is_visible_in_metrics_until_it_returns(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A handler that never returns keeps its start time exported and progress stale."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stall_metrics_consumer(monkeypatch, "stall-handler")
    labels = consumer._metric_labels
    started = CONSUMER_PROCESSING_STARTED.labels(*labels)
    progress = CONSUMER_LAST_PROGRESS.labels(*labels)
    duration = CONSUMER_PROCESSING_DURATION.labels(*labels)
    assert started._value.get() == 0
    progress.set(1)
    seen: list[tuple[float, float]] = []

    async def handler(_msg: Msg) -> None:
        seen.append((started._value.get(), progress._value.get()))

    consumer.message_handler = handler  # type: ignore[method-assign]

    await consumer._resilient_message_handler(AsyncMock(spec=Msg))

    assert seen[0][0] == pytest.approx(time.time(), abs=5)
    assert seen[0][1] == 1
    assert started._value.get() == 0
    assert progress._value.get() == pytest.approx(time.time(), abs=5)
    assert duration._sum.get() >= 0
    assert sum(bucket.get() for bucket in duration._buckets) == 1


@pytest.mark.asyncio
async def test_idle_fetch_counts_as_progress_but_consumer_info_does_not(
    custom_ini: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    mock_jetstream: MagicMock,
) -> None:
    """Progress comes from the consumer loop itself, not from the background metrics task."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stall_metrics_consumer(monkeypatch, "stall-progress")
    labels = consumer._metric_labels
    progress = CONSUMER_LAST_PROGRESS.labels(*labels)
    nats_success = CONSUMER_LAST_NATS_SUCCESS.labels(*labels)
    consumer.jetstream = mock_jetstream
    consumer.nats_conn = MagicMock()
    consumer.nats_conn.is_closed = False
    consumer.running = True
    consumer.metrics_refresh_interval = 0
    consumer._handler_started = time.monotonic()
    mock_jetstream.consumer_info = _info_once(consumer)
    progress.set(1)
    nats_success.set(1)

    await consumer._record_consumer_metrics_loop()

    assert progress._value.get() == 1
    assert nats_success._value.get() == pytest.approx(time.time(), abs=5)

    nats_success.set(1)
    consumer._record_fetch()

    assert progress._value.get() == pytest.approx(time.time(), abs=5)
    assert nats_success._value.get() == pytest.approx(time.time(), abs=5)


@pytest.mark.asyncio
async def test_nats_failures_and_reconnects_are_counted(
    custom_ini: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    mock_jetstream: MagicMock,
) -> None:
    """Failed cycles, failed consumer info lookups and reconnects each have a counter."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stall_metrics_consumer(monkeypatch, "stall-failures")
    labels = consumer._metric_labels
    consumer.jetstream = mock_jetstream

    await _run_one_failed_cycle(consumer, nats.errors.TimeoutError())
    assert CONSUMER_NATS_FAILURES.labels(*labels, "cycle")._value.get() == 1

    consumer.running = True
    consumer.metrics_refresh_interval = 0
    mock_jetstream.consumer_info = _info_once(consumer, nats.errors.TimeoutError())
    await consumer._record_consumer_metrics_loop()
    assert CONSUMER_NATS_FAILURES.labels(*labels, "consumer_info")._value.get() == 1

    with (
        patch(
            "nv_config_manager.render.pull_consumer.nats_connection", new_callable=AsyncMock
        ) as connect,
        patch.object(consumer, "_run_pull_consumer", new_callable=AsyncMock),
    ):
        connect.return_value = MagicMock()
        await consumer.main()
        await connect.call_args.kwargs["reconnected_cb"]()
    assert CONSUMER_NATS_RECONNECTS.labels(*labels)._value.get() == 1


@pytest.mark.asyncio
async def test_a_stop_requested_while_connecting_is_not_lost(
    custom_ini: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The config watcher signals once, so a stop that lands mid-connect must stick."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stall_metrics_consumer(monkeypatch, "stop-during-connect")
    consumer.loop = None
    conn = MagicMock(close=AsyncMock())

    async def connect(**_kwargs: object) -> MagicMock:
        consumer._clean_exit()
        return conn

    with (
        patch("nv_config_manager.render.pull_consumer.nats_connection", new=connect),
        patch.object(consumer, "_run_pull_consumer", new_callable=AsyncMock) as run,
    ):
        await consumer.main()

    conn.close.assert_awaited_once()
    run.assert_not_awaited()


@pytest.mark.asyncio
async def test_shutdown_waits_for_the_active_handler_before_closing_nats(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A render that finishes after the connection closed could not acknowledge."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stall_metrics_consumer(monkeypatch, "drain-waits")
    consumer.loop = asyncio.get_running_loop()
    order: list[str] = []
    conn = MagicMock(is_closed=False)
    conn.close = AsyncMock(side_effect=lambda: order.append("closed"))
    consumer.nats_conn = conn
    consumer._handler_started = time.monotonic()

    consumer._clean_exit()
    await asyncio.sleep(pull_consumer.SHUTDOWN_DRAIN_POLL_SECONDS * 3)
    assert order == []
    assert consumer.running is False

    order.append("handled")
    consumer._handler_started = None
    assert consumer._close_task is not None
    await asyncio.wait_for(consumer._close_task, timeout=5.0)

    assert order == ["handled", "closed"]


@pytest.mark.asyncio
async def test_shutdown_closes_nats_once_the_drain_deadline_passes(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A handler that outlasts the drain is cut off and its message redelivered."""
    custom_ini(TEST_NATS_CONFIG)
    monkeypatch.setattr(pull_consumer, "SHUTDOWN_DRAIN_SECONDS", 0.05)
    monkeypatch.setattr(pull_consumer, "SHUTDOWN_DRAIN_POLL_SECONDS", 0.01)
    consumer = _stall_metrics_consumer(monkeypatch, "drain-deadline")
    consumer.loop = asyncio.get_running_loop()
    conn = MagicMock(is_closed=False, close=AsyncMock())
    consumer.nats_conn = conn
    consumer._handler_started = time.monotonic()

    consumer._clean_exit()
    assert consumer._close_task is not None
    await asyncio.wait_for(consumer._close_task, timeout=5.0)

    conn.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_idle_consumer_closes_nats_without_waiting(
    custom_ini: Callable[[str], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing in flight there is nothing to drain."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = _stall_metrics_consumer(monkeypatch, "drain-idle")
    consumer.loop = asyncio.get_running_loop()
    conn = MagicMock(is_closed=False, close=AsyncMock())
    consumer.nats_conn = conn
    sleep = AsyncMock()
    monkeypatch.setattr(pull_consumer.asyncio, "sleep", sleep)

    consumer._clean_exit()
    consumer._clean_exit()
    assert consumer._close_task is not None
    await consumer._close_task

    conn.close.assert_awaited_once()
    sleep.assert_not_awaited()


def test_render_consumer_metrics_are_labeled_by_fixed_consumer(custom_ini, monkeypatch):
    """Render exports consumer state without relying on a NATS monitoring exporter."""
    custom_ini(TEST_NATS_CONFIG)
    monkeypatch.setenv("NV_CONFIG_MANAGER_K8S_NAMESPACE", "site-a")
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    info = MagicMock(
        num_pending=12,
        num_ack_pending=3,
        num_redelivered=2,
        num_waiting=4,
    )

    consumer._record_consumer_metrics(info)

    labels = (consumer.queue, consumer.stream, "site-a")
    assert CONSUMER_PENDING.labels(*labels)._value.get() == 12
    assert CONSUMER_ACK_PENDING.labels(*labels)._value.get() == 3
    assert CONSUMER_REDELIVERED.labels(*labels)._value.get() == 2
    assert CONSUMER_WAITING.labels(*labels)._value.get() == 4

    consumer._remove_consumer_metrics()

    for metric in (
        CONSUMER_PENDING,
        CONSUMER_ACK_PENDING,
        CONSUMER_REDELIVERED,
        CONSUMER_WAITING,
    ):
        assert labels not in metric._metrics


def test_consumer_metrics_can_be_removed_before_first_sample(custom_ini):
    """A failed initial lookup must not terminate the metrics task."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="never-recorded-stream",
        subject="never-recorded-subject",
        queue_suffix="never-recorded-consumer",
    )

    consumer._remove_consumer_metrics()


@pytest.mark.asyncio
async def test_pull_consumer_message_handler_not_implemented(custom_ini):
    """Test that message_handler raises NotImplementedError in base class."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)

    with pytest.raises(NotImplementedError):
        await consumer.message_handler(mock_msg)


@pytest.mark.asyncio
async def test_pull_nautobot_consumer_initialization(custom_ini):
    """Test PullNautobotConsumer initialization."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    assert consumer.stream == "nautobot"
    assert consumer.subject == "nautobot"
    assert consumer.api_prefix == "$JS.CUSTOM.API"
    assert "nautobot" in consumer.queue


@pytest.mark.asyncio
async def test_pull_consumer_uses_configured_durable_name(custom_ini):
    """Each stream can provide its exact authorized durable name."""
    configured = TEST_NATS_CONFIG.replace(
        "nautobot_consumer_name=nv-config-manager-nautobot",
        "nautobot_consumer_name=externally-owned-nautobot",
    )
    custom_ini(configured)

    consumer = PullNautobotConsumer()

    assert consumer.queue == "externally-owned-nautobot"


@pytest.mark.asyncio
async def test_pull_dcim_consumer_uses_generic_event_configuration(custom_ini):
    """The generic consumer retains legacy stream and durable settings during migration."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDCIMConsumer()

    assert consumer.stream == "nautobot"
    assert consumer.subject == "nautobot"
    assert consumer.queue == "nv-config-manager-nautobot"
    assert consumer.api_prefix == "$JS.CUSTOM.API"


@pytest.mark.asyncio
async def test_pull_dcim_consumer_normalizes_before_dispatch(mock_dispatcher, custom_ini):
    """Render routing only receives the provider-neutral event representation."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDCIMConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"provider": "synthetic"}).encode()
    mock_msg.ack = AsyncMock()
    normalized_event = MagicMock()

    with patch(
        "nv_config_manager.render.pull_consumer.normalize_dcim_event",
        return_value=normalized_event,
    ) as normalize:
        await consumer.message_handler(mock_msg)

    normalize.assert_called_once_with({"provider": "synthetic"})
    mock_dispatcher.dcim_event_dispatch.assert_awaited_once_with(normalized_event, event_key=None)
    mock_msg.ack.assert_called_once()


@pytest.mark.asyncio
async def test_pull_nautobot_consumer_message_handler_success(mock_dispatcher, custom_ini):
    """Test PullNautobotConsumer successful message handling."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"test": "data"}).encode()
    mock_msg.ack = AsyncMock()

    normalized_event = MagicMock()
    with patch(
        "nv_config_manager.render.pull_consumer.normalize_dcim_event",
        return_value=normalized_event,
    ):
        await consumer.message_handler(mock_msg)

    mock_dispatcher.dcim_event_dispatch.assert_awaited_once_with(normalized_event, event_key=None)
    mock_msg.ack.assert_called_once()


@pytest.mark.asyncio
async def test_pull_nautobot_consumer_device_not_enabled_error(mock_dispatcher, custom_ini):
    """Test PullNautobotConsumer handles DeviceNotEnabledError."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"test": "data"}).encode()
    mock_msg.ack = AsyncMock()

    # Make dispatcher raise DeviceNotEnabledError
    mock_dispatcher.dcim_event_dispatch.side_effect = DeviceNotEnabledError("Device not enabled")

    normalized_event = MagicMock()
    with patch(
        "nv_config_manager.render.pull_consumer.normalize_dcim_event",
        return_value=normalized_event,
    ):
        await consumer.message_handler(mock_msg)

    mock_dispatcher.dcim_event_dispatch.assert_awaited_once_with(normalized_event, event_key=None)
    mock_msg.ack.assert_called_once()


@pytest.mark.asyncio
async def test_pull_nautobot_consumer_exception_handling(mock_dispatcher, custom_ini):
    """Test PullNautobotConsumer handles general exceptions."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"test": "data"}).encode()
    mock_msg.nak = AsyncMock()

    # Make dispatcher raise a general exception
    mock_dispatcher.dcim_event_dispatch.side_effect = Exception("Processing error")

    normalized_event = MagicMock()
    with patch(
        "nv_config_manager.render.pull_consumer.normalize_dcim_event",
        return_value=normalized_event,
    ):
        await consumer.message_handler(mock_msg)

    mock_dispatcher.dcim_event_dispatch.assert_awaited_once_with(normalized_event, event_key=None)
    mock_msg.nak.assert_called_once()


@pytest.mark.asyncio
async def test_pull_device_change_consumer_initialization(custom_ini):
    """Test PullDeviceChangeConsumer initialization."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    assert consumer.stream == "nv-config-manager"
    assert consumer.subject == "nv-config-manager.nautobotchange"
    assert consumer.api_prefix == "$JS.API"
    assert "device" in consumer.queue


@pytest.mark.asyncio
async def test_pull_consumer_uses_configured_api_prefix(custom_ini):
    """Test that pull consumers create JetStream context with the configured API prefix."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
        api_prefix="$JS.CUSTOM.API",
    )
    mock_conn = MagicMock()
    mock_conn.is_closed = True
    mock_conn.jetstream.return_value = MagicMock()

    with (
        patch(
            "nv_config_manager.render.pull_consumer.nats_connection", new_callable=AsyncMock
        ) as mock_nats_connection,
        patch.object(consumer, "_run_pull_consumer", new_callable=AsyncMock),
    ):
        mock_nats_connection.return_value = mock_conn

        await consumer.main()

    mock_conn.jetstream.assert_called_once_with(prefix="$JS.CUSTOM.API")


@pytest.mark.asyncio
@pytest.mark.parametrize("claim_token", [None, "owner-token"])
async def test_pull_device_change_consumer_success(
    mock_dispatcher: MagicMock,
    mock_lock: MagicMock,
    custom_ini: Callable[[str], None],
    claim_token: str | None,
) -> None:
    """Test PullDeviceChangeConsumer successful message handling."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    mock_msg = AsyncMock(spec=Msg)
    data = {"device_id": "test-device"}
    if claim_token is not None:
        data["queue_claim_token"] = claim_token
    mock_msg.data = json.dumps(data).encode()
    mock_msg.ack = AsyncMock()
    mock_lock.acquire.return_value = True

    with patch(
        "nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock
    ) as mock_clear_queued:
        # Mock the async dispatch method
        mock_dispatcher.nautobot_change_dispatch = AsyncMock()
        await consumer.message_handler(mock_msg)

    mock_clear_queued.assert_awaited_once_with("test-device", token=claim_token)
    mock_msg.ack.assert_called_once()
    mock_dispatcher.nautobot_change_dispatch.assert_called_once_with(data, superseded=False)
    mock_lock.release.assert_called_once()


@pytest.mark.asyncio
async def test_pull_device_change_consumer_lock_failure(mock_dispatcher, mock_lock, custom_ini):
    """Test PullDeviceChangeConsumer when lock cannot be acquired."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"device_id": "test-device"}).encode()
    mock_msg.nak = AsyncMock()
    mock_lock.acquire.return_value = False

    with patch(
        "nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock
    ) as mock_clear_queued:
        await consumer.message_handler(mock_msg)

    # clear_queued should NOT be called when lock acquisition fails
    mock_clear_queued.assert_not_awaited()
    mock_msg.nak.assert_called_once_with(delay=5)
    # Lock release should NOT be called since acquire failed
    mock_lock.release.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", [RenderException("Render failed"), FilterException("Missing input")]
)
async def test_pull_device_change_consumer_render_exception(
    mock_dispatcher, mock_lock, custom_ini, failure
):
    """Test PullDeviceChangeConsumer handles RenderException."""
    custom_ini(TEST_NATS_CONFIG)

    consumer = PullDeviceChangeConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"device_id": "test-device"}).encode()
    mock_msg.ack = AsyncMock()
    mock_lock.acquire.return_value = True

    with patch("nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock):
        # Mock the async dispatch method to raise exception
        mock_dispatcher.nautobot_change_dispatch = AsyncMock(side_effect=failure)
        await consumer.message_handler(mock_msg)

    # Should still ack the message for RenderException
    mock_msg.ack.assert_called_once()
    mock_msg.nak.assert_not_called()
    mock_lock.release.assert_awaited_once()


@pytest.mark.asyncio
async def test_pull_device_change_consumer_general_exception(
    mock_dispatcher, mock_lock, custom_ini
):
    """Test PullDeviceChangeConsumer handles general exceptions."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    mock_msg = AsyncMock(spec=Msg)
    mock_msg.data = json.dumps({"device_id": "test-device"}).encode()
    mock_msg.nak = AsyncMock()
    mock_lock.acquire.return_value = True

    with patch("nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock):
        # Mock the async dispatch method to raise exception
        mock_dispatcher.nautobot_change_dispatch = AsyncMock(
            side_effect=Exception("Processing error")
        )
        await consumer.message_handler(mock_msg)

    # Should nak the message for general exception
    mock_msg.nak.assert_called_once()
    mock_lock.release.assert_awaited_once()


def _given_up(consumer: PullConsumer, reason: str) -> float:
    return CONSUMER_GIVEN_UP.labels(
        consumer.queue, consumer.stream, consumer.namespace, reason
    )._value.get()


def _delivered_msg(device_id: str, num_delivered: int) -> AsyncMock:
    msg = AsyncMock(spec=Msg)
    msg.data = json.dumps({"device_id": device_id}).encode()
    msg.metadata = MagicMock()
    msg.metadata.num_delivered = num_delivered
    return msg


@pytest.mark.asyncio
async def test_device_change_lock_failure_gives_up_on_last_delivery(
    mock_dispatcher, mock_lock, custom_ini
):
    """A message that never wins the device lock is terminated, not naked forever."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 1000
    mock_msg = _delivered_msg("test-device", 1000)
    mock_lock.acquire.return_value = False
    lock_before = _given_up(consumer, "lock")
    failed_before = _given_up(consumer, "failed")

    await consumer.message_handler(mock_msg)

    mock_msg.term.assert_awaited_once()
    mock_msg.nak.assert_not_awaited()
    assert _given_up(consumer, "lock") == lock_before + 1
    assert _given_up(consumer, "failed") == failed_before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "term_error", [RuntimeError("connection closed"), nats.errors.NoRespondersError()]
)
async def test_lock_give_up_is_not_counted_or_repeated_when_term_fails(
    mock_dispatcher, mock_lock, custom_ini, term_error
):
    """A termination that does not go out is not counted, and is not retried as a failure."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 1000
    mock_msg = _delivered_msg("test-device", 1000)
    mock_msg.term.side_effect = term_error
    mock_lock.acquire.return_value = False
    lock_before = _given_up(consumer, "lock")
    failed_before = _given_up(consumer, "failed")

    await consumer._resilient_message_handler(mock_msg)

    mock_msg.term.assert_awaited_once()
    assert _given_up(consumer, "lock") == lock_before
    assert _given_up(consumer, "failed") == failed_before


@pytest.mark.asyncio
async def test_failed_handler_give_up_is_not_repeated_when_term_fails(
    mock_dispatcher, mock_lock, custom_ini
):
    """A render that fails on its last delivery is terminated once, under its own reason."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 1000
    mock_msg = _delivered_msg("test-device", 1000)
    mock_msg.term.side_effect = RuntimeError("connection closed")
    mock_dispatcher.nautobot_change_dispatch.side_effect = RuntimeError("redis down")
    failed_before = _given_up(consumer, "failed")

    await consumer._resilient_message_handler(mock_msg)

    mock_msg.term.assert_awaited_once()
    assert _given_up(consumer, "failed") == failed_before


@pytest.mark.asyncio
async def test_device_change_lock_failure_retries_before_last_delivery(
    mock_dispatcher, mock_lock, custom_ini
):
    """Lock contention keeps retrying, at the capped lock delay, until the delivery limit."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 1000
    mock_msg = _delivered_msg("test-device", 999)
    mock_lock.acquire.return_value = False

    await consumer.message_handler(mock_msg)

    mock_msg.nak.assert_awaited_once_with(delay=30)
    mock_msg.term.assert_not_awaited()


@pytest.mark.parametrize(("num_delivered", "delay"), [(1, 5), (2, 10), (3, 20), (4, 30), (19, 30)])
def test_lock_retry_delay_backs_off_to_cap(num_delivered, delay):
    """Lock waits start short and back off to a 30s cap."""
    assert _lock_retry_delay(_delivered_msg("test-device", num_delivered)) == delay


def test_lock_waits_within_delivery_limit_outlast_device_lock():
    """A render waiting on another render's lock does not give up while that lock can be held."""
    total_wait = sum(
        _lock_retry_delay(_delivered_msg("test-device", delivery))
        for delivery in range(1, CONSUMER_MAX_DELIVER)
    )
    assert total_wait > LOCK_TIMEOUT_SECONDS


@pytest.mark.asyncio
async def test_device_change_unbounded_durable_never_gives_up(
    mock_dispatcher, mock_lock, custom_ini
):
    """A durable with max_deliver=-1 keeps the message circulating."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = -1
    mock_msg = _delivered_msg("test-device", 5000)
    mock_lock.acquire.return_value = False
    lock_before = _given_up(consumer, "lock")

    await consumer.message_handler(mock_msg)

    mock_msg.nak.assert_awaited_once_with(delay=30)
    mock_msg.term.assert_not_awaited()
    assert _given_up(consumer, "lock") == lock_before


@pytest.mark.asyncio
async def test_device_change_failure_gives_up_on_last_delivery(
    mock_dispatcher, mock_lock, custom_ini
):
    """A render that fails on every delivery is terminated on the last one."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 3
    mock_msg = _delivered_msg("test-device", 3)
    mock_lock.acquire.return_value = True
    failed_before = _given_up(consumer, "failed")

    with patch("nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock):
        mock_dispatcher.nautobot_change_dispatch = AsyncMock(side_effect=Exception("down"))
        await consumer.message_handler(mock_msg)

    assert _given_up(consumer, "failed") == failed_before + 1
    mock_msg.term.assert_awaited_once()
    mock_msg.nak.assert_not_awaited()
    mock_lock.release.assert_awaited_once()


@pytest.mark.parametrize(
    ("num_delivered", "delay"),
    [(1, 1), (2, 2), (3, 4), (6, 32), (7, 60), (1000, 60)],
)
@pytest.mark.asyncio
async def test_device_change_failure_backs_off(
    mock_dispatcher, mock_lock, custom_ini, num_delivered, delay
):
    """Failed renders wait longer on each delivery, up to a minute."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = -1
    mock_msg = _delivered_msg("test-device", num_delivered)
    mock_lock.acquire.return_value = True

    with patch("nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock):
        mock_dispatcher.nautobot_change_dispatch = AsyncMock(side_effect=Exception("down"))
        await consumer.message_handler(mock_msg)

    mock_msg.nak.assert_awaited_once_with(delay=delay)


@pytest.mark.asyncio
async def test_dcim_consumer_failure_backs_off(mock_dispatcher, custom_ini):
    """DCIM change events back off too, so an outage does not exhaust the delivery limit."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDCIMConsumer()
    mock_msg = _delivered_msg("unused", 4)
    mock_dispatcher.dcim_event_dispatch.side_effect = Exception("down")

    with patch(
        "nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=MagicMock()
    ):
        await consumer.message_handler(mock_msg)

    mock_msg.nak.assert_awaited_once_with(delay=8)


@pytest.mark.asyncio
async def test_dcim_consumer_failure_gives_up_on_last_delivery(mock_dispatcher, custom_ini):
    """A DCIM change event that fails on every delivery is terminated and logged."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDCIMConsumer()
    consumer.max_deliver = 20
    mock_msg = _delivered_msg("unused", 20)
    mock_dispatcher.dcim_event_dispatch.side_effect = Exception("down")

    with (
        patch(
            "nv_config_manager.render.pull_consumer.normalize_dcim_event",
            return_value=MagicMock(),
        ),
        patch.object(consumer.logger, "error") as log_error,
    ):
        await consumer.message_handler(mock_msg)

    mock_msg.term.assert_awaited_once()
    mock_msg.nak.assert_not_awaited()
    assert any("Giving up" in c.args[0] for c in log_error.call_args_list)


@pytest.mark.asyncio
async def test_lock_error_gives_up_on_last_delivery(mock_dispatcher, mock_lock, custom_ini):
    """A lock that cannot be reached, such as Redis being down, still ends in a logged give-up."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 20
    mock_msg = _delivered_msg("test-device", 20)
    mock_lock.acquire.side_effect = ConnectionError("redis down")

    with patch.object(consumer.logger, "error") as log_error:
        await consumer._resilient_message_handler(mock_msg)

    mock_msg.term.assert_awaited_once()
    mock_msg.nak.assert_not_awaited()
    assert any("Giving up" in c.args[0] for c in log_error.call_args_list)


@pytest.mark.asyncio
async def test_lock_error_backs_off_before_last_delivery(mock_dispatcher, mock_lock, custom_ini):
    """A lock error before the last delivery is retried with the failure backoff."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 20
    mock_msg = _delivered_msg("test-device", 3)
    mock_lock.acquire.side_effect = ConnectionError("redis down")

    await consumer._resilient_message_handler(mock_msg)

    mock_msg.nak.assert_awaited_once_with(delay=4)
    mock_msg.term.assert_not_awaited()


@pytest.mark.asyncio
async def test_metrics_refresh_tracks_edited_delivery_limit(custom_ini, mock_jetstream):
    """A limit edited on the durable is picked up without restarting the consumer."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 20
    consumer.jetstream = mock_jetstream
    consumer.nats_conn = MagicMock(is_closed=False)
    consumer.running = True
    mock_jetstream.consumer_info.return_value = MagicMock(
        config=MagicMock(max_deliver=50),
        num_pending=0,
        num_ack_pending=0,
        num_redelivered=0,
        num_waiting=0,
    )

    async def stop(_seconds):
        consumer.running = False

    with patch("nv_config_manager.render.pull_consumer.asyncio.sleep", side_effect=stop):
        await consumer._record_consumer_metrics_loop()

    assert consumer.max_deliver == 50


@pytest.mark.asyncio
async def test_resilient_message_handler_success(custom_ini):
    """Test _resilient_message_handler with successful processing."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)

    # Mock the message_handler method to succeed
    consumer.message_handler = AsyncMock()

    await consumer._resilient_message_handler(mock_msg)

    consumer.message_handler.assert_called_once_with(mock_msg)


@pytest.mark.asyncio
async def test_resilient_message_handler_consumer_error(custom_ini):
    """Test _resilient_message_handler naks message on any error."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)

    # Mock the message_handler method to raise any error
    consumer.message_handler = AsyncMock(side_effect=Exception("processing error"))
    consumer.nak = AsyncMock()

    # Should not raise, should nak the message instead
    await consumer._resilient_message_handler(mock_msg)

    consumer.nak.assert_called_once_with(mock_msg, delay=1)


@pytest.mark.asyncio
async def test_resilient_message_handler_general_error(custom_ini):
    """Test _resilient_message_handler with general error."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.nak = AsyncMock()

    # Mock the message_handler method to raise a general error
    consumer.message_handler = AsyncMock(side_effect=Exception("general error"))

    await consumer._resilient_message_handler(mock_msg)

    # Should attempt to nak the message
    mock_msg.nak.assert_called_once()


@pytest.mark.asyncio
async def test_missing_consumer_is_created(custom_ini, mock_jetstream):
    """Runtime creates the exact durable authorized by the NATS owner."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    consumer.jetstream = mock_jetstream
    mock_jetstream.consumer_info.side_effect = NotFoundError

    await consumer._ensure_consumer_exists()

    mock_jetstream.consumer_info.assert_called_once_with("test_stream", consumer.queue)
    mock_jetstream.add_consumer.assert_awaited_once()
    stream = mock_jetstream.add_consumer.await_args.kwargs["stream"]
    config = mock_jetstream.add_consumer.await_args.kwargs["config"]
    assert stream == "test_stream"
    assert config.durable_name == consumer.queue
    assert config.filter_subject == "test_subject"
    assert config.deliver_policy == DeliverPolicy.NEW
    mock_jetstream.delete_consumer.assert_not_called()


@pytest.mark.asyncio
async def test_recreated_consumer_replaces_previous_delivery_limit(custom_ini, mock_jetstream):
    """A durable recreated after a reset is given up on at its own limit, not the old one."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    consumer.jetstream = mock_jetstream
    consumer.max_deliver = 5
    mock_jetstream.consumer_info.side_effect = NotFoundError

    await consumer._ensure_consumer_exists()

    assert consumer.max_deliver == CONSUMER_MAX_DELIVER


@pytest.mark.asyncio
async def test_existing_consumer_is_not_modified(custom_ini, mock_jetstream):
    """An existing durable retains its established delivery position and policy."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    consumer.jetstream = mock_jetstream

    await consumer._ensure_consumer_exists()

    mock_jetstream.add_consumer.assert_not_called()
    mock_jetstream.delete_consumer.assert_not_called()


@pytest.mark.asyncio
async def test_existing_consumer_mismatch_logs_admin_update_request(custom_ini, mock_jetstream):
    """An externally managed consumer mismatch produces an actionable request."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    consumer.jetstream = mock_jetstream
    consumer.logger = MagicMock()
    existing = MagicMock()
    existing.config = ConsumerConfig(
        durable_name=consumer.queue,
        filter_subject="wrong.subject",
        deliver_policy=DeliverPolicy.ALL,
        ack_policy=AckPolicy.NONE,
        ack_wait=30,
        max_deliver=5,
    )
    mock_jetstream.consumer_info.return_value = existing

    await consumer._ensure_consumer_exists()

    warning = consumer.logger.warning.call_args.args
    assert "filter_subject" in warning[2]
    assert "ack_policy" in warning[2]
    assert "ack_wait" in warning[2]
    assert "max_deliver" in warning[2]
    assert "Ask the NATS administrator" in warning[3]
    assert "Delivery policy may retain" in warning[3]
    # JetStream enforces the durable's limit, so the consumer gives up at that one.
    assert consumer.max_deliver == 5


@pytest.mark.asyncio
async def test_missing_consumer_permission_error_logs_provision_request(custom_ini, mock_jetstream):
    """Restricted accounts tell operators exactly how to provision the durable."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
        api_prefix="$JS.IMPORTED.API",
    )
    consumer.jetstream = mock_jetstream
    consumer.logger = MagicMock()
    mock_jetstream.consumer_info.side_effect = NotFoundError

    async def denied_creation(*_args, **_kwargs):
        consumer._last_permission_error = nats.errors.Error(
            "nats: permissions violation for publish"
        )
        raise nats.errors.TimeoutError

    mock_jetstream.add_consumer.side_effect = denied_creation

    with pytest.raises(nats.errors.TimeoutError):
        await consumer._ensure_consumer_exists()

    message = consumer.logger.error.call_args.args[2]
    assert "$JS.IMPORTED.API.CONSUMER.DURABLE.CREATE.test_stream" in message
    assert "deliver_policy='new'" in message
    assert "filter_subject='test_subject'" in message


@pytest.mark.asyncio
async def test_consumer_lookup_propagates_transient_errors(custom_ini, mock_jetstream):
    """A transient lookup failure retries without attempting creation."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )
    consumer.jetstream = mock_jetstream

    mock_jetstream.consumer_info.side_effect = TimeoutError("transient")

    with pytest.raises(TimeoutError):
        await consumer._ensure_consumer_exists()

    mock_jetstream.add_consumer.assert_not_called()
    mock_jetstream.delete_consumer.assert_not_called()


@pytest.mark.asyncio
async def test_consumer_cycle_binds_stream_explicitly(
    custom_ini, mock_jetstream, mock_pull_subscription
):
    """Naming the stream avoids a $JS.API.STREAM.NAMES lookup, which is not exported
    across NATS account boundaries."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="nautobot",
        subject="nautobot",
        queue_suffix="nautobot",
        api_prefix="$JS.EXTERNAL.API",
    )
    consumer.jetstream = mock_jetstream
    mock_jetstream.pull_subscribe_bind.return_value = mock_pull_subscription
    consumer.nats_conn = MagicMock()
    consumer.nats_conn.is_closed = False
    # Skip the message loop; this asserts only how the subscription is bound.
    consumer.running = False

    await consumer._run_consumer_cycle()

    mock_jetstream.pull_subscribe_bind.assert_awaited_once_with(
        consumer=consumer.queue, stream="nautobot"
    )
    mock_jetstream.pull_subscribe.assert_not_called()


async def _run_one_failed_cycle(consumer: PullConsumer, error: Exception) -> None:
    """Drive the recreate loop through a single failed cycle."""

    async def fail_once() -> None:
        consumer.running = False
        raise error

    consumer.nats_conn = MagicMock()
    consumer.nats_conn.is_closed = False
    consumer.error_backoff = 0
    with (
        patch.object(consumer, "_run_consumer_cycle", side_effect=fail_once),
        patch.object(consumer, "_record_consumer_metrics_loop", new=AsyncMock()),
    ):
        await consumer._run_pull_consumer()


@pytest.mark.asyncio
async def test_failed_cycle_past_liveness_budget_exits_the_consumer(
    custom_ini: Callable[[str], None],
) -> None:
    """A loop that only fails raises out, so the process exits instead of retrying forever."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")
    consumer.jetstream = MagicMock()
    consumer._last_round_trip -= consumer.liveness_timeout + 1

    with pytest.raises(RuntimeError, match="no successful fetch or consumer info") as excinfo:
        await _run_one_failed_cycle(consumer, nats.errors.TimeoutError())

    assert isinstance(excinfo.value.__cause__, nats.errors.TimeoutError)
    assert consumer.running is False


@pytest.mark.asyncio
async def test_failed_cycle_within_liveness_budget_keeps_retrying(
    custom_ini: Callable[[str], None],
) -> None:
    """A transient failure is retried; only a stall past the budget exits."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(stream="test_stream", subject="test_subject", queue_suffix="test_queue")
    consumer.jetstream = MagicMock()
    cycle = AsyncMock(side_effect=nats.errors.TimeoutError())
    consumer.nats_conn = MagicMock()
    consumer.nats_conn.is_closed = False
    consumer.error_backoff = 0

    async def stop_after_backoff(_delay: float) -> None:
        consumer.running = False

    with (
        patch.object(consumer, "_run_consumer_cycle", cycle),
        patch.object(consumer, "_record_consumer_metrics_loop", new=AsyncMock()),
        patch("nv_config_manager.render.pull_consumer.asyncio.sleep", new=stop_after_backoff),
    ):
        await consumer._run_pull_consumer()

    cycle.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_stream_is_recreated_before_retry(custom_ini, mock_jetstream):
    """Bundled NATS that lost its JetStream state gets this consumer's stream back."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    consumer.logger = MagicMock()
    stream_missing = NotFoundError(code=404, err_code=10059, description="stream not found")

    with patch(
        "nv_config_manager.render.pull_consumer.ensure_local_streams",
        new=AsyncMock(return_value=["nautobot"]),
    ) as ensure:
        await _run_one_failed_cycle(consumer, stream_missing)

    ensure.assert_awaited_once_with(consumer.nats_conn, streams=["nautobot"])
    assert "re-created" in consumer.logger.warning.call_args.args[0]


LOCAL_NATS_CONFIG = TEST_NATS_CONFIG.replace("local=false", "local=true")
FIRST_STREAM = datetime(2026, 10, 5, 20, 0, tzinfo=UTC)
RECREATED_STREAM = datetime(2026, 10, 5, 20, 50, tzinfo=UTC)


@pytest.mark.asyncio
async def test_lost_bundled_stream_is_recovered_in_process_past_the_liveness_budget(
    custom_ini, mock_jetstream
):
    """Exiting would forget the old stream, and the restarted durable would skip stored events."""
    custom_ini(LOCAL_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    consumer._consumed_stream_created = FIRST_STREAM
    consumer._last_round_trip -= consumer.liveness_timeout + 1
    stream_missing = NotFoundError(code=404, err_code=10059, description="stream not found")

    with patch(
        "nv_config_manager.render.pull_consumer.ensure_local_streams",
        new=AsyncMock(return_value=["nautobot"]),
    ) as ensure:
        await _run_one_failed_cycle(consumer, stream_missing)

    ensure.assert_awaited_once()
    assert consumer._consumed_stream_created == FIRST_STREAM
    assert consumer.liveness()[0]


@pytest.mark.asyncio
async def test_missing_external_stream_still_exits_past_the_liveness_budget(
    custom_ini, mock_jetstream
):
    """Only bundled NATS re-creates streams; elsewhere a missing stream is not recoverable here."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    consumer._last_round_trip -= consumer.liveness_timeout + 1
    stream_missing = NotFoundError(code=404, err_code=10059, description="stream not found")

    with pytest.raises(RuntimeError, match="is exiting to be restarted"):
        await _run_one_failed_cycle(consumer, stream_missing)


def _local_consumer(mock_jetstream: MagicMock, stream_created: datetime) -> PullConsumer:
    """Return a bundled-NATS consumer whose stream reports the given creation time."""
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    mock_jetstream.stream_info = AsyncMock(return_value=MagicMock(created=stream_created))
    return consumer


async def _deliver_policy_for_missing_durable(consumer: PullConsumer, jetstream: MagicMock):
    """Create the missing durable and return the delivery policy it was created with."""
    jetstream.consumer_info.side_effect = NotFoundError
    jetstream.add_consumer.reset_mock()
    await consumer._ensure_consumer_exists()
    return jetstream.add_consumer.await_args.kwargs["config"].deliver_policy


@pytest.mark.asyncio
async def test_recreated_stream_delivers_messages_buffered_before_durable(
    custom_ini, mock_jetstream
):
    """Messages stored before the durable exists are delivered, whoever re-created the stream."""
    custom_ini(LOCAL_NATS_CONFIG)
    consumer = _local_consumer(mock_jetstream, FIRST_STREAM)
    await consumer._ensure_consumer_exists()

    mock_jetstream.stream_info.return_value = MagicMock(created=RECREATED_STREAM)

    assert await _deliver_policy_for_missing_durable(consumer, mock_jetstream) == DeliverPolicy.ALL


@pytest.mark.asyncio
async def test_recreated_stream_keeps_all_policy_until_durable_exists(custom_ini, mock_jetstream):
    """A failed creation attempt does not fall back to NEW on the next cycle."""
    custom_ini(LOCAL_NATS_CONFIG)
    consumer = _local_consumer(mock_jetstream, FIRST_STREAM)
    await consumer._ensure_consumer_exists()
    mock_jetstream.stream_info.return_value = MagicMock(created=RECREATED_STREAM)
    mock_jetstream.consumer_info.side_effect = NotFoundError
    mock_jetstream.add_consumer.side_effect = RuntimeError("transient")

    with pytest.raises(RuntimeError):
        await consumer._ensure_consumer_exists()
    mock_jetstream.add_consumer.side_effect = None

    assert await _deliver_policy_for_missing_durable(consumer, mock_jetstream) == DeliverPolicy.ALL


@pytest.mark.asyncio
async def test_durable_missing_from_same_stream_starts_at_new(custom_ini, mock_jetstream):
    """A durable deleted from a stream that was not re-created does not replay history."""
    custom_ini(LOCAL_NATS_CONFIG)
    consumer = _local_consumer(mock_jetstream, FIRST_STREAM)
    await consumer._ensure_consumer_exists()

    assert await _deliver_policy_for_missing_durable(consumer, mock_jetstream) == DeliverPolicy.NEW


@pytest.mark.asyncio
async def test_first_durable_on_bundled_stream_starts_at_new(custom_ini, mock_jetstream):
    """A process that has not consumed from the stream does not replay its history."""
    custom_ini(LOCAL_NATS_CONFIG)
    consumer = _local_consumer(mock_jetstream, RECREATED_STREAM)

    assert await _deliver_policy_for_missing_durable(consumer, mock_jetstream) == DeliverPolicy.NEW


@pytest.mark.asyncio
async def test_external_nats_does_not_read_stream_info(custom_ini, mock_jetstream):
    """External NATS may not export stream info; the durable starts at NEW without it."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    mock_jetstream.stream_info = AsyncMock()

    assert await _deliver_policy_for_missing_durable(consumer, mock_jetstream) == DeliverPolicy.NEW
    mock_jetstream.stream_info.assert_not_called()


@pytest.mark.asyncio
async def test_missing_consumer_does_not_touch_streams(custom_ini, mock_jetstream):
    """Only a missing stream triggers stream creation; a missing durable does not."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    consumer_missing = NotFoundError(code=404, err_code=10014, description="consumer not found")

    with patch(
        "nv_config_manager.render.pull_consumer.ensure_local_streams", new=AsyncMock()
    ) as ensure:
        await _run_one_failed_cycle(consumer, consumer_missing)

    ensure.assert_not_awaited()


@pytest.mark.asyncio
async def test_stream_recreation_failure_does_not_stop_consumer(custom_ini, mock_jetstream):
    """A failed re-creation is logged and the loop keeps retrying."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullNautobotConsumer()
    consumer.jetstream = mock_jetstream
    consumer.logger = MagicMock()
    stream_missing = NotFoundError(code=404, err_code=10059, description="stream not found")

    with patch(
        "nv_config_manager.render.pull_consumer.ensure_local_streams",
        new=AsyncMock(side_effect=RuntimeError("denied")),
    ):
        await _run_one_failed_cycle(consumer, stream_missing)

    assert "Could not re-create missing stream" in consumer.logger.error.call_args.args[0]


@pytest.mark.asyncio
async def test_resilient_ack_success(custom_ini):
    """Test resilient_ack with successful acknowledgment."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.ack = AsyncMock()

    await consumer.ack(mock_msg)

    mock_msg.ack.assert_called_once()


@pytest.mark.asyncio
async def test_resilient_ack_no_responders_error(custom_ini):
    """Test resilient_ack handles NoRespondersError gracefully."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.ack = AsyncMock(side_effect=nats.errors.NoRespondersError("no responders"))

    # Should not raise an exception
    await consumer.ack(mock_msg)

    mock_msg.ack.assert_called_once()


@pytest.mark.asyncio
async def test_resilient_ack_other_error(custom_ini):
    """Test resilient_ack re-raises other errors."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.ack = AsyncMock(side_effect=Exception("other error"))

    with pytest.raises(Exception, match="other error"):
        await consumer.ack(mock_msg)


@pytest.mark.asyncio
async def test_resilient_nak_success(custom_ini):
    """Test resilient_nak with successful negative acknowledgment."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.nak = AsyncMock()

    await consumer.nak(mock_msg)

    mock_msg.nak.assert_called_once()


@pytest.mark.asyncio
async def test_resilient_nak_with_delay(custom_ini):
    """Test resilient_nak with delay parameter."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.nak = AsyncMock()

    await consumer.nak(mock_msg, delay=10)

    mock_msg.nak.assert_called_once_with(delay=10)


@pytest.mark.asyncio
async def test_resilient_nak_no_responders_error(custom_ini):
    """Test resilient_nak handles NoRespondersError gracefully."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.nak = AsyncMock(side_effect=nats.errors.NoRespondersError("no responders"))

    # Should not raise an exception
    await consumer.nak(mock_msg)

    mock_msg.nak.assert_called_once()


@pytest.mark.asyncio
async def test_resilient_nak_other_error(custom_ini):
    """Test resilient_nak does re-raise other errors."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    mock_msg = AsyncMock(spec=Msg)
    mock_msg.nak = AsyncMock(side_effect=Exception("other error"))

    with pytest.raises(Exception, match="other error"):
        await consumer.nak(mock_msg)


@pytest.mark.asyncio
async def test_heartbeat_configuration(custom_ini):
    """Test that consumer is configured with heartbeat interval."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    # Check that heartbeat interval is configured
    assert consumer.heartbeat_interval == 1.0


@pytest.mark.asyncio
async def test_simplified_fetch_with_heartbeat_no_timeout(custom_ini):
    """Test that fetch uses heartbeat without timeout for simplified error handling."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullConsumer(
        stream="test_stream",
        subject="test_subject",
        queue_suffix="test_queue",
    )

    # Verify heartbeat interval is configured
    assert consumer.heartbeat_interval == 1.0
    # Verify timeout was removed
    assert not hasattr(consumer, "pull_timeout")


def _stored_msg(stream: str = "DCIM", sequence: int = 7, second: int = 0) -> AsyncMock:
    msg = AsyncMock(spec=Msg)
    msg.data = json.dumps({"provider": "synthetic"}).encode()
    msg.metadata = MagicMock()
    msg.metadata.num_delivered = 1
    msg.metadata.stream = stream
    msg.metadata.sequence.stream = sequence
    msg.metadata.sequence.consumer = 1
    msg.metadata.timestamp = datetime(2026, 12, 14, 12, 0, second, tzinfo=UTC)
    return msg


def test_event_key_is_stable_across_redeliveries_and_distinct_per_message() -> None:
    """Only the stored message's identity matters, not which delivery this is."""
    first = _stored_msg()
    redelivered = _stored_msg()
    redelivered.metadata.num_delivered = 5
    redelivered.metadata.sequence.consumer = 9

    assert _event_key(first) == _event_key(redelivered)
    assert _event_key(first) != _event_key(_stored_msg(sequence=8))
    assert _event_key(first) != _event_key(_stored_msg(stream="OTHER"))
    # A re-created stream reuses sequence numbers but stores at another time.
    assert _event_key(first) != _event_key(_stored_msg(second=1))


def test_event_key_is_absent_without_jetstream_metadata() -> None:
    """A message that cannot be identified keeps no record instead of a wrong one."""
    plain = AsyncMock(spec=Msg)
    type(plain).metadata = PropertyMock(side_effect=nats.errors.NotJSMessageError)
    assert _event_key(plain) is None
    assert _event_key(_delivered_msg("device", 1)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer_class", [PullDCIMConsumer, PullNautobotConsumer])
async def test_event_consumers_pass_the_stored_message_identity(
    consumer_class: type[PullConsumer],
    mock_dispatcher: MagicMock,
    custom_ini: Callable[[str], None],
) -> None:
    """Both event consumers let a redelivery skip devices it already queued."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = consumer_class()
    msg = _stored_msg()
    event = MagicMock()

    with patch("nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=event):
        await consumer.message_handler(msg)

    mock_dispatcher.dcim_event_dispatch.assert_awaited_once_with(event, event_key=_event_key(msg))
    assert _event_key(msg) is not None


def _given_up_by_cause(consumer: PullConsumer, exception_class: str) -> float:
    return CONSUMER_GIVEN_UP_BY_CAUSE.labels(
        consumer.queue, consumer.stream, consumer.namespace, exception_class
    )._value.get()


@pytest.mark.asyncio
async def test_give_up_records_the_last_delivery_failure_class(
    mock_dispatcher: MagicMock, mock_lock: MagicMock, custom_ini: Callable[[str], None]
) -> None:
    """A render given up on names why, using the same class as its failed attempts."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 3
    mock_lock.acquire.return_value = True
    wrapped = RuntimeError("client wrapper")
    wrapped.__cause__ = TimeoutError("DCIM timed out")
    timeouts_before = _given_up_by_cause(consumer, "TimeoutError")
    wrappers_before = _given_up_by_cause(consumer, "RuntimeError")
    failed_before = _given_up(consumer, "failed")

    with patch("nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock):
        mock_dispatcher.nautobot_change_dispatch = AsyncMock(side_effect=wrapped)
        # Only the final delivery is a give-up.
        await consumer.message_handler(_delivered_msg("test-device", 2))
        assert _given_up_by_cause(consumer, "TimeoutError") == timeouts_before
        await consumer.message_handler(_delivered_msg("test-device", 3))

    assert _given_up(consumer, "failed") == failed_before + 1
    assert _given_up_by_cause(consumer, "TimeoutError") == timeouts_before + 1
    assert _given_up_by_cause(consumer, "RuntimeError") == wrappers_before


@pytest.mark.asyncio
async def test_lock_give_up_has_no_failure_class(
    mock_dispatcher: MagicMock, mock_lock: MagicMock, custom_ini: Callable[[str], None]
) -> None:
    """A render that never won its device lock failed no delivery, so it names no cause."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    consumer.max_deliver = 3
    mock_lock.acquire.return_value = False
    lock_before = _given_up(consumer, "lock")
    samples_before = len(CONSUMER_GIVEN_UP_BY_CAUSE.collect()[0].samples)

    await consumer.message_handler(_delivered_msg("test-device", 3))

    assert _given_up(consumer, "lock") == lock_before + 1
    assert len(CONSUMER_GIVEN_UP_BY_CAUSE.collect()[0].samples) == samples_before


@pytest.mark.asyncio
async def test_event_give_up_records_the_enqueue_failure_class(
    mock_dispatcher: MagicMock, custom_ini: Callable[[str], None]
) -> None:
    """A change event lost after its retries is explained on the event consumer."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDCIMConsumer()
    consumer.max_deliver = 2
    mock_dispatcher.dcim_event_dispatch.side_effect = RenderEnqueueError("1 device not queued")
    before = _given_up_by_cause(consumer, "RenderEnqueueError")
    msg = _delivered_msg("unused", 2)

    with patch("nv_config_manager.render.pull_consumer.normalize_dcim_event"):
        await consumer.message_handler(msg)

    msg.term.assert_awaited_once()
    assert _given_up_by_cause(consumer, "RenderEnqueueError") == before + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("superseded", [False, True])
async def test_device_consumer_tells_the_render_whether_a_newer_request_overtook_it(
    mock_dispatcher: MagicMock,
    mock_lock: MagicMock,
    custom_ini: Callable[[str], None],
    superseded: bool,
) -> None:
    """The request's order is settled under the device lock and passed to the render."""
    custom_ini(TEST_NATS_CONFIG)
    consumer = PullDeviceChangeConsumer()
    data = {"device_id": "test-device", "@timestamp": "2026-12-03T12:00:00Z"}
    msg = AsyncMock(spec=Msg)
    msg.data = json.dumps(data).encode()
    mock_lock.acquire.return_value = True
    mock_dispatcher.nautobot_change_dispatch = AsyncMock()

    with (
        patch("nv_config_manager.render.pull_consumer.clear_queued", new_callable=AsyncMock),
        patch(
            "nv_config_manager.render.pull_consumer.superseded_by_newer_request",
            AsyncMock(return_value=superseded),
        ) as order,
    ):
        await consumer.message_handler(msg)

    mock_lock.acquire.assert_awaited_once()
    order.assert_awaited_once_with("test-device", "2026-12-03T12:00:00Z")
    mock_dispatcher.nautobot_change_dispatch.assert_awaited_once_with(data, superseded=superseded)
    msg.ack.assert_awaited_once()
