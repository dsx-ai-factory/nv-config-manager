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
"""Regression coverage for eligibility resolution before DCIM render fanout."""

import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, nullcontext
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from nats.aio.msg import Msg

from nv_config_manager.dcim import (
    DCIMChangeEvent,
    DCIMClient,
    DCIMConnectivityError,
    DCIMInvalidDataError,
    DCIMNotFoundError,
    DCIMRenderEventHandler,
    DCIMRenderEventRegistry,
    RenderDeviceStatus,
    RenderEventRequest,
)
from nv_config_manager.render.dispatch import EventDispatcher
from nv_config_manager.render.events.queue_claims import QueueState
from nv_config_manager.render.events.util import queue_render_batch
from nv_config_manager.render.exceptions import RenderEnqueueError
from nv_config_manager.render.pull_consumer import PullDCIMConsumer, PullNautobotConsumer

Fanout = tuple[EventDispatcher, AsyncMock, AsyncMock, DCIMChangeEvent, AsyncMock]
ConsumerType = type[PullDCIMConsumer] | type[PullNautobotConsumer]


class SyntheticProvider:
    """Register a handler through the same public seam as an external provider."""

    def __init__(self, handler: DCIMRenderEventHandler) -> None:
        self.handler = handler

    def register_render_event_handlers(self, registry: DCIMRenderEventRegistry) -> None:
        registry.register_render_event_handler("synthetic.device", self.handler)


@pytest.fixture
def fanout() -> Iterator[Fanout]:
    """Use a provider-neutral handler and only the existing SDK client methods."""
    handler = AsyncMock(return_value=(RenderEventRequest(device_id="a", commit_message="first"),))
    dispatcher = EventDispatcher(SyntheticProvider(handler))
    client = AsyncMock(spec=DCIMClient)
    client.get_render_enabled_device_ids.return_value = ["a", "b", "unaffected"]
    client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=False
    )
    event = DCIMChangeEvent(
        provider="synthetic",
        operation="update",
        object_type="synthetic.device",
        object_id="a",
        timestamp="2026-12-03T12:00:00Z",
        actor="user",
        record={"id": "a"},
    )

    @asynccontextmanager
    async def session() -> AsyncIterator[AsyncMock]:
        yield client

    with (
        patch("nv_config_manager.render.dispatch.dcim_client_session", session),
        patch(
            "nv_config_manager.render.dispatch.queue_render_batch", AsyncMock(return_value=(1, []))
        ) as queue,
    ):
        yield dispatcher, handler, client, event, queue


@pytest.mark.asyncio
@pytest.mark.parametrize("aggregate", [False, True])
async def test_intersects_all_enabled_ids_before_any_commit_message_group(
    fanout: Fanout, custom_ini: Callable[[str], None], aggregate: bool
) -> None:
    """Unmanaged and unaffected devices never enter fanout; SDK scope is retained."""
    custom_ini(f"[aggregate]\nis_aggregate_environment={str(aggregate).lower()}\n")
    dispatcher, handler, client, event, queue = fanout
    handler.return_value = (
        RenderEventRequest(device_id="a", commit_message="first"),
        RenderEventRequest(device_id="unmanaged", commit_message="first"),
        RenderEventRequest(device_id="b", commit_message="second"),
    )

    async def publish(*args: object, **kwargs: object) -> tuple[int, list[dict[str, str]]]:
        client.get_render_enabled_device_ids.assert_awaited_once_with(aggregate)
        return 1, []

    queue.side_effect = publish
    await dispatcher.dcim_event_dispatch(event)

    eligible = frozenset({"a", "b"})
    assert queue.await_args_list == [
        call(
            ["a"],
            "first",
            "user",
            event.timestamp,
            dcim_client=client,
            eligible_device_ids=eligible,
            event_key=None,
        ),
        call(
            ["b"],
            "second",
            "user",
            event.timestamp,
            dcim_client=client,
            eligible_device_ids=eligible,
            event_key=None,
        ),
    ]
    client.get_render_device_status.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requests", [(), (RenderEventRequest(device_id="unmanaged", commit_message="change"),)]
)
async def test_no_fanout_for_empty_or_ineligible_requests(
    fanout: Fanout, requests: tuple[RenderEventRequest, ...]
) -> None:
    """No targets avoids the inventory query; ineligible targets avoid publication."""
    dispatcher, handler, client, event, queue = fanout
    handler.return_value = requests
    client.get_render_device_status.return_value = None

    await dispatcher.dcim_event_dispatch(event)

    client.get_render_enabled_device_ids.assert_not_awaited()
    assert client.get_render_device_status.await_count == int(bool(requests))
    queue.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_first", [False, True])
@pytest.mark.parametrize("fail_second", [False, True])
async def test_all_commit_message_groups_are_attempted_before_raising(
    fanout: Fanout, fail_first: bool, fail_second: bool
) -> None:
    """A failed group cannot starve later groups; warnings/counts include all failures."""
    dispatcher, handler, client, event, queue = fanout
    groups = {"first": ["a", "b"], "second": ["c"], "third": ["d"]}
    handler.return_value = tuple(
        RenderEventRequest(device_id=device, commit_message=message)
        for message, devices in groups.items()
        for device in devices
    )
    client.get_render_enabled_device_ids.return_value = ["a", "b", "c", "d"]
    failed_devices = (groups["first"] if fail_first else []) + (
        groups["second"] if fail_second else []
    )

    async def publish(
        devices: list[str], *_args: object, **_kwargs: object
    ) -> tuple[int, list[dict[str, str]]]:
        failures = [
            {"device_uuid": device, "error": "NATS down"}
            for device in devices
            if device in failed_devices
        ]
        return len(devices) - len(failures), failures

    queue.side_effect = publish
    expected = (
        pytest.raises(
            RenderEnqueueError,
            match=f"^Failed to enqueue {len(failed_devices)} device render requests$",
        )
        if failed_devices
        else nullcontext()
    )
    with patch.object(dispatcher.logger, "warning") as warning, expected:
        await dispatcher.dcim_event_dispatch(event)

    assert queue.await_args_list == [
        call(
            devices,
            message,
            event.actor,
            event.timestamp,
            dcim_client=client,
            eligible_device_ids=frozenset({"a", "b", "c", "d"}),
            event_key=None,
        )
        for message, devices in groups.items()
    ]
    assert warning.call_args_list == [
        call("Render request for %s was not queued: %s", device, "NATS down")
        for device in failed_devices
    ]
    client.get_render_enabled_device_ids.assert_awaited_once_with(False)


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer_type", [PullDCIMConsumer, PullNautobotConsumer])
async def test_parent_retries_after_attempting_later_groups_then_acks_recovery(
    fanout: Fanout, consumer_type: ConsumerType
) -> None:
    """Persistent first-group failures never prevent attempts for the healthy second group."""
    dispatcher, handler, _, event, queue = fanout
    handler.return_value = (
        RenderEventRequest(device_id="a", commit_message="first"),
        RenderEventRequest(device_id="b", commit_message="second"),
    )
    msg = AsyncMock(spec=Msg)
    msg.data = b"{}"

    async def publish(
        devices: list[str], message: str, *_args: object, **_kwargs: object
    ) -> tuple[int, list[dict[str, str]]]:
        # The consumer must not NAK/ACK before the final group is attempted.
        assert msg.nak.await_count == msg.metadata.num_delivered - 1
        msg.ack.assert_not_awaited()
        if message == "first" and msg.metadata.num_delivered < 3:
            return 0, [{"device_uuid": devices[0], "error": "NATS down"}]
        return len(devices), []

    queue.side_effect = publish
    with (
        patch("nv_config_manager.render.pull_consumer.EventDispatcher", return_value=dispatcher),
        patch("nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=event),
    ):
        consumer = consumer_type()
        consumer.max_deliver = 20
        for attempt in (1, 2):
            msg.metadata = MagicMock(num_delivered=attempt)
            await consumer.message_handler(msg)
            msg.ack.assert_not_awaited()
            assert queue.await_count == 2 * attempt
        msg.metadata = MagicMock(num_delivered=3)
        await consumer.message_handler(msg)

    assert [args.args[1] for args in queue.await_args_list] == ["first", "second"] * 3
    assert msg.nak.await_args_list == [call(delay=1), call(delay=2)]
    msg.ack.assert_awaited_once()
    msg.term.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["discovery", "eligibility", "partial_publish", "connection"])
async def test_failed_fanout_propagates_and_is_not_counted_as_processed(
    fanout: Fanout, stage: str
) -> None:
    """An outage at any stage must remain visible to the parent consumer."""
    dispatcher, handler, client, event, queue = fanout
    handler.return_value = tuple(
        RenderEventRequest(device_id=device, commit_message="change") for device in ("a", "b", "c")
    )
    if stage == "discovery":
        handler.side_effect = DCIMConnectivityError("DCIM down")
    elif stage == "eligibility":
        client.get_render_enabled_device_ids.side_effect = DCIMConnectivityError("DCIM down")
    elif stage == "connection":
        queue.side_effect = ConnectionError("NATS down")
    else:
        queue.return_value = (1, [{"device_uuid": "b", "error": "NATS down"}])

    expected = RenderEnqueueError if stage == "partial_publish" else Exception
    with (
        patch("nv_config_manager.render.dispatch.EVENT_PROCESSED_COUNTER") as processed,
        patch("nv_config_manager.render.dispatch.EVENT_FAILED_COUNTER") as failed,
        pytest.raises(expected),
    ):
        await dispatcher.dcim_event_dispatch(event)

    processed.labels.assert_not_called()
    failed.labels.return_value.inc.assert_called_once()
    if stage in {"discovery", "eligibility"}:
        queue.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("consumer_type", [PullDCIMConsumer, PullNautobotConsumer])
@pytest.mark.parametrize("failure", ["eligibility", "partial_publish"])
async def test_parent_naks_then_acks_after_successful_redelivery(
    fanout: Fanout, consumer_type: ConsumerType, failure: str
) -> None:
    """Both incoming event formats retry failed handoffs and ACK a successful replay."""
    dispatcher, _, client, event, queue = fanout
    if failure == "eligibility":
        client.get_render_device_status.side_effect = [
            DCIMConnectivityError("DCIM down"),
            RenderDeviceStatus(render_enabled=True, is_aggregate_managed=False),
        ]
    else:
        queue.side_effect = [(0, [{"device_uuid": "a", "error": "NATS down"}]), (1, [])]

    with (
        patch("nv_config_manager.render.pull_consumer.EventDispatcher", return_value=dispatcher),
        patch("nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=event),
    ):
        consumer = consumer_type()
        consumer.max_deliver = 20
        msg = AsyncMock(spec=Msg)
        msg.data = b"{}"
        msg.metadata = MagicMock(num_delivered=1)

        await consumer.message_handler(msg)
        msg.ack.assert_not_awaited()
        msg.nak.assert_awaited_once_with(delay=1)

        msg.metadata.num_delivered = 2
        await consumer.message_handler(msg)

    msg.ack.assert_awaited_once()
    assert msg.nak.await_count == 1
    msg.term.assert_not_awaited()


@pytest.mark.asyncio
async def test_partial_publish_replays_through_real_enqueue_path(fanout: Fanout) -> None:
    """A completed first device may repeat, but the failed second device is never lost."""
    dispatcher, handler, client, event, _ = fanout
    handler.return_value = tuple(
        RenderEventRequest(device_id=device, commit_message="change") for device in ("a", "b")
    )
    flags = set()
    published = []
    failed_once = False

    async def claim(_client: object, device_id: str, token: str = "") -> QueueState:
        key = f"{device_id}_queued"
        if key in flags:
            return QueueState.CONFIRMED
        if token:
            flags.add(key)
            return QueueState.CLAIMED
        return QueueState.AVAILABLE

    async def publish(*, payload: bytes, **kwargs: object) -> None:
        nonlocal failed_once
        device = json.loads(payload)["device_id"]
        if device == "b" and not failed_once:
            failed_once = True
            raise ConnectionError("NATS unavailable")
        published.append(device)

    redis = MagicMock()

    async def release(_client: object, device_id: str, _token: str | None) -> None:
        flags.discard(f"{device_id}_queued")

    connection = MagicMock(is_closed=False)
    connection.jetstream.return_value.publish = AsyncMock(side_effect=publish)
    with (
        patch("nv_config_manager.render.dispatch.queue_render_batch", queue_render_batch),
        patch("nv_config_manager.render.events.util.NATSConnectionManager") as manager,
        patch("nv_config_manager.render.events.util._get_queue_redis_client", return_value=redis),
        patch("nv_config_manager.render.events.util.queue_state", side_effect=claim),
        patch("nv_config_manager.render.events.util.confirm_queue_claim", AsyncMock()),
        patch("nv_config_manager.render.events.util.release_queue_claim", side_effect=release),
        patch("nv_config_manager.render.pull_consumer.EventDispatcher", return_value=dispatcher),
        patch("nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=event),
    ):
        manager.return_value.get_connection.return_value = connection
        consumer = PullDCIMConsumer()
        consumer.max_deliver = 20
        msg = AsyncMock(spec=Msg)
        msg.data = b"{}"
        msg.metadata = MagicMock(num_delivered=1)

        await consumer.message_handler(msg)

        assert published == ["a"]
        assert flags == {"a_queued"}
        msg.ack.assert_not_awaited()
        msg.nak.assert_awaited_once_with(delay=1)

        # A has finished and cleared its flag before the parent event is redelivered.
        flags.clear()
        msg.metadata.num_delivered = 2
        await consumer.message_handler(msg)

    assert published == ["a", "a", "b"]
    assert flags == {"a_queued", "b_queued"}
    client.get_render_enabled_device_ids.assert_not_awaited()
    assert client.get_render_device_status.await_args_list == [call("a"), call("b")] * 2
    msg.ack.assert_awaited_once()
    assert msg.nak.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("device_ids", [("a",), ("a", "b")])
@pytest.mark.parametrize("aggregate", [False, True])
async def test_up_to_two_distinct_devices_resolve_status_before_any_group(
    fanout: Fanout,
    custom_ini: Callable[[str], None],
    device_ids: tuple[str, ...],
    aggregate: bool,
) -> None:
    """Resolve each distinct ID once before publishing, even across commit groups."""
    custom_ini(f"[aggregate]\nis_aggregate_environment={str(aggregate).lower()}\n")
    dispatcher, handler, client, event, queue = fanout
    client.get_render_device_status.return_value = RenderDeviceStatus(
        render_enabled=True, is_aggregate_managed=aggregate
    )
    handler.return_value = tuple(
        RenderEventRequest(device_id=device_id, commit_message=message)
        for message in ("first", "second")
        for device_id in device_ids
    )

    async def publish(*args: object, **kwargs: object) -> tuple[int, list[dict[str, str]]]:
        assert client.get_render_device_status.await_args_list == [
            call(device_id) for device_id in device_ids
        ]
        assert kwargs["eligible_device_ids"] == frozenset(device_ids)
        return len(device_ids), []

    queue.side_effect = publish
    await dispatcher.dcim_event_dispatch(event)

    assert client.get_render_device_status.await_count == len(device_ids)
    client.get_render_enabled_device_ids.assert_not_awaited()
    assert queue.await_count == 2


@pytest.mark.asyncio
async def test_second_device_lookup_failure_retries_parent_before_any_publication(
    fanout: Fanout,
) -> None:
    """A successful first check cannot publish before the second check succeeds."""
    dispatcher, handler, client, event, queue = fanout
    handler.return_value = (
        RenderEventRequest(device_id="a", commit_message="first"),
        RenderEventRequest(device_id="b", commit_message="second"),
    )
    eligible = RenderDeviceStatus(render_enabled=True, is_aggregate_managed=False)
    client.get_render_device_status.side_effect = [
        eligible,
        DCIMConnectivityError("second device lookup failed"),
        eligible,
        eligible,
    ]
    with (
        patch("nv_config_manager.render.pull_consumer.EventDispatcher", return_value=dispatcher),
        patch("nv_config_manager.render.pull_consumer.normalize_dcim_event", return_value=event),
    ):
        consumer = PullDCIMConsumer()
        consumer.max_deliver = 20
        msg = AsyncMock(spec=Msg)
        msg.data = b"{}"
        msg.metadata = MagicMock(num_delivered=1)

        await consumer.message_handler(msg)

        queue.assert_not_awaited()
        msg.ack.assert_not_awaited()
        msg.nak.assert_awaited_once_with(delay=1)
        assert client.get_render_device_status.await_args_list == [call("a"), call("b")]

        msg.metadata.num_delivered = 2
        await consumer.message_handler(msg)

    assert queue.await_count == 2
    msg.ack.assert_awaited_once()
    msg.term.assert_not_awaited()
    client.get_render_enabled_device_ids.assert_not_awaited()


@pytest.mark.asyncio
async def test_single_device_lookup_failure_never_starts_fanout(fanout: Fanout) -> None:
    """A single-device lookup outage must retry before publishing any renders."""
    dispatcher, _, client, event, queue = fanout
    client.get_render_device_status.side_effect = DCIMConnectivityError("DCIM down")

    with pytest.raises(DCIMConnectivityError, match="DCIM down"):
        await dispatcher.dcim_event_dispatch(event)

    client.get_render_enabled_device_ids.assert_not_awaited()
    queue.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        None,
        RenderDeviceStatus(render_enabled=False, is_aggregate_managed=False),
        RenderDeviceStatus(render_enabled=True, is_aggregate_managed=True),
    ],
)
async def test_single_deleted_disabled_or_out_of_scope_device_is_skipped(
    fanout: Fanout, status: RenderDeviceStatus | None
) -> None:
    """A missing device and intentional eligibility skips are successful no-ops."""
    dispatcher, _, client, event, queue = fanout
    client.get_render_device_status.return_value = status

    await dispatcher.dcim_event_dispatch(event)

    client.get_render_device_status.assert_awaited_once_with("a")
    client.get_render_enabled_device_ids.assert_not_awaited()
    queue.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("device_ids", [("a", "deleted"), ("a", "deleted", "unmanaged")])
@pytest.mark.parametrize(
    "peer_status",
    [
        None,
        RenderDeviceStatus(render_enabled=False, is_aggregate_managed=False),
        RenderDeviceStatus(render_enabled=True, is_aggregate_managed=True),
    ],
)
async def test_ineligible_peer_does_not_prevent_surviving_device_fanout(
    fanout: Fanout, device_ids: tuple[str, ...], peer_status: RenderDeviceStatus | None
) -> None:
    """Both lookup strategies omit missing, disabled, and out-of-scope peers."""
    dispatcher, handler, client, event, queue = fanout
    handler.return_value = tuple(
        RenderEventRequest(device_id=device, commit_message="cable deleted")
        for device in device_ids
    )
    client.get_render_device_status.side_effect = lambda device_id: (
        RenderDeviceStatus(render_enabled=True, is_aggregate_managed=False)
        if device_id == "a"
        else peer_status
    )

    await dispatcher.dcim_event_dispatch(event)

    if len(device_ids) <= 2:
        client.get_render_enabled_device_ids.assert_not_awaited()
        assert client.get_render_device_status.await_args_list == [
            call(device_id) for device_id in sorted(device_ids)
        ]
    else:
        client.get_render_enabled_device_ids.assert_awaited_once_with(False)
        client.get_render_device_status.assert_not_awaited()
    queue.assert_awaited_once_with(
        ["a"],
        "cable deleted",
        "user",
        event.timestamp,
        dcim_client=client,
        eligible_device_ids=frozenset({"a"}),
        event_key=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", [DCIMInvalidDataError, DCIMNotFoundError])
@pytest.mark.parametrize("stage", ["discovery", "eligibility"])
async def test_permanent_dcim_errors_are_counted_without_replaying(
    fanout: Fanout, error_type: type[Exception], stage: str
) -> None:
    """Invalid or deleted source data cannot improve by retrying the same event."""
    dispatcher, handler, client, event, queue = fanout
    if stage == "discovery":
        handler.side_effect = error_type("permanent source error")
    else:
        client.get_render_device_status.side_effect = error_type("permanent source error")

    with (
        patch("nv_config_manager.render.dispatch.EVENT_PROCESSED_COUNTER") as processed,
        patch("nv_config_manager.render.dispatch.EVENT_FAILED_COUNTER") as failed,
    ):
        await dispatcher.dcim_event_dispatch(event)

    processed.labels.assert_not_called()
    failed.labels.return_value.inc.assert_called_once()
    queue.assert_not_awaited()


@pytest.mark.asyncio
async def test_event_key_reaches_every_commit_message_group(
    fanout: Fanout, custom_ini: Callable[[str], None]
) -> None:
    """Each group shares the event's record, so a redelivery skips devices in all of them."""
    custom_ini("[aggregate]\nis_aggregate_environment=false\n")
    dispatcher, handler, client, event, queue = fanout
    handler.return_value = (
        RenderEventRequest(device_id="a", commit_message="first"),
        RenderEventRequest(device_id="b", commit_message="second"),
        RenderEventRequest(device_id="c", commit_message="second"),
    )
    client.get_render_enabled_device_ids.return_value = ["a", "b", "c"]

    await dispatcher.dcim_event_dispatch(event, event_key="stored-message")

    assert [c.kwargs["event_key"] for c in queue.await_args_list] == ["stored-message"] * 2
