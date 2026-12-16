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
"""Exercise real Redis Lua transitions and the parent-event recovery path.

Uses a disposable Redis container. Set QUEUE_REDIS_TEST=1 to require Docker
instead of skipping when the Docker daemon is unavailable.
"""

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, suppress
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from nats.aio.msg import Msg
from testcontainers.redis import RedisContainer

from nv_config_manager.common.client.redis import RedisClient
from nv_config_manager.dcim import (
    DCIMChangeEvent,
    DCIMRenderEventRegistry,
    RenderDeviceStatus,
    RenderEventRequest,
)
from nv_config_manager.render.dispatch import EventDispatcher
from nv_config_manager.render.events import queue_claims, util
from nv_config_manager.render.events.queue_claims import (
    QueueClaimPendingError,
    QueueState,
    claim_in_flight,
    confirm_queue_claim,
    queue_keys,
    queue_state,
    release_queue_claim,
)
from nv_config_manager.render.pull_consumer import PullDCIMConsumer

pytestmark = pytest.mark.timeout(120)

Backend = tuple[RedisClient, str]


@pytest.fixture(scope="module")
def redis_endpoint() -> Iterator[tuple[str, int]]:
    """Run the scripts on Redis itself; never connect to a shared database."""
    container: RedisContainer | None = None
    try:
        # Constructing the container already queries the Docker daemon.
        container = RedisContainer("redis:7-alpine")
        container.start()
    except Exception as exc:
        # start() launches the container before waiting for Redis to answer.
        if container is not None:
            with suppress(Exception):
                container.stop()
        if os.getenv("QUEUE_REDIS_TEST") or os.getenv("CI"):
            raise
        pytest.skip(f"Docker Redis unavailable: {exc}")
    try:
        yield container.get_container_host_ip(), int(container.get_exposed_port(6379))
    finally:
        container.stop()


@pytest.fixture(autouse=True)
def short_in_flight_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep cases that expect an unsettled claim from waiting out a real publish timeout."""
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_GRACE_SECONDS", 0.3)
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_POLL_SECONDS", 0.01)


@pytest.fixture
async def backend(
    redis_endpoint: tuple[str, int], custom_ini: Callable[[str], None]
) -> AsyncIterator[Backend]:
    """Give each case unique keys, a fresh async connection, and local config."""
    custom_ini("[nats]\n")
    client = RedisClient(host=redis_endpoint[0], port=redis_endpoint[1])
    device = f"queue-claim-test-{uuid4().hex}"
    try:
        yield client, device
    finally:
        try:
            await client.redis.delete(*queue_keys(device))
        finally:
            await client.close()


async def enqueue(
    client: RedisClient, device: str, publish: AsyncMock
) -> util.EnqueueResult | dict[str, str]:
    """Use real enqueue logic and Redis, with only NATS publication substituted."""
    jetstream = MagicMock()
    jetstream.publish = publish
    return await util._process_single_device_enqueue(
        device,
        "change",
        "test",
        "2026-12-04T00:00:00Z",
        jetstream,
        MagicMock(),
        client,
        AsyncMock(),
        frozenset({device}),
    )


@pytest.mark.asyncio
async def test_confirmed_claim_deduplicates_without_renewing_ttl(backend: Backend) -> None:
    client, device = backend
    token = uuid4().hex
    legacy, claim = queue_keys(device)
    assert await util.claim_queued(device, client, token=token)
    assert await client.redis.get(legacy) == b"1"
    assert await client.redis.get(claim) == f"pending:{token}".encode()
    for key in (legacy, claim):
        assert 0 < await client.redis.pttl(key) <= 60000
        await client.redis.pexpire(key, 500)
    await confirm_queue_claim(client, device, token)
    assert await client.redis.get(legacy) == b"1"
    assert await client.redis.get(claim) == f"confirmed:{token}".encode()
    assert await util.is_queued(device, client)
    assert not await util.claim_queued(device, client, token=uuid4().hex)
    for key in (legacy, claim):
        assert 0 < await client.redis.pttl(key) <= 500
    await util.clear_queued(device, client, token=token)
    assert await client.redis.mget(legacy, claim) == [None, None]


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", ["legacy", "pending", "pending_only", "unknown", "unknown_only"])
async def test_uncertain_claims_never_become_successful_duplicates(
    backend: Backend, shape: str
) -> None:
    client, device = backend
    legacy, claim = queue_keys(device)
    if not shape.endswith("_only"):
        await client.redis.set(legacy, 1, px=500)
    if shape != "legacy":
        value = f"pending:{uuid4().hex}" if shape.startswith("pending") else "future:format"
        await client.redis.set(claim, value, px=500)
    before = await client.redis.mget(legacy, claim)
    with pytest.raises(QueueClaimPendingError):
        await util.is_queued(device, client)
    with pytest.raises(QueueClaimPendingError):
        await util.claim_queued(device, client, token=uuid4().hex)
    assert await client.redis.mget(legacy, claim) == before
    publish = AsyncMock()
    result = await enqueue(client, device, publish)
    assert isinstance(result, dict) and "uncertain" in result["error"]
    publish.assert_not_awaited()
    for key, value in zip((legacy, claim), before, strict=True):
        if value is not None:
            assert 0 < await client.redis.pttl(key) <= 500


@pytest.mark.asyncio
async def test_old_consumer_clear_allows_followup_without_stale_owner_cleanup(
    backend: Backend,
) -> None:
    client, device = backend
    legacy, claim = queue_keys(device)
    old, new = uuid4().hex, uuid4().hex
    assert await util.claim_queued(device, client, token=old)
    await confirm_queue_claim(client, device, old)
    # An old consumer only removes the legacy key after acquiring its lock.
    await client.redis.delete(legacy)
    assert not await util.is_queued(device, client)
    assert await util.claim_queued(device, client, token=new)
    await confirm_queue_claim(client, device, old)
    await util.clear_queued(device, client, token=old)
    assert await client.redis.get(legacy) == b"1"
    await util.clear_queued(device, client)  # delayed legacy message
    assert await client.redis.get(legacy) is None
    assert await client.redis.get(claim) == f"pending:{new}".encode()
    await confirm_queue_claim(client, device, new)
    await util.clear_queued(device, client, token=new)
    assert await client.redis.mget(legacy, claim) == [None, None]


@pytest.mark.asyncio
async def test_old_consumer_clear_during_pending_does_not_allow_early_reclaim(
    backend: Backend,
) -> None:
    client, device = backend
    legacy, claim = queue_keys(device)
    token = uuid4().hex
    assert await util.claim_queued(device, client, token=token)
    await client.redis.delete(legacy)
    with pytest.raises(QueueClaimPendingError):
        await util.claim_queued(device, client, token=uuid4().hex)
    # The successful NATS acknowledgment proves publication; do not recreate keys.
    await confirm_queue_claim(client, device, token)
    assert await client.redis.mget(legacy, claim) == [None, None]


@pytest.mark.asyncio
async def test_legacy_message_clears_only_legacy_only_flag(backend: Backend) -> None:
    client, device = backend
    legacy, claim = queue_keys(device)
    await client.redis.set(legacy, 1, ex=60)
    await util.clear_queued(device, client)
    assert not await client.redis.exists(legacy)
    token = uuid4().hex
    assert await util.claim_queued(device, client, token=token)
    for malformed in ("", 7, {}):
        await release_queue_claim(client, device, malformed)
    assert await client.redis.get(claim) == f"pending:{token}".encode()


@pytest.mark.asyncio
async def test_confirmation_failure_keeps_acknowledged_publication_successful(
    backend: Backend,
) -> None:
    client, device = backend
    publish = AsyncMock()
    with patch.object(util, "confirm_queue_claim", side_effect=ConnectionError("Redis down")):
        assert await enqueue(client, device, publish) is util.EnqueueResult.PUBLISHED
    token = json.loads(publish.await_args.kwargs["payload"])["queue_claim_token"]
    assert await client.redis.get(queue_keys(device)[1]) == f"pending:{token}".encode()
    with pytest.raises(QueueClaimPendingError):
        await util.is_queued(device, client)
    await util.clear_queued(device, client, token=token)
    assert await client.redis.mget(*queue_keys(device)) == [None, None]


@pytest.mark.asyncio
async def test_consumer_can_clear_pending_claim_before_publish_returns(backend: Backend) -> None:
    client, device = backend

    async def fast_consumer(**kwargs: Any) -> None:
        token = json.loads(kwargs["payload"])["queue_claim_token"]
        await util.clear_queued(device, client, token=token)

    assert (
        await enqueue(client, device, AsyncMock(side_effect=fast_consumer))
        is util.EnqueueResult.PUBLISHED
    )
    assert await client.redis.mget(*queue_keys(device)) == [None, None]


@pytest.mark.asyncio
async def test_lost_claim_reply_leaves_a_retryable_pending_claim(backend: Backend) -> None:
    client, device = backend
    actual_state = util.queue_state

    async def lose_claim_reply(
        redis_client: RedisClient, device_id: str, token: str = ""
    ) -> QueueState:
        state = await actual_state(redis_client, device_id, token)
        if state is QueueState.CLAIMED:
            raise ConnectionError("claim reply lost")
        return state

    publish = AsyncMock()
    with patch.object(util, "queue_state", side_effect=lose_claim_reply):
        assert isinstance(await enqueue(client, device, publish), dict)
    publish.assert_not_awaited()
    with pytest.raises(QueueClaimPendingError):
        await util.is_queued(device, client)


@pytest.mark.asyncio
async def test_concurrent_producers_only_one_claims_before_confirmation(backend: Backend) -> None:
    client, device = backend
    tokens = [uuid4().hex for _ in range(12)]
    states = await asyncio.gather(*(queue_state(client, device, token) for token in tokens))
    assert states.count(QueueState.CLAIMED) == 1
    assert states.count(QueueState.UNCERTAIN) == 11
    owner = tokens[states.index(QueueState.CLAIMED)]
    await confirm_queue_claim(client, device, owner)
    assert await queue_state(client, device, uuid4().hex) is QueueState.CONFIRMED


class SyntheticProvider:
    """Register the affected device through the public provider seam."""

    def __init__(self, device: str) -> None:
        self.device = device

    def register_render_event_handlers(self, registry: DCIMRenderEventRegistry) -> None:
        registry.register_render_event_handler(
            "synthetic.device",
            AsyncMock(
                return_value=(RenderEventRequest(device_id=self.device, commit_message="change"),)
            ),
        )


@pytest.mark.asyncio
async def test_failed_publish_and_cleanup_nak_until_expiry_then_publish_and_ack(
    backend: Backend, redis_endpoint: tuple[str, int], custom_ini: Callable[[str], None]
) -> None:
    """Regression: a leftover flag cannot turn failed publication into an ACK."""
    client, device = backend
    dcim = AsyncMock()
    dcim.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )
    custom_ini("[nats]\n[aggregate]\nis_aggregate_environment=false\n")
    event = DCIMChangeEvent(
        provider="synthetic",
        operation="update",
        object_type="synthetic.device",
        object_id=device,
        timestamp="2026-12-04T00:00:00Z",
        actor="test",
        record={"id": device},
    )
    dispatcher = EventDispatcher(SyntheticProvider(device))

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncMock]:
        yield dcim

    connection = MagicMock(is_closed=False)
    publish = AsyncMock(side_effect=ConnectionError("NATS down"))
    connection.jetstream.return_value.publish = publish
    with (
        patch("nv_config_manager.render.dispatch.dcim_client_session", session),
        patch.object(util, "NATSConnectionManager") as manager,
        patch.object(util, "_get_queue_redis_client", return_value=client),
        patch.object(util, "_close_queue_redis_client", AsyncMock()),
        patch("nv_config_manager.render.pull_consumer.EventDispatcher", return_value=dispatcher),
        patch("nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=event),
    ):
        manager.return_value.get_connection.return_value = connection
        consumer = PullDCIMConsumer()
        consumer.max_deliver = 20
        msg = AsyncMock(spec=Msg)
        msg.data = b"{}"
        msg.metadata = MagicMock(num_delivered=1)
        with patch.object(util, "release_queue_claim", side_effect=ConnectionError("cleanup down")):
            await consumer.message_handler(msg)
        msg.ack.assert_not_awaited()
        assert msg.nak.await_count == 1
        publish.assert_awaited_once()

        # A fresh Redis client models redelivery to another consumer process.
        other = RedisClient(host=redis_endpoint[0], port=redis_endpoint[1])
        try:
            with patch.object(util, "_get_queue_redis_client", return_value=other):
                publish.side_effect = None
                msg.metadata.num_delivered = 2
                await consumer.message_handler(msg)
                msg.ack.assert_not_awaited()
                assert msg.nak.await_count == 2
                publish.assert_awaited_once()
                for key in queue_keys(device):
                    await other.redis.pexpire(key, 15)
                await asyncio.sleep(0.04)
                msg.metadata.num_delivered = 3
                await consumer.message_handler(msg)
                msg.ack.assert_awaited_once()
                assert publish.await_count == 2  # failed attempt, then successful publication
                msg.term.assert_not_awaited()
                # A confirmed duplicate remains suppressed on subsequent events.
                await consumer.message_handler(msg)
                assert publish.await_count == 2
        finally:
            await other.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("publish_fails", [False, True])
async def test_duplicate_batch_ids_publish_once_and_preserve_input_counts(
    backend: Backend, publish_fails: bool
) -> None:
    client, device = backend
    connection = MagicMock(is_closed=False)
    publish = AsyncMock(side_effect=ConnectionError("NATS down") if publish_fails else None)
    connection.jetstream.return_value.publish = publish
    with (
        patch.object(util, "NATSConnectionManager") as manager,
        patch.object(util, "_get_queue_redis_client", return_value=client),
        patch.object(util, "_close_queue_redis_client", AsyncMock()),
    ):
        manager.return_value.get_connection.return_value = connection
        count, failures = await util.queue_render_batch(
            [device, device],
            "change",
            "test",
            "ts",
            dcim_client=AsyncMock(),
            eligible_device_ids=frozenset({device}),
        )
    publish.assert_awaited_once()
    assert count == (0 if publish_fails else 2)
    assert failures == (
        [{"device_uuid": device, "error": "NATS down"}] * 2 if publish_fails else []
    )


@pytest.mark.asyncio
async def test_tokenless_consumer_retires_stale_confirmed_metadata(backend: Backend) -> None:
    client, device = backend
    legacy, claim = queue_keys(device)
    token = uuid4().hex
    assert await util.claim_queued(device, client, token=token)
    await confirm_queue_claim(client, device, token)
    # Old consumer consumes A and old producer publishes tokenless message M.
    await client.redis.delete(legacy)
    assert await client.redis.set(legacy, 1, nx=True, ex=60)
    # New consumer starts M: neither the old flag nor stale confirmed A may
    # continue suppressing changes that happen while M is rendering.
    await util.clear_queued(device, client)
    assert await client.redis.mget(legacy, claim) == [None, None]
    publish = AsyncMock()
    assert await enqueue(client, device, publish) is util.EnqueueResult.PUBLISHED
    publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_late_confirmation_after_tokenless_consumer_does_not_bless_recreated_flag(
    backend: Backend,
) -> None:
    client, device = backend
    legacy, claim = queue_keys(device)
    token = uuid4().hex
    assert await util.claim_queued(device, client, token=token)
    # A was published, an old consumer starts A, then an old producer queues M
    # before A's publisher has confirmed its companion claim.
    await client.redis.delete(legacy)
    assert await client.redis.set(legacy, 1, nx=True, ex=60)
    await util.clear_queued(device, client)  # new consumer starts tokenless M
    assert await client.redis.get(legacy) is None
    assert await client.redis.get(claim) == f"pending:{token}".encode()
    await confirm_queue_claim(client, device, token)
    assert await queue_state(client, device) is QueueState.AVAILABLE
    publish = AsyncMock()
    assert await enqueue(client, device, publish) is util.EnqueueResult.PUBLISHED
    publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_only_a_young_pending_claim_is_in_flight(
    backend: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, device = backend
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_GRACE_SECONDS", 5.0)
    legacy, claim = queue_keys(device)
    assert not await claim_in_flight(client, device)
    await client.redis.set(legacy, 1, ex=60)  # an old producer's flag cannot confirm
    assert not await claim_in_flight(client, device)
    await client.redis.delete(legacy)

    token = uuid4().hex
    assert await util.claim_queued(device, client, token=token)
    assert await claim_in_flight(client, device)
    # The claim's age is the part of its 60-second lifetime already spent.
    await client.redis.pexpire(claim, 60000 - 6000)
    assert not await claim_in_flight(client, device)

    await client.redis.pexpire(claim, 60000)
    await confirm_queue_claim(client, device, token)
    assert not await claim_in_flight(client, device)
    await client.redis.set(claim, "future:format", ex=60)
    assert not await claim_in_flight(client, device)


@pytest.mark.asyncio
@pytest.mark.parametrize("first_publish_fails", [False, True])
async def test_overlapping_producer_waits_for_the_in_flight_publish(
    backend: Backend, monkeypatch: pytest.MonkeyPatch, first_publish_fails: bool
) -> None:
    """A second producer neither fails its event nor trusts an unconfirmed claim."""
    client, device = backend
    monkeypatch.setattr(queue_claims, "IN_FLIGHT_GRACE_SECONDS", 5.0)
    first_can_finish = asyncio.Event()

    async def slow_publish(**_kwargs: Any) -> None:
        await first_can_finish.wait()
        if first_publish_fails:
            raise ConnectionError("NATS down")

    first = asyncio.create_task(enqueue(client, device, AsyncMock(side_effect=slow_publish)))
    while not await claim_in_flight(client, device):
        await asyncio.sleep(0.005)
    second_publish = AsyncMock()
    second = asyncio.create_task(enqueue(client, device, second_publish))
    await asyncio.sleep(0.05)
    assert not second.done()  # waiting, not failing
    first_can_finish.set()

    if first_publish_fails:
        assert isinstance(await first, dict)
        assert await second is util.EnqueueResult.PUBLISHED
        second_publish.assert_awaited_once()
    else:
        assert await first is util.EnqueueResult.PUBLISHED
        assert await second is util.EnqueueResult.ALREADY_QUEUED
        second_publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_redelivered_event_publishes_only_devices_it_has_not_queued(backend: Backend) -> None:
    """The event's record, not the short queued flag, keeps a redelivery from repeating renders."""
    client, device = backend
    other = f"{device}-other"
    event_key = uuid4().hex
    record = f"render_event_published:{event_key}"
    connection = MagicMock(is_closed=False)
    published: list[dict] = []
    fail = {other}

    async def publish(**kwargs: Any) -> None:
        message = json.loads(kwargs["payload"])
        if message["device_id"] in fail:
            raise ConnectionError("NATS down")
        published.append(message)

    connection.jetstream.return_value.publish = AsyncMock(side_effect=publish)

    async def deliver() -> tuple[int, list[dict[str, str]]]:
        return await util.queue_render_batch(
            [device, other],
            "change",
            "test",
            "ts",
            dcim_client=AsyncMock(),
            eligible_device_ids=frozenset({device, other}),
            event_key=event_key,
        )

    try:
        with (
            patch.object(util, "NATSConnectionManager") as manager,
            patch.object(util, "_get_queue_redis_client", return_value=client),
            patch.object(util, "_close_queue_redis_client", AsyncMock()),
        ):
            manager.return_value.get_connection.return_value = connection
            assert await deliver() == (1, [{"device_uuid": other, "error": "NATS down"}])
            assert await client.redis.smembers(record) == {device.encode()}
            assert 0 < await client.redis.ttl(record) <= util.PUBLISHED_RECORD_TTL_SECONDS

            # The device consumer starts the first render and clears its claim,
            # so only the record can stop the redelivery from queueing it again.
            await util.clear_queued(device, client, token=published[0]["queue_claim_token"])
            fail.clear()
            assert await deliver() == (2, [])
            assert [message["device_id"] for message in published] == [device, other]
            assert await client.redis.smembers(record) == {device.encode(), other.encode()}
    finally:
        await client.redis.delete(record, *queue_keys(other))


@pytest.mark.asyncio
async def test_request_order_survives_redelivery_to_another_process(
    backend: Backend, redis_endpoint: tuple[str, int]
) -> None:
    """An older request redelivered after a newer one started is the only one superseded."""
    client, device = backend
    key = f"{device}_newest_render_request"
    older, newer = "2026-12-04T00:00:00Z", "2026-12-04T00:00:30Z"
    other = RedisClient(host=redis_endpoint[0], port=redis_endpoint[1])
    try:
        # The older request fails and is scheduled for redelivery.
        assert not await util.superseded_by_newer_request(device, older, client)
        # The newer request renders on another consumer process.
        assert not await util.superseded_by_newer_request(device, newer, other)
        assert 0 < await client.redis.ttl(key) <= util.NEWEST_REQUEST_TTL_SECONDS
        assert await util.superseded_by_newer_request(device, older, client)
        # Retries of the newer request, and anything after it, are not.
        assert not await util.superseded_by_newer_request(device, newer, client)
        assert not await util.superseded_by_newer_request(device, "2026-12-04T00:01:00Z", other)
    finally:
        await client.redis.delete(key)
        await other.close()
