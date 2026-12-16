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
"""Utility methods for parsing NB NATS messages."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING
from uuid import uuid4

import nats.js
from nv_config_manager_infrastructure.redis import async_result

from nv_config_manager.common.client.factory import redis_client
from nv_config_manager.common.config.environment import (
    is_aggregate_environment,
    is_local_environment,
)
from nv_config_manager.common.config.nats import (
    NATSConnectionManager,
    nats_config_manager_api_prefix,
    nats_connection,
    nats_render_change_config,
)
from nv_config_manager.common.log import LogCategory, get_logger
from nv_config_manager.dcim import DCIMClient, dcim_client_session
from nv_config_manager.render.events import queue_claims
from nv_config_manager.render.events.queue_claims import (
    QueueClaimPendingError,
    QueueState,
    claim_in_flight,
    confirm_queue_claim,
    queue_state,
    release_queue_claim,
)

if TYPE_CHECKING:
    from nv_config_manager.common.client.redis import RedisClient


# Outlasts the default delivery limit's retries of one change event.
PUBLISHED_RECORD_TTL_SECONDS = 3600
# Outlasts the retries of one queued render, after which no older request remains.
NEWEST_REQUEST_TTL_SECONDS = 3600


class DeviceNotEnabledError(Exception):
    """To be raised if a device is not enabled for NVIDIA Config Manager."""


class EnqueueResult(Enum):
    """Outcome of a render request that did not fail."""

    PUBLISHED = "published"
    ALREADY_QUEUED = "already_queued"


def _get_queue_redis_client() -> RedisClient | None:
    """Create a Redis client for queue operations."""
    if is_local_environment():
        return None

    return redis_client(db_key="lock_db")


async def _close_queue_redis_client(client: RedisClient | None) -> None:
    """Close a queue Redis client if one was created for this operation."""
    if client is None:
        return
    close = getattr(client, "close", None)
    if close is None:
        return
    result = close()
    if inspect.isawaitable(result):
        await result


async def _settled_queue_state(
    client: RedisClient, device_uuid: str, token: str = ""
) -> QueueState:
    """Inspect or claim a device, waiting out another producer's in-flight publish.

    Two producers that reach a device together would otherwise fail the second
    one's whole event over a claim that confirms milliseconds later. The wait
    is bounded by the publish timeout; a claim still unsettled then is
    uncertain, as is any claim that cannot confirm.
    """
    deadline = time.monotonic() + queue_claims.IN_FLIGHT_GRACE_SECONDS
    while True:
        state = await queue_state(client, device_uuid, token)
        if state is not QueueState.UNCERTAIN or time.monotonic() >= deadline:
            return state
        if not await claim_in_flight(client, device_uuid):
            # The claim may have settled between the two reads, so judge it afresh.
            return await queue_state(client, device_uuid, token)
        await asyncio.sleep(queue_claims.IN_FLIGHT_POLL_SECONDS)


async def is_queued(device_uuid: str, client: RedisClient | None = None) -> bool:
    """Return true only for confirmed publication; uncertain claims must retry."""
    owned_client = client is None
    client = client or _get_queue_redis_client()
    if client is None:
        # Local environment, never consider as queued
        return False

    try:
        state = await _settled_queue_state(client, device_uuid)
        if state is QueueState.UNCERTAIN:
            raise QueueClaimPendingError(f"Publication for {device_uuid} is uncertain; retry")
        return state is QueueState.CONFIRMED
    finally:
        if owned_client:
            await _close_queue_redis_client(client)


async def claim_queued(device_uuid: str, client: RedisClient | None = None, *, token: str) -> bool:
    """Atomically create a pending claim, or suppress a confirmed duplicate."""
    owned_client = client is None
    client = client or _get_queue_redis_client()
    if client is None:
        # Local environment, never consider as queued
        return True

    try:
        state = await _settled_queue_state(client, device_uuid, token)
        if state is QueueState.UNCERTAIN:
            raise QueueClaimPendingError(f"Publication for {device_uuid} is uncertain; retry")
        return state is QueueState.CLAIMED
    finally:
        if owned_client:
            await _close_queue_redis_client(client)


async def clear_queued(
    device_uuid: str, client: RedisClient | None = None, *, token: str | None = None
) -> None:
    """Release this owner, or let legacy messages retire confirmed/legacy flags."""
    owned_client = client is None
    client = client or _get_queue_redis_client()
    if client is None:
        # Local environment, skip Redis operations
        return

    try:
        await release_queue_claim(client, device_uuid, token)
    finally:
        if owned_client:
            await _close_queue_redis_client(client)


async def superseded_by_newer_request(
    device_uuid: str, timestamp: object, client: RedisClient | None = None
) -> bool:
    """Note this render request's time and report whether a newer one already started.

    A request redelivered after a failure or a lost lock can run after a later
    request for the same device. Its render must not claim that later request's
    stored version as its own. Call this while holding the device lock, which
    keeps the read and the write below from interleaving.

    Best effort: without Redis, or without a usable request time, the request
    is treated as the newest.
    """
    if not isinstance(timestamp, str):
        return False
    try:
        requested = datetime.fromisoformat(timestamp)
    except ValueError:
        return False
    if requested.tzinfo is None:
        return False
    owned_client = client is None
    client = client or _get_queue_redis_client()
    if client is None:
        return False

    key = f"{device_uuid}_newest_render_request"
    try:
        newest = await async_result(client.redis.get(key))
        try:
            if newest is not None and float(newest) > requested.timestamp():
                return True
        except ValueError:
            pass
        await async_result(
            client.redis.set(key, repr(requested.timestamp()), ex=NEWEST_REQUEST_TTL_SECONDS)
        )
        return False
    except Exception as exc:  # pylint: disable=broad-exception-caught
        get_logger(__name__, category=LogCategory.RENDER_EVENT).warning(
            "Could not compare render requests for %s, treating this one as the newest: %s",
            device_uuid,
            exc,
        )
        return False
    finally:
        if owned_client:
            await _close_queue_redis_client(client)


async def should_run(device_uuid: str, dcim_client: DCIMClient) -> bool:
    """Return true if device is enabled for rendering."""
    device = await dcim_client.get_render_device_status(device_uuid)
    if device is None or not device.render_enabled:
        return False

    env_aggregate_managed = is_aggregate_environment()
    return env_aggregate_managed == device.is_aggregate_managed


def _published_record_key(event_key: str) -> str:
    return f"render_event_published:{event_key}"


async def _load_published(
    event_key: str | None,
    client: RedisClient | None,
    logger: logging.Logger | logging.LoggerAdapter,
) -> set[str]:
    """Return the devices an earlier delivery of this event already queued."""
    if event_key is None or client is None:
        return set()
    try:
        members = await async_result(client.redis.smembers(_published_record_key(event_key)))
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning(
            "Could not read the devices this event already queued, queueing all of them: %s", exc
        )
        return set()
    return {member.decode() if isinstance(member, bytes) else str(member) for member in members}


async def _record_published(
    event_key: str | None,
    device_uuids: list[str],
    client: RedisClient | None,
    logger: logging.Logger | logging.LoggerAdapter,
) -> None:
    """Remember the devices this delivery queued so a redelivery skips them."""
    if event_key is None or client is None or not device_uuids:
        return
    key = _published_record_key(event_key)
    try:
        async with client.redis.pipeline(transaction=True) as pipe:
            pipe.sadd(key, *device_uuids)
            pipe.expire(key, PUBLISHED_RECORD_TTL_SECONDS)
            await pipe.execute()
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.warning(
            "Could not record queued devices, so a redelivery may queue them again: %s", exc
        )


def _log_duplicate(logger: logging.Logger | logging.LoggerAdapter, device_uuid: str) -> None:
    logger.info(
        "Device %s already has a pending render, skipping duplicate queue request", device_uuid
    )


async def _process_single_device_enqueue(
    device_uuid: str,
    commit_message: str,
    user: str,
    timestamp: str,
    jetstream: nats.js.JetStreamContext,
    logger: logging.Logger | logging.LoggerAdapter,
    queue_client: RedisClient | None,
    dcim_client: DCIMClient,
    eligible_device_ids: frozenset[str] | None = None,
) -> EnqueueResult | dict[str, str]:
    """
    Process a single device render operation.

    Args:
        device_uuid: Device UUID to process
        commit_message: Commit message for the render
        user: User initiating the render
        timestamp: Timestamp for the render
        jetstream: NATS JetStream instance to use for publishing
        logger: Logger instance

    Returns:
        The outcome if successful, dict with error details if failed
    """
    claimed = False
    token = uuid4().hex
    try:
        # Skips known duplicates without a DCIM lookup. The claim below still
        # decides between producers that both pass this check.
        if await is_queued(device_uuid, queue_client):
            _log_duplicate(logger, device_uuid)
            return EnqueueResult.ALREADY_QUEUED

        # Checked before claiming: a claim that is then dropped would make a
        # concurrent request for a newly enabled device skip as a duplicate.
        enabled = (
            await should_run(device_uuid, dcim_client)
            if eligible_device_ids is None
            else device_uuid in eligible_device_ids
        )
        if not enabled:
            return {
                "device_uuid": device_uuid,
                "error": f"{device_uuid} is not enabled for configuration renders.",
            }

        claimed = await claim_queued(device_uuid, queue_client, token=token)
        if not claimed:
            _log_duplicate(logger, device_uuid)
            return EnqueueResult.ALREADY_QUEUED

        # Publish message using provided jetstream connection
        message = {
            "device_id": device_uuid,
            "commit_message": commit_message,
            "user": user,
            "@timestamp": timestamp,
            "queue_claim_token": token,
        }

        stream, subject = nats_render_change_config()
        await jetstream.publish(
            subject=subject,
            payload=json.dumps(message).encode("utf-8"),
            stream=stream,
        )
        claimed = False  # Publication succeeded; do not run failed-publish cleanup.

        # NATS has acknowledged publication. A Redis confirmation failure must
        # not delete the claim or turn known publication into a failed enqueue.
        if queue_client is not None:
            try:
                await confirm_queue_claim(queue_client, device_uuid, token)
            except Exception:
                logger.warning(
                    "Published render for %s but could not confirm its Redis claim; "
                    "other producers will retry until cleanup or expiry",
                    device_uuid,
                    exc_info=True,
                )

        logger.debug(f"Successfully queued device {device_uuid}")
        return EnqueueResult.PUBLISHED

    except Exception as exc:
        error_msg = str(exc)
        if claimed:
            try:
                await clear_queued(device_uuid, queue_client, token=token)
            except Exception as cleanup_exc:
                # Leave the durable pending claim uncertain across redelivery,
                # including redelivery to another replica or after a restart.
                error_msg += f"; queued-claim cleanup also failed: {cleanup_exc}"
        logger.warning(f"Failed to queue device {device_uuid}: {error_msg}")
        return {"device_uuid": device_uuid, "error": error_msg}


async def queue_render(
    device_uuid: str,
    commit_message: str,
    user: str,
    timestamp: str,
    dcim_client: DCIMClient | None = None,
) -> None:
    """Queue a device render via NATS."""
    logger = get_logger(__name__, category=LogCategory.RENDER_EVENT)

    # Try to use shared connection first, fallback to creating new one
    connection_manager = NATSConnectionManager()
    nats_conn = connection_manager.get_connection()

    if nats_conn is None or nats_conn.is_closed:
        # Fallback to creating a new connection if no shared connection available
        logger.info("No shared NATS connection available, creating new one")
        nats_conn = await nats_connection()
        should_close = True
    else:
        should_close = False

    try:
        jetstream = nats_conn.jetstream(prefix=nats_config_manager_api_prefix())
        queue_client = _get_queue_redis_client()

        # Use the shared processing function
        try:
            if dcim_client is None:
                async with dcim_client_session() as session_client:
                    result = await _process_single_device_enqueue(
                        device_uuid,
                        commit_message,
                        user,
                        timestamp,
                        jetstream,
                        logger,
                        queue_client,
                        session_client,
                    )
            else:
                result = await _process_single_device_enqueue(
                    device_uuid,
                    commit_message,
                    user,
                    timestamp,
                    jetstream,
                    logger,
                    queue_client,
                    dcim_client,
                )
        finally:
            await _close_queue_redis_client(queue_client)

        if isinstance(result, dict):
            # There was an error
            error_msg = result["error"]
            if "not enabled for configuration renders" in error_msg:
                raise DeviceNotEnabledError(error_msg)
            else:
                raise Exception(error_msg)

        if result is EnqueueResult.PUBLISHED:
            logger.info("Published message for device %s to NATS stream", device_uuid)

    finally:
        # Only close if we created the connection ourselves
        if should_close:
            await nats_conn.close()


async def queue_render_batch(
    device_uuids: list[str],
    commit_message: str,
    user: str,
    timestamp: str,
    max_concurrency: int = 20,
    dcim_client: DCIMClient | None = None,
    *,
    eligible_device_ids: frozenset[str] | None = None,
    event_key: str | None = None,
) -> tuple[int, list[dict[str, str]]]:
    """
    Queue renders for multiple devices in parallel with controlled concurrency.

    Args:
        device_uuids: List of device UUIDs to queue renders for
        commit_message: Commit message for all renders
        user: User initiating the renders
        timestamp: Timestamp for all renders
        max_concurrency: Maximum number of concurrent operations
        eligible_device_ids: Precomputed in-scope render-enabled IDs. When supplied,
            use this snapshot instead of performing per-device DCIM status checks.
        event_key: Identifies a change event across its redeliveries. Devices an
            earlier delivery queued are skipped, so a redelivery after a partial
            failure queues only the rest. Best effort: without Redis every
            device is queued again.

    Returns:
        Tuple of (queued_count, failed_devices)
    """

    logger = get_logger(__name__, category=LogCategory.RENDER_EVENT)
    logger.info(
        f"Starting batch queue operation for {len(device_uuids)} devices with max concurrency {max_concurrency}"
    )
    # One batch must not race its own duplicate IDs against a pending claim.
    # Expand results back to the original inputs to preserve API counts/errors.
    distinct_device_uuids = list(dict.fromkeys(device_uuids))

    # Pre-establish connections for reuse
    nats_conn = None
    nats_should_close = False

    try:
        # Set up shared NATS connection
        connection_manager = NATSConnectionManager()
        nats_conn = connection_manager.get_connection()

        if nats_conn is None or nats_conn.is_closed:
            logger.info("Establishing shared NATS connection for batch operation")
            nats_conn = await nats_connection()
            connection_manager.set_connection(nats_conn)
            nats_should_close = True

        jetstream = nats_conn.jetstream(prefix=nats_config_manager_api_prefix())
        queue_client = _get_queue_redis_client()

        # Create semaphore to limit concurrency across all devices
        semaphore = asyncio.Semaphore(max_concurrency)

        async def process_single_device(
            device_uuid: str, session_client: DCIMClient
        ) -> EnqueueResult | dict[str, str]:
            """Process a single device with concurrency control."""
            async with semaphore:
                return await _process_single_device_enqueue(
                    device_uuid,
                    commit_message,
                    user,
                    timestamp,
                    jetstream,
                    logger,
                    queue_client,
                    session_client,
                    eligible_device_ids,
                )

        try:
            already_published = await _load_published(event_key, queue_client, logger)
            pending_device_uuids = [
                device_uuid
                for device_uuid in distinct_device_uuids
                if device_uuid not in already_published
            ]
            if already_published:
                logger.info(
                    "Skipping %d devices an earlier delivery of this event already queued",
                    len(distinct_device_uuids) - len(pending_device_uuids),
                )

            if dcim_client is None:
                async with dcim_client_session() as session_client:
                    tasks = [
                        process_single_device(device_uuid, session_client)
                        for device_uuid in pending_device_uuids
                    ]
                    results = await asyncio.gather(*tasks, return_exceptions=True)
            else:
                tasks = [
                    process_single_device(device_uuid, dcim_client)
                    for device_uuid in pending_device_uuids
                ]
                results = await asyncio.gather(*tasks, return_exceptions=True)

            results_by_device = dict(zip(pending_device_uuids, results, strict=True))
            # A confirmed duplicate counts too: its render has not read DCIM
            # data yet, so it will include this event's change. Recorded even
            # when this batch succeeds, because another batch of the same event
            # can still fail and have the event redelivered.
            await _record_published(
                event_key,
                [
                    device_uuid
                    for device_uuid, result in results_by_device.items()
                    if isinstance(result, EnqueueResult)
                ],
                queue_client,
                logger,
            )
        finally:
            await _close_queue_redis_client(queue_client)

        failed_devices = []

        for device_uuid in device_uuids:
            if device_uuid in already_published:
                continue
            result = results_by_device[device_uuid]
            if isinstance(result, Exception):
                # This shouldn't happen due to our exception handling, but just in case
                failed_devices.append({"device_uuid": device_uuid, "error": str(result)})
            elif isinstance(result, dict):
                # Failed device (result is dict[str, str])
                failed_devices.append(result)
            # Otherwise it was published or already queued - no action needed

        queued_count = len(device_uuids) - len(failed_devices)
        logger.info(
            f"Batch operation completed: {queued_count} queued, {len(failed_devices)} failed"
        )
        return queued_count, failed_devices

    finally:
        # Clean up NATS connection if we created it
        if nats_should_close and nats_conn and not nats_conn.is_closed:
            connection_manager.clear_connection()
            await nats_conn.close()
