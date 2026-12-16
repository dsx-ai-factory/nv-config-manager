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
"""Tests for provider-backed render event utility functions."""

import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nv_config_manager.dcim import RenderDeviceStatus
from nv_config_manager.render.events import queue_claims
from nv_config_manager.render.events.queue_claims import (
    _IN_FLIGHT_SCRIPT,
    _RELEASE_SCRIPT,
    _STATE_SCRIPT,
    QueueClaimPendingError,
    QueueState,
)
from nv_config_manager.render.events.util import (
    NEWEST_REQUEST_TTL_SECONDS,
    PUBLISHED_RECORD_TTL_SECONDS,
    DeviceNotEnabledError,
    EnqueueResult,
    _process_single_device_enqueue,
    claim_queued,
    clear_queued,
    is_queued,
    queue_render,
    queue_render_batch,
    should_run,
    superseded_by_newer_request,
)


@pytest.fixture
def mock_dcim_client():
    """Provide the selected DCIM client through its public lifecycle seam."""
    client = AsyncMock()
    client.get_render_device_status.return_value = None

    @asynccontextmanager
    async def session():
        yield client

    with patch("nv_config_manager.render.events.util.dcim_client_session", session):
        yield client


@pytest.fixture
def mock_nats_connection():
    """Mock a newly-created NATS connection and JetStream publisher."""
    with patch("nv_config_manager.render.events.util.nats_connection") as mock:
        connection = AsyncMock()
        jetstream = MagicMock()
        jetstream.publish = AsyncMock()
        connection.jetstream = MagicMock(return_value=jetstream)
        connection.is_closed = False
        mock.return_value = connection
        yield connection


@pytest.mark.asyncio
async def test_should_run_checks_provider_render_status(mock_dcim_client, custom_ini):
    """Render eligibility is provider-neutral and respects environment scope."""
    custom_ini("""
[aggregate]
is_aggregate_environment=false
""")
    mock_dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )

    assert await should_run("test-device", mock_dcim_client) is True
    mock_dcim_client.get_render_device_status.assert_awaited_once_with("test-device")


@pytest.mark.asyncio
async def test_should_run_rejects_disabled_or_missing_device(mock_dcim_client):
    """Missing and disabled managed-device states do not queue a render."""
    assert await should_run("test-device", mock_dcim_client) is False
    mock_dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=False, is_aggregate_managed=False
    )
    assert await should_run("test-device", mock_dcim_client) is False


@pytest.mark.asyncio
async def test_should_run_rejects_aggregate_scope_mismatch(mock_dcim_client, custom_ini):
    """Aggregate scoping remains a consumer policy over normalized status."""
    custom_ini("""
[aggregate]
is_aggregate_environment=true
""")
    mock_dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )

    assert await should_run("test-device", mock_dcim_client) is False


@pytest.mark.asyncio
async def test_queue_render_uses_provider_status_before_publishing(
    mock_dcim_client, mock_nats_connection, custom_ini
):
    """A normalized enabled status permits a JetStream render event."""
    custom_ini("""
[aggregate]
is_aggregate_environment=false

[nats]
""")
    mock_dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )
    with patch("nv_config_manager.render.events.util._get_queue_redis_client") as redis_getter:
        redis_getter.return_value = _enqueue_redis(claimed=True)

        await queue_render("test-device", "message", "user", "2024-01-16T21:46:05Z")

    mock_nats_connection.jetstream.return_value.publish.assert_awaited_once()
    mock_dcim_client.get_render_device_status.assert_awaited_once_with("test-device")


@pytest.mark.asyncio
async def test_queue_render_reports_disabled_device(mock_dcim_client, mock_nats_connection):
    """A disabled provider status does not publish a render event."""
    mock_dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=False, is_aggregate_managed=False
    )
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        with pytest.raises(DeviceNotEnabledError, match="not enabled for configuration renders"):
            await queue_render("test-device", "message", "user", "2024-01-16T21:46:05Z")

    mock_nats_connection.jetstream.return_value.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_queue_render_clears_queued_flag_when_publish_fails(
    mock_dcim_client, mock_nats_connection, custom_ini
):
    """A failed publish clears the temporary queue marker."""
    custom_ini("""
[aggregate]
is_aggregate_environment=false

[nats]
""")
    mock_dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )
    mock_nats_connection.jetstream.return_value.publish.side_effect = RuntimeError("NATS error")
    with patch("nv_config_manager.render.events.util._get_queue_redis_client") as redis_getter:
        redis = _enqueue_redis(claimed=True)
        redis_getter.return_value = redis

        with pytest.raises(Exception, match="NATS error"):
            await queue_render("test-device", "message", "user", "2024-01-16T21:46:05Z")

    assert any(c.args[0] == _RELEASE_SCRIPT for c in redis.redis.eval.await_args_list)


@pytest.mark.asyncio
async def test_redis_deduplication_functions():
    """Only a confirmed claim is a successful duplicate; local wrappers share a client."""
    redis = _enqueue_redis(claimed=True)
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        assert await claim_queued("device", token="owner") is True
        await clear_queued("device", token="owner")
    assert redis.redis.eval.await_args_list[0].args == (
        _STATE_SCRIPT,
        2,
        "device_queued",
        "device_queue_claim",
        "owner",
        60,
    )
    assert redis.redis.eval.await_args_list[1].args == (
        _RELEASE_SCRIPT,
        2,
        "device_queued",
        "device_queue_claim",
        "owner",
    )


@pytest.mark.asyncio
async def test_claim_queued_always_claims_without_redis():
    """Local environments have no Redis, so every request is published."""
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        assert await claim_queued("device", token="owner") is True


def _enqueue_redis(claimed: bool, queued: bool = False) -> MagicMock:
    redis = MagicMock()

    def respond(script: str, _numkeys: int, _legacy: str, _claim: str, *args: object) -> int:
        if script == _STATE_SCRIPT:
            if args[0]:
                return QueueState.CLAIMED if claimed else QueueState.CONFIRMED
            return QueueState.CONFIRMED if queued else QueueState.AVAILABLE
        return 1

    redis.redis.eval = AsyncMock(side_effect=respond)
    return redis


def _jetstream() -> MagicMock:
    jetstream = MagicMock()
    jetstream.publish = AsyncMock()
    return jetstream


def _enable_device(dcim_client: AsyncMock) -> None:
    dcim_client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )


@pytest.mark.asyncio
async def test_enqueue_skips_known_duplicate_before_dcim_lookup(mock_dcim_client, custom_ini):
    """A device that is already queued is skipped without a DCIM status lookup."""
    custom_ini("[nats]\n")
    _enable_device(mock_dcim_client)
    redis = _enqueue_redis(claimed=True, queued=True)
    jetstream = _jetstream()

    result = await _process_single_device_enqueue(
        "device", "msg", "user", "ts", jetstream, MagicMock(), redis, mock_dcim_client
    )

    assert result is EnqueueResult.ALREADY_QUEUED
    assert redis.redis.eval.await_args_list[0].args[0] == _STATE_SCRIPT
    mock_dcim_client.get_render_device_status.assert_not_awaited()
    assert not any(
        c.args[0] == _STATE_SCRIPT and c.args[-2] for c in redis.redis.eval.await_args_list
    )
    jetstream.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_is_queued_is_false_without_redis():
    """Local environments have no Redis, so nothing is ever considered queued."""
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        assert await is_queued("device") is False


@pytest.mark.asyncio
async def test_enqueue_skips_device_already_queued(mock_dcim_client, custom_ini):
    """A producer that loses the claim to a concurrent one does not publish again."""
    custom_ini("[nats]\n")
    _enable_device(mock_dcim_client)
    redis = _enqueue_redis(claimed=False)
    jetstream = _jetstream()

    result = await _process_single_device_enqueue(
        "device", "msg", "user", "ts", jetstream, MagicMock(), redis, mock_dcim_client
    )

    assert result is EnqueueResult.ALREADY_QUEUED
    jetstream.publish.assert_not_awaited()
    assert not any(c.args[0] == _RELEASE_SCRIPT for c in redis.redis.eval.await_args_list)


@pytest.mark.asyncio
async def test_enqueue_does_not_claim_disabled_device(mock_dcim_client, custom_ini):
    """A disabled device never takes the flag, so it cannot suppress a concurrent request."""
    custom_ini("[nats]\n")
    redis = _enqueue_redis(claimed=True)
    jetstream = _jetstream()

    result = await _process_single_device_enqueue(
        "device", "msg", "user", "ts", jetstream, MagicMock(), redis, mock_dcim_client
    )

    assert isinstance(result, dict)
    assert "not enabled" in result["error"]
    jetstream.publish.assert_not_awaited()
    assert not any(
        c.args[0] == _STATE_SCRIPT and c.args[-2] for c in redis.redis.eval.await_args_list
    )
    assert not any(c.args[0] == _RELEASE_SCRIPT for c in redis.redis.eval.await_args_list)


@pytest.mark.asyncio
async def test_enqueue_failure_keeps_another_producers_flag(mock_dcim_client, custom_ini):
    """An error before this producer claimed the device leaves the existing flag alone."""
    custom_ini("[nats]\n")
    _enable_device(mock_dcim_client)
    redis = _enqueue_redis(claimed=True)
    redis.redis.eval.side_effect = [QueueState.AVAILABLE, ConnectionError("redis down")]

    result = await _process_single_device_enqueue(
        "device", "msg", "user", "ts", _jetstream(), MagicMock(), redis, mock_dcim_client
    )

    assert isinstance(result, dict)
    assert not any(c.args[0] == _RELEASE_SCRIPT for c in redis.redis.eval.await_args_list)


@pytest.mark.asyncio
async def test_queue_render_does_not_report_skipped_duplicate_as_published(
    mock_dcim_client, mock_nats_connection, custom_ini
):
    """The publish log line only appears when a message was actually published."""
    custom_ini("[nats]\n")
    _enable_device(mock_dcim_client)
    logger = MagicMock()
    with (
        patch(
            "nv_config_manager.render.events.util._get_queue_redis_client",
            return_value=_enqueue_redis(claimed=False),
        ),
        patch("nv_config_manager.render.events.util.get_logger", return_value=logger),
    ):
        await queue_render("device", "message", "user", "2024-01-16T21:46:05Z")

    mock_nats_connection.jetstream.return_value.publish.assert_not_awaited()
    published = [c for c in logger.info.call_args_list if "Published" in c.args[0]]
    assert published == []


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_batch_uses_precomputed_eligibility_without_status_lookups(
    mock_dcim_client: AsyncMock,
    mock_nats_connection: AsyncMock,
    custom_ini: Callable[[str], None],
    enabled: bool,
) -> None:
    """An empty snapshot denies all; a populated one permits only its members."""
    custom_ini("[nats]\n")
    mock_dcim_client.get_render_device_status.side_effect = AssertionError("Unexpected DCIM lookup")
    eligible = frozenset({"device"}) if enabled else frozenset()
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        queued, failures = await queue_render_batch(
            ["device"],
            "message",
            "user",
            "timestamp",
            dcim_client=mock_dcim_client,
            eligible_device_ids=eligible,
        )

    assert queued == int(enabled)
    assert len(failures) == int(not enabled)
    assert mock_nats_connection.jetstream.return_value.publish.await_count == int(enabled)
    mock_dcim_client.get_render_device_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_without_snapshot_keeps_per_device_checks(
    mock_dcim_client: AsyncMock, mock_nats_connection: AsyncMock, custom_ini: Callable[[str], None]
) -> None:
    """Manual batch requests keep eligibility validation through the existing SDK."""
    custom_ini("[aggregate]\nis_aggregate_environment=false\n[nats]\n")
    _enable_device(mock_dcim_client)
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        queued, failures = await queue_render_batch(
            ["device"], "message", "user", "timestamp", dcim_client=mock_dcim_client
        )

    assert (queued, failures) == (1, [])
    mock_dcim_client.get_render_device_status.assert_awaited_once_with("device")


@pytest.mark.asyncio
async def test_prechecked_batch_reports_partial_publish_failure(
    mock_dcim_client: AsyncMock, mock_nats_connection: AsyncMock, custom_ini: Callable[[str], None]
) -> None:
    """A failed publication keeps the device identity and clears its queued flag."""
    custom_ini("[nats]\n")
    redis = _enqueue_redis(claimed=True)
    jetstream = mock_nats_connection.jetstream.return_value
    jetstream.publish.side_effect = [None, ConnectionError("NATS unavailable")]
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        queued, failures = await queue_render_batch(
            ["a", "b"],
            "message",
            "user",
            "timestamp",
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"a", "b"}),
        )

    assert queued == 1
    assert failures == [{"device_uuid": "b", "error": "NATS unavailable"}]
    assert any(
        c.args[0] == _RELEASE_SCRIPT and c.args[2] == "b_queued"
        for c in redis.redis.eval.await_args_list
    )
    mock_dcim_client.get_render_device_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_keeps_device_identity_when_cleanup_also_fails(
    mock_dcim_client: AsyncMock, mock_nats_connection: AsyncMock, custom_ini: Callable[[str], None]
) -> None:
    """Unexpected task exceptions still identify which request needs redelivery."""
    custom_ini("[nats]\n")
    redis = _enqueue_redis(claimed=True)
    original_eval = redis.redis.eval.side_effect

    def fail_cleanup(script: str, *args: object) -> object:
        if script == _RELEASE_SCRIPT:
            raise ConnectionError("Redis unavailable")
        return original_eval(script, *args)

    redis.redis.eval.side_effect = fail_cleanup
    mock_nats_connection.jetstream.return_value.publish.side_effect = ConnectionError("NATS down")
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        queued, failures = await queue_render_batch(
            ["device"],
            "message",
            "user",
            "timestamp",
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"device"}),
        )

    assert queued == 0
    assert failures == [
        {
            "device_uuid": "device",
            "error": "NATS down; queued-claim cleanup also failed: Redis unavailable",
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("publish_fails", [False, True])
async def test_duplicate_batch_ids_share_one_enqueue_result(
    mock_dcim_client: AsyncMock,
    mock_nats_connection: AsyncMock,
    custom_ini: Callable[[str], None],
    publish_fails: bool,
) -> None:
    custom_ini("[nats]\n")
    publish = mock_nats_connection.jetstream.return_value.publish
    if publish_fails:
        publish.side_effect = ConnectionError("NATS down")
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        count, failures = await queue_render_batch(
            ["a", "a"],
            "change",
            "test",
            "ts",
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"a"}),
        )
    publish.assert_awaited_once()
    assert count == (0 if publish_fails else 2)
    assert failures == ([{"device_uuid": "a", "error": "NATS down"}] * 2 if publish_fails else [])


def _settling_redis(states: list[QueueState], in_flight: list[int]) -> MagicMock:
    """Answer the state script and the in-flight check from scripted sequences."""
    redis = MagicMock()
    remaining_states, remaining_in_flight = list(states), list(in_flight)

    def respond(script: str, *_args: object) -> int:
        if script == _STATE_SCRIPT:
            return remaining_states.pop(0)
        if script == _IN_FLIGHT_SCRIPT:
            return remaining_in_flight.pop(0)
        return 1

    redis.redis.eval = AsyncMock(side_effect=respond)
    return redis


@pytest.fixture
def short_in_flight_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_POLL_SECONDS", 0.001)


@pytest.mark.asyncio
async def test_is_queued_waits_for_an_in_flight_publish_to_confirm(
    short_in_flight_grace: None,
) -> None:
    """A producer that overlaps another's publish dedupes once that publish confirms."""
    redis = _settling_redis(
        [QueueState.UNCERTAIN, QueueState.UNCERTAIN, QueueState.CONFIRMED], [1, 1]
    )

    assert await is_queued("device", redis) is True


@pytest.mark.asyncio
async def test_claim_waits_for_an_in_flight_publish_that_is_released(
    short_in_flight_grace: None,
) -> None:
    """A failed publish releases its claim, and the waiting producer claims the device."""
    redis = _settling_redis([QueueState.UNCERTAIN, QueueState.CLAIMED], [1])

    assert await claim_queued("device", redis, token="token") is True


@pytest.mark.asyncio
async def test_uncertain_claim_that_cannot_confirm_fails_without_waiting() -> None:
    """Legacy-only, malformed, and old pending claims are not waited for."""
    redis = _settling_redis([QueueState.UNCERTAIN, QueueState.UNCERTAIN], [0])

    with (
        patch("nv_config_manager.render.events.util.asyncio.sleep", AsyncMock()) as sleep,
        pytest.raises(QueueClaimPendingError),
    ):
        await is_queued("device", redis)
    sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_in_flight_wait_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """A claim that stays in flight past the grace period is uncertain."""
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_GRACE_SECONDS", 0.02)
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_POLL_SECONDS", 0.005)
    redis = MagicMock()
    redis.redis.eval = AsyncMock(
        side_effect=lambda script, *_: QueueState.UNCERTAIN if script == _STATE_SCRIPT else 1
    )

    with pytest.raises(QueueClaimPendingError):
        await claim_queued("device", redis, token="token")
    assert redis.redis.eval.await_count > 2


def _record_redis(recorded: set[bytes], claimed: bool = True) -> MagicMock:
    """Add the per-event record commands to the enqueue Redis double."""
    redis = _enqueue_redis(claimed=claimed)
    redis.redis.smembers = AsyncMock(return_value=recorded)
    redis.pipe = MagicMock()
    redis.pipe.execute = AsyncMock()
    redis.redis.pipeline.return_value.__aenter__.return_value = redis.pipe
    redis.close = AsyncMock()
    return redis


def _published(connection: MagicMock) -> list[str]:
    publish = connection.jetstream.return_value.publish
    return [json.loads(call.kwargs["payload"])["device_id"] for call in publish.await_args_list]


@pytest.mark.asyncio
async def test_redelivered_event_skips_devices_it_already_queued(
    mock_dcim_client: AsyncMock, mock_nats_connection: AsyncMock, custom_ini: Callable[[str], None]
) -> None:
    """A redelivery after a partial failure queues only the devices still missing."""
    custom_ini("[nats]\n")
    redis = _record_redis({b"a", b"b"})
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        queued, failures = await queue_render_batch(
            ["a", "b", "c"],
            "message",
            "user",
            "timestamp",
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"a", "b", "c"}),
            event_key="event",
        )

    assert (queued, failures) == (3, [])
    assert _published(mock_nats_connection) == ["c"]
    redis.redis.smembers.assert_awaited_once_with("render_event_published:event")
    redis.redis.pipeline.assert_called_once_with(transaction=True)
    redis.pipe.sadd.assert_called_once_with("render_event_published:event", "c")
    redis.pipe.expire.assert_called_once_with(
        "render_event_published:event", PUBLISHED_RECORD_TTL_SECONDS
    )


@pytest.mark.asyncio
async def test_event_record_keeps_queued_devices_and_leaves_out_failures(
    mock_dcim_client: AsyncMock, mock_nats_connection: AsyncMock, custom_ini: Callable[[str], None]
) -> None:
    """Published and confirmed-duplicate devices are recorded; a failed device is not."""
    custom_ini("[nats]\n")
    redis = _record_redis(set())
    state = redis.redis.eval.side_effect

    def respond(script: str, numkeys: int, legacy: str, *args: object) -> object:
        # "dup" already has a confirmed render pending from another event.
        if script == _STATE_SCRIPT and legacy == "dup_queued":
            return QueueState.CONFIRMED
        return state(script, numkeys, legacy, *args)

    redis.redis.eval.side_effect = respond
    jetstream = mock_nats_connection.jetstream.return_value
    jetstream.publish.side_effect = [None, ConnectionError("NATS unavailable")]
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        queued, failures = await queue_render_batch(
            ["ok", "dup", "bad"],
            "message",
            "user",
            "timestamp",
            max_concurrency=1,
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"ok", "dup", "bad"}),
            event_key="event",
        )

    assert queued == 2
    assert failures == [{"device_uuid": "bad", "error": "NATS unavailable"}]
    redis.pipe.sadd.assert_called_once_with("render_event_published:event", "ok", "dup")


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["read", "write"])
async def test_event_record_failure_queues_devices_rather_than_dropping_them(
    broken: str,
    mock_dcim_client: AsyncMock,
    mock_nats_connection: AsyncMock,
    custom_ini: Callable[[str], None],
) -> None:
    """Losing the record repeats renders; it never fails or shrinks the batch."""
    custom_ini("[nats]\n")
    redis = _record_redis({b"a"})
    if broken == "read":
        redis.redis.smembers.side_effect = ConnectionError("Redis down")
    else:
        redis.pipe.execute.side_effect = ConnectionError("Redis down")
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        queued, failures = await queue_render_batch(
            ["a", "b"],
            "message",
            "user",
            "timestamp",
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"a", "b"}),
            event_key="event",
        )

    assert (queued, failures) == (2, [])
    assert _published(mock_nats_connection) == (["a", "b"] if broken == "read" else ["b"])


@pytest.mark.asyncio
async def test_batch_without_an_event_key_keeps_no_record(
    mock_dcim_client: AsyncMock, mock_nats_connection: AsyncMock, custom_ini: Callable[[str], None]
) -> None:
    """Manual batches have no event to redeliver, so nothing is read or recorded."""
    custom_ini("[nats]\n")
    redis = _record_redis({b"a"})
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        queued, failures = await queue_render_batch(
            ["a"],
            "message",
            "user",
            "timestamp",
            dcim_client=mock_dcim_client,
            eligible_device_ids=frozenset({"a"}),
        )

    assert (queued, failures) == (1, [])
    assert _published(mock_nats_connection) == ["a"]
    redis.redis.smembers.assert_not_awaited()
    redis.redis.pipeline.assert_not_called()


@pytest.mark.asyncio
async def test_claim_that_settles_between_reads_is_judged_afresh() -> None:
    """A publish confirming right after the state read is a duplicate, not a failure."""
    redis = _settling_redis([QueueState.UNCERTAIN, QueueState.CONFIRMED], [0])

    assert await is_queued("device", redis) is True


def _order_redis(newest: bytes | None) -> MagicMock:
    redis = MagicMock()
    redis.redis.get = AsyncMock(return_value=newest)
    redis.redis.set = AsyncMock()
    return redis


OLDER, NEWER = "2026-12-03T12:00:00Z", "2026-12-03T12:00:05+00:00"
OLDER_SECONDS, NEWER_SECONDS = 1796299200.0, 1796299205.0


@pytest.mark.asyncio
@pytest.mark.parametrize("newest", [None, repr(OLDER_SECONDS).encode(), b"not-a-number"])
async def test_newest_request_for_a_device_is_recorded(newest: bytes | None) -> None:
    """The first, a later, and an equal-or-unreadable-predecessor request all count as newest."""
    redis = _order_redis(newest)

    assert await superseded_by_newer_request("device", NEWER, redis) is False
    redis.redis.get.assert_awaited_once_with("device_newest_render_request")
    redis.redis.set.assert_awaited_once_with(
        "device_newest_render_request", repr(NEWER_SECONDS), ex=NEWEST_REQUEST_TTL_SECONDS
    )


@pytest.mark.asyncio
async def test_request_older_than_one_already_started_is_superseded() -> None:
    """A redelivered request that a newer one overtook does not replace the newer time."""
    redis = _order_redis(repr(NEWER_SECONDS).encode())

    assert await superseded_by_newer_request("device", OLDER, redis) is True
    redis.redis.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_redelivery_of_the_newest_request_is_not_superseded() -> None:
    """A retry of the same request compares equal to itself."""
    redis = _order_redis(repr(NEWER_SECONDS).encode())

    assert await superseded_by_newer_request("device", NEWER, redis) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", [None, 7, "yesterday", "2026-12-03T12:00:00"])
async def test_request_without_a_usable_time_is_treated_as_newest(timestamp: object) -> None:
    """Missing, malformed, and zone-less times cannot be ordered, so nothing is compared."""
    redis = _order_redis(repr(NEWER_SECONDS).encode())

    assert await superseded_by_newer_request("device", timestamp, redis) is False
    redis.redis.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_request_order_failure_never_fails_the_render() -> None:
    """Attribution is not worth a retry: a Redis failure treats the request as newest."""
    redis = _order_redis(None)
    redis.redis.get.side_effect = ConnectionError("Redis down")
    redis.close = AsyncMock()
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis):
        assert await superseded_by_newer_request("device", NEWER) is False
    redis.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_request_order_is_skipped_without_redis() -> None:
    with patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=None):
        assert await superseded_by_newer_request("device", NEWER) is False
