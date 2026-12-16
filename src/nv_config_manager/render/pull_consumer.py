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
"""Pull-based Nautobot NATS Consumer."""

import asyncio
import asyncio.log
import hashlib
import json
import logging
import math
import os
import signal
import ssl
import time
from asyncio import AbstractEventLoop
from datetime import datetime

import nats
import nats.errors
from nats.aio.client import Client
from nats.aio.msg import Msg
from nats.js import JetStreamContext
from nats.js.api import AckPolicy, ConsumerConfig, ConsumerInfo, DeliverPolicy
from nats.js.errors import FetchTimeoutError, NotFoundError
from nv_config_manager_infrastructure.nats import DEFAULT_NATS_API_PREFIX
from nv_config_manager_templates.filters import FilterException
from prometheus_client import Counter, Gauge, Histogram, start_http_server

from nv_config_manager.common.config.loader import load_config
from nv_config_manager.common.config.nats import (
    NATSConnectionManager,
    ensure_local_streams,
    nats_config_manager_api_prefix,
    nats_connection,
    nats_dcim_change_config,
    nats_nautobot_api_prefix,
    nats_nautobot_change_config,
    nats_render_change_config,
)
from nv_config_manager.common.config_watch import (
    SERVICE_DRAIN_SECONDS,
    restart_on_config_change,
)
from nv_config_manager.common.log import LogCategory, configure_logging, get_logger
from nv_config_manager.common.nats_admin import (
    CONSUMER_ACK_WAIT_SECONDS,
    CONSUMER_MAX_DELIVER,
    consumer_api_subjects,
    is_nats_permissions_error,
    provision_consumer_request,
    update_consumer_request,
)
from nv_config_manager.dcim import normalize_dcim_event
from nv_config_manager.render.dispatch import EventDispatcher
from nv_config_manager.render.events.util import (
    DeviceNotEnabledError,
    clear_queued,
    superseded_by_newer_request,
)
from nv_config_manager.render.exceptions import RenderException, render_failure_class
from nv_config_manager.render.lock import create_lock

configure_logging(service="render")

# JetStream error code for "stream not found".
STREAM_NOT_FOUND_ERR_CODE = 10059

# Ceiling on the delay before a failed message is redelivered. Doubling up to a
# minute spreads the delivery limit over minutes of outage instead of seconds.
RETRY_BACKOFF_MAX_SECONDS = 60

# Lock waits back off too, so the deliveries a render spends waiting for another
# render's device lock outlast how long that lock can be held.
LOCK_RETRY_INITIAL_SECONDS = 5
LOCK_RETRY_MAX_SECONDS = 30

# How long a shutdown waits for the message being handled before it closes the
# connection anyway. It matches the drain other services allow, which ends
# inside the grace period a process gets before it is stopped outright.
SHUTDOWN_DRAIN_SECONDS = float(SERVICE_DRAIN_SECONDS)
SHUTDOWN_DRAIN_POLL_SECONDS = 0.1

CONSUMER_METRIC_LABELS = ["consumer_name", "stream_name", "namespace"]
CONSUMER_PENDING = Gauge(
    "nv_config_manager_nats_consumer_num_pending",
    "Messages waiting to be delivered to the render consumer",
    CONSUMER_METRIC_LABELS,
)
CONSUMER_ACK_PENDING = Gauge(
    "nv_config_manager_nats_consumer_num_ack_pending",
    "Messages delivered to the render consumer and awaiting acknowledgement",
    CONSUMER_METRIC_LABELS,
)
CONSUMER_REDELIVERED = Gauge(
    "nv_config_manager_nats_consumer_num_redelivered",
    "Messages redelivered to the render consumer",
    CONSUMER_METRIC_LABELS,
)
CONSUMER_WAITING = Gauge(
    "nv_config_manager_nats_consumer_num_waiting",
    "Outstanding pull requests waiting for render consumer messages",
    CONSUMER_METRIC_LABELS,
)

GIVE_UP_FAILED = "failed"
GIVE_UP_LOCK = "lock"
CONSUMER_GIVEN_UP = Counter(
    "nv_config_manager_nats_consumer_messages_given_up",
    "Messages terminated on their last delivery without being processed",
    [*CONSUMER_METRIC_LABELS, "reason"],
)
# Kept apart from the counter above, whose series are all exported from startup
# so a rate over it sees a consumer's first give-up. A series here first appears
# when its exception class does, so use it to explain give-ups, not to count them.
CONSUMER_GIVEN_UP_BY_CAUSE = Counter(
    "nv_config_manager_nats_consumer_messages_given_up_by_cause",
    "Messages terminated after every delivery failed, by the last delivery's exception class",
    [*CONSUMER_METRIC_LABELS, "exception_class"],
)

# Stall detection. The retry loop exits on its own once fetches keep failing,
# but a handler that never returns or a blocked event loop never reaches that
# check. These are served from the metrics thread, so their age keeps growing
# while the loop is stuck. Alert on time() minus the gauge.
CONSUMER_LAST_PROGRESS = Gauge(
    "nv_config_manager_nats_consumer_last_progress_timestamp_seconds",
    "Unix time the render consumer last completed a fetch, idle fetches included, "
    "or finished handling a message",
    CONSUMER_METRIC_LABELS,
)
CONSUMER_PROCESSING_STARTED = Gauge(
    "nv_config_manager_nats_consumer_processing_start_timestamp_seconds",
    "Unix time the render consumer started handling its current message, or 0 when idle",
    CONSUMER_METRIC_LABELS,
)
CONSUMER_PROCESSING_DURATION = Histogram(
    "nv_config_manager_nats_consumer_processing_duration_seconds",
    "Time the render consumer spent handling a message, whether it succeeded or failed",
    CONSUMER_METRIC_LABELS,
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200),
)
CONSUMER_LAST_NATS_SUCCESS = Gauge(
    "nv_config_manager_nats_consumer_last_nats_success_timestamp_seconds",
    "Unix time the render consumer last completed a fetch or consumer info lookup",
    CONSUMER_METRIC_LABELS,
)
NATS_FAILURE_CYCLE = "cycle"
NATS_FAILURE_CONSUMER_INFO = "consumer_info"
CONSUMER_NATS_FAILURES = Counter(
    "nv_config_manager_nats_consumer_nats_failures",
    "Failed render consumer cycles and consumer info lookups",
    [*CONSUMER_METRIC_LABELS, "operation"],
)
CONSUMER_NATS_RECONNECTS = Counter(
    "nv_config_manager_nats_consumer_nats_reconnects",
    "Times the render consumer's NATS connection was re-established",
    CONSUMER_METRIC_LABELS,
)


class PullConsumer:
    """Pull-based Nautobot NATS Event Consumer."""

    logger = get_logger(__name__, category=LogCategory.RENDER_EVENT)

    def __init__(
        self,
        stream: str,
        subject: str,
        queue_suffix: str,
        api_prefix: str = DEFAULT_NATS_API_PREFIX,
        consumer_name_key: str | None = None,
    ) -> None:
        """Initialize the consumer."""
        config = load_config()
        self.loop: AbstractEventLoop | None = None
        self.nats_conn: Client | None = None
        self.jetstream: JetStreamContext | None = None
        nats_config = config["nats"]
        default_queue = f"nv-config-manager-{queue_suffix}"
        self.queue = (
            nats_config.get(consumer_name_key, default_queue)
            if consumer_name_key
            else default_queue
        )
        self.stream = stream
        self.subject = subject
        self.api_prefix = api_prefix
        self.local_nats = nats_config.getboolean("local", fallback=False)
        self._consumed_stream_created: datetime | None = None
        self.dispatcher = EventDispatcher()
        self.running = False
        self._stop_requested = False
        self.namespace = os.getenv("NV_CONFIG_MANAGER_K8S_NAMESPACE", "unknown")
        self.metrics_refresh_interval = 15.0
        # The existing durable's limit, which is what JetStream enforces.
        self.max_deliver = CONSUMER_MAX_DELIVER
        for reason in (GIVE_UP_FAILED, GIVE_UP_LOCK):
            CONSUMER_GIVEN_UP.labels(self.queue, self.stream, self.namespace, reason)
        self._metric_labels = (self.queue, self.stream, self.namespace)
        # Export every series from startup so an alert never reads a missing one.
        CONSUMER_LAST_PROGRESS.labels(*self._metric_labels).set_to_current_time()
        CONSUMER_PROCESSING_STARTED.labels(*self._metric_labels).set(0)
        CONSUMER_PROCESSING_DURATION.labels(*self._metric_labels)
        CONSUMER_LAST_NATS_SUCCESS.labels(*self._metric_labels).set_to_current_time()
        for operation in (NATS_FAILURE_CYCLE, NATS_FAILURE_CONSUMER_INFO):
            CONSUMER_NATS_FAILURES.labels(*self._metric_labels, operation)
        CONSUMER_NATS_RECONNECTS.labels(*self._metric_labels)
        self._metrics_permission_warning_logged = False
        self._last_permission_error: Exception | None = None
        self._permission_guidance_logged: set[str] = set()

        # Flow control settings
        self.idle_wait = 1.0  # Wait time when no messages available
        self.error_backoff = 2.0  # Wait time after errors
        # Heartbeat interval for consumer health detection
        # Must be < FetchMaxWait/2 (default FetchMaxWait=5s, so heartbeat must be < 2.5s)
        self.heartbeat_interval = 1.0

        # Liveness. A broken connection can leave this loop retrying forever
        # without the process ever exiting, so the only trustworthy evidence
        # that the consumer still works is a round trip to the server. While
        # idle that is a fetch that completes; an idle queue is healthy. While a
        # handler runs the loop does not fetch, so the consumer info lookup the
        # metrics loop makes every metrics_refresh_interval stands in for it,
        # and a long config context batch does not restart the pod.
        #
        # Synchronous work in a handler blocks the event loop, and with it both
        # kinds of evidence, so the budget has to exceed the longest such
        # stretch. A message blocked for its whole ack wait is already
        # redelivered elsewhere, so that is the point where a stalled loop stops
        # being merely slow.
        self.liveness_timeout = float(
            os.getenv("CONSUMER_LIVENESS_TIMEOUT_SECONDS", str(CONSUMER_ACK_WAIT_SECONDS + 240))
        )
        if not math.isfinite(self.liveness_timeout):
            raise ValueError(
                f"CONSUMER_LIVENESS_TIMEOUT_SECONDS={self.liveness_timeout:g} must be a finite "
                "number of seconds, or a stalled consumer would never be restarted"
            )
        if self.liveness_timeout <= CONSUMER_ACK_WAIT_SECONDS:
            raise ValueError(
                f"CONSUMER_LIVENESS_TIMEOUT_SECONDS={self.liveness_timeout:g} must exceed the "
                f"consumer ack wait of {CONSUMER_ACK_WAIT_SECONDS}s, or a slow render would "
                "restart the pod before it finishes"
            )
        self._last_round_trip = time.monotonic()
        self._handler_started: float | None = None
        self._close_task: asyncio.Task[None] | None = None

    def run(self) -> None:
        """Run the consumer."""
        try:
            self.loop = asyncio.get_running_loop()
        except RuntimeError:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)

        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            self.loop.add_signal_handler(sig, self._clean_exit)

        try:
            self.loop.run_until_complete(self.main())
        finally:
            # A shutdown closes the connection from its own task. Let it finish,
            # or the cleanup below would cancel it before the connection closed.
            if self._close_task is not None and not self.loop.is_closed():
                try:
                    self.loop.run_until_complete(self._close_task)
                except Exception as e:
                    self.logger.warning("Error closing NATS connection: %s", str(e))
            # Clean up any remaining tasks before closing the loop
            try:
                # Only get pending tasks if the loop is still running
                if not self.loop.is_closed():
                    pending_tasks = [
                        task for task in asyncio.all_tasks(self.loop) if not task.done()
                    ]
                    for task in pending_tasks:
                        task.cancel()
                    # Wait for them to complete cancellation
                    self.loop.run_until_complete(
                        asyncio.gather(*pending_tasks, return_exceptions=True)
                    )
            except Exception as e:
                self.logger.warning("Error during task cleanup: %s", str(e))
            finally:
                # Close the loop if it's not already closed
                if not self.loop.is_closed():
                    self.loop.close()

    async def message_handler(self, msg: Msg) -> None:
        """Callback to process NATS message."""
        raise NotImplementedError("Consumer classes must implement message_handler.")

    async def can_process_message(self) -> bool:
        """Check if the consumer is ready to process another message.

        Override this in subclasses to implement custom flow control logic.
        """
        return True

    def _record_round_trip(self) -> None:
        """Note a completed fetch, or a consumer info lookup made while a handler runs."""
        self._last_round_trip = time.monotonic()

    def _record_fetch(self) -> None:
        """Note a completed fetch, which is both a round trip and consumer progress."""
        self._record_round_trip()
        CONSUMER_LAST_PROGRESS.labels(*self._metric_labels).set_to_current_time()
        CONSUMER_LAST_NATS_SUCCESS.labels(*self._metric_labels).set_to_current_time()

    def liveness(self) -> tuple[bool, str]:
        """Report whether a server round trip has completed recently enough."""
        stalled_for = time.monotonic() - self._last_round_trip
        if stalled_for > self.liveness_timeout:
            return False, (
                f"no successful fetch or consumer info for {stalled_for:.0f}s "
                f"(limit {self.liveness_timeout:.0f}s)"
            )
        return True, f"last successful fetch or consumer info {stalled_for:.0f}s ago"

    async def ack(self, msg: Msg) -> None:
        """Acknowledge a message with resilient error handling."""
        try:
            await msg.ack()
        except nats.errors.NoRespondersError:
            self.logger.warning(
                "No responders available for ack (likely during shutdown), treating as success"
            )
        except Exception as e:
            self.logger.error("Error acknowledging message: %s", str(e))
            raise

    async def nak(self, msg: Msg, delay: int | None = None) -> None:
        """Negative acknowledge a message with resilient error handling."""
        try:
            await msg.nak(delay=delay)
        except nats.errors.NoRespondersError:
            self.logger.warning(
                "No responders available for nak (likely during shutdown), ignoring"
            )
        except Exception as e:
            self.logger.error("Error nacking message: %s", str(e))
            raise

    async def term(self, msg: Msg) -> bool:
        """Stop redelivery of a message with resilient error handling.

        Returns whether the termination was sent; ``False`` means it was skipped
        because no responders were available.
        """
        try:
            await msg.term()
        except nats.errors.NoRespondersError:
            self.logger.warning(
                "No responders available for term (likely during shutdown), ignoring"
            )
            return False
        except Exception as e:
            self.logger.error("Error terminating message: %s", str(e))
            raise
        return True

    async def main(self) -> None:
        """Connect to NATS and start the pull consumer loop."""

        async def closed_cb() -> None:
            self.logger.info("NATS connection is closed.")

        async def error_cb(exc: Exception) -> None:
            if is_nats_permissions_error(exc):
                self._last_permission_error = exc
                self._log_permission_error_once(
                    "consumer-api",
                    "NATS denied an operation for consumer %s on stream %s. "
                    "Verify publish access to these exact imported API subjects: %s",
                    self.queue,
                    self.stream,
                    consumer_api_subjects(self.api_prefix, self.stream, self.queue),
                )
                return
            self.logger.error("Unhandled NATS error", exc_info=exc)

        async def disconnected_cb() -> None:
            self.logger.warning("NATS connection disconnected.")

        async def reconnected_cb() -> None:
            CONSUMER_NATS_RECONNECTS.labels(*self._metric_labels).inc()
            self.logger.warning("NATS connection reconnected.")

        self.nats_conn = await nats_connection(
            closed_cb=closed_cb,
            error_cb=error_cb,
            disconnected_cb=disconnected_cb,
            reconnected_cb=reconnected_cb,
        )
        if self._stop_requested:
            await self.nats_conn.close()
            return
        self.logger.info("Consumer %s connected to NATS.", self.queue)

        # Register connection with manager for sharing with publishers
        connection_manager = NATSConnectionManager()
        connection_manager.set_connection(self.nats_conn)

        self.jetstream = self.nats_conn.jetstream(prefix=self.api_prefix)

        # Run the pull consumer loop
        await self._run_pull_consumer()

    def _log_permission_error_once(self, operation: str, message: str, *args: object) -> None:
        """Log actionable permission guidance once per operation and process."""
        if operation in self._permission_guidance_logged:
            return
        self._permission_guidance_logged.add(operation)
        self.logger.error(message, *args)

    async def _run_pull_consumer(self) -> None:
        """Run the pull consumer with automatic recreation if needed.

        Raises once cycles keep failing past the liveness budget, so the process
        exits and is restarted instead of retrying on a connection that is not
        coming back. A loop that is blocked, or a handler that never returns,
        does not reach this check.
        """
        if self.nats_conn is None or self.jetstream is None:
            self.logger.error("NATS connection or JetStream is None, cannot run consumer")
            return

        self.running = True

        metrics_task = asyncio.create_task(self._record_consumer_metrics_loop())
        try:
            while self.running and not self.nats_conn.is_closed:
                try:
                    await self._run_consumer_cycle()
                except asyncio.CancelledError:
                    self.logger.info("Pull consumer cancelled, shutting down")
                    break
                except Exception as e:
                    self.logger.warning(
                        "Consumer %s cycle failed, recreating: %s", self.queue, str(e)
                    )
                    CONSUMER_NATS_FAILURES.labels(*self._metric_labels, NATS_FAILURE_CYCLE).inc()
                    stream_missing = (
                        isinstance(e, NotFoundError) and e.err_code == STREAM_NOT_FOUND_ERR_CODE
                    )
                    if stream_missing and self.local_nats:
                        # The server answered, so the connection works. Recover in
                        # this process: a restart would forget which stream it last
                        # consumed, and its new durable would skip events already
                        # stored in the re-created stream.
                        self._record_round_trip()
                    live, detail = self.liveness()
                    if not live:
                        raise RuntimeError(
                            f"Consumer {self.queue} is exiting to be restarted: {detail}"
                        ) from e
                    if stream_missing:
                        await self._recreate_missing_stream()
                    await asyncio.sleep(self.error_backoff)
        finally:
            self.running = False
            metrics_task.cancel()
            await asyncio.gather(metrics_task, return_exceptions=True)

    async def _recreate_missing_stream(self) -> None:
        """Re-create this consumer's stream on bundled NATS after it was lost.

        Bundled NATS can come back without its JetStream state, and the
        connection reconnects without re-running startup stream setup.
        """
        if self.nats_conn is None:
            return
        try:
            created = await ensure_local_streams(self.nats_conn, streams=[self.stream])
        except Exception as e:
            self.logger.error("Could not re-create missing stream %s: %s", self.stream, str(e))
            return
        if created:
            self.logger.warning(
                "Stream %s was missing on bundled NATS and has been re-created. "
                "Messages published while it was missing were not stored.",
                self.stream,
            )

    def _record_consumer_metrics(self, consumer_info: ConsumerInfo) -> None:
        """Record the current state of this process's fixed durable consumer."""
        labels = (self.queue, self.stream, self.namespace)
        CONSUMER_PENDING.labels(*labels).set(consumer_info.num_pending or 0)
        CONSUMER_ACK_PENDING.labels(*labels).set(consumer_info.num_ack_pending or 0)
        CONSUMER_REDELIVERED.labels(*labels).set(consumer_info.num_redelivered or 0)
        CONSUMER_WAITING.labels(*labels).set(consumer_info.num_waiting or 0)

    def _remove_consumer_metrics(self) -> None:
        """Remove values that are no longer known to represent the consumer."""
        labels = (self.queue, self.stream, self.namespace)
        for metric in (
            CONSUMER_PENDING,
            CONSUMER_ACK_PENDING,
            CONSUMER_REDELIVERED,
            CONSUMER_WAITING,
        ):
            try:
                metric.remove(*labels)
            except KeyError:
                # The lookup can fail before this process has recorded its first sample.
                pass

    async def _record_consumer_metrics_loop(self) -> None:
        """Periodically export consumer state through the render metrics endpoint."""
        if self.jetstream is None:
            return

        while self.running and self.nats_conn and not self.nats_conn.is_closed:
            try:
                consumer_info = await self.jetstream.consumer_info(self.stream, self.queue)
                CONSUMER_LAST_NATS_SUCCESS.labels(*self._metric_labels).set_to_current_time()
                if self._handler_started is not None:
                    self._record_round_trip()
                self._record_consumer_metrics(consumer_info)
                # Administrators can edit the limit without restarting the consumer.
                self._cache_max_deliver(consumer_info)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # Metrics collection must never interrupt message processing.
                self._remove_consumer_metrics()
                CONSUMER_NATS_FAILURES.labels(
                    *self._metric_labels, NATS_FAILURE_CONSUMER_INFO
                ).inc()
                if is_nats_permissions_error(e):
                    if not self._metrics_permission_warning_logged:
                        self.logger.error(
                            "NATS denied consumer metrics lookup. Ask the NATS administrator "
                            "to grant publish access to %s",
                            f"{self.api_prefix}.CONSUMER.INFO.{self.stream}.{self.queue}",
                        )
                        self._metrics_permission_warning_logged = True
                else:
                    self.logger.warning(
                        "Could not refresh metrics for consumer %s: %s", self.queue, str(e)
                    )
            await asyncio.sleep(self.metrics_refresh_interval)

    async def _run_consumer_cycle(self) -> None:
        """Ensure the fixed durable exists, bind to it, and process messages."""
        await self._ensure_consumer_exists()

        if self.jetstream is None:
            raise RuntimeError("JetStream context is None")

        # Binding with an explicit stream avoids the unexported
        # $JS.API.STREAM.NAMES lookup on cross-account imports.
        pull_subscription = await self.jetstream.pull_subscribe_bind(
            consumer=self.queue, stream=self.stream
        )

        self.logger.info("Pull subscription created for consumer %s", self.queue)

        try:
            # Message processing loop
            while self.running and self.nats_conn and not self.nats_conn.is_closed:
                if not await self.can_process_message():
                    await asyncio.sleep(self.idle_wait)
                    continue

                try:
                    # Use heartbeat to detect consumer deletion automatically.
                    # If consumer is deleted, heartbeats will stop and fetch will
                    # raise an exception after missing heartbeats. Any exception
                    # during fetch indicates we should recreate the consumer.
                    msgs = await pull_subscription.fetch(batch=1, heartbeat=self.heartbeat_interval)
                    self._record_fetch()
                    if msgs:
                        await self._resilient_message_handler(msgs[0])
                    else:
                        await asyncio.sleep(self.idle_wait)
                except FetchTimeoutError:
                    # Heartbeats were fine, but no messages were received
                    self._record_fetch()
                    await asyncio.sleep(self.idle_wait)
                except Exception as e:
                    # Any exception during fetch (timeouts, heartbeat failures,
                    # consumer deletions, etc.) should trigger consumer recreation
                    self.logger.warning(
                        "Fetch error for consumer %s, recreating: %s",
                        self.queue,
                        str(e),
                    )
                    raise
        finally:
            try:
                await pull_subscription.unsubscribe()
            except Exception as e:
                self.logger.warning("Error unsubscribing: %s", str(e))

    async def _ensure_consumer_exists(self) -> None:
        """Create the fixed durable when it does not exist."""
        if self.jetstream is None:
            raise RuntimeError("JetStream context is None")

        stream_created = await self._local_stream_created()
        try:
            self._last_permission_error = None
            existing = await self.jetstream.consumer_info(self.stream, self.queue)
            self.logger.info("Consumer %s already exists", self.queue)
        except NotFoundError:
            config = self._consumer_config(self._missing_durable_deliver_policy(stream_created))
            try:
                self._last_permission_error = None
                await self.jetstream.add_consumer(
                    stream=self.stream,
                    config=config,
                )
            except Exception as e:
                if is_nats_permissions_error(e) or self._last_permission_error is not None:
                    self._log_permission_error_once(
                        "create",
                        "NATS denied creation of missing consumer %s. %s",
                        self.queue,
                        provision_consumer_request(
                            self.api_prefix, self.stream, self.queue, self.subject
                        ),
                    )
                raise
            self.max_deliver = CONSUMER_MAX_DELIVER
            self.logger.info("Consumer %s created successfully", self.queue)
        except Exception as e:
            if is_nats_permissions_error(e) or self._last_permission_error is not None:
                self._log_permission_error_once(
                    "info",
                    "NATS denied lookup of consumer %s. Ask the NATS administrator to grant "
                    "publish access to %s",
                    self.queue,
                    f"{self.api_prefix}.CONSUMER.INFO.{self.stream}.{self.queue}",
                )
            raise
        else:
            self._cache_max_deliver(existing)
            mismatches = self._consumer_configuration_mismatches(existing)
            if mismatches:
                self.logger.warning(
                    "Consumer %s configuration differs from the render runtime: %s. %s",
                    self.queue,
                    "; ".join(mismatches),
                    update_consumer_request(self.stream, self.queue, self.subject),
                )
        self._consumed_stream_created = stream_created

    async def _local_stream_created(self) -> datetime | None:
        """Return when the bundled stream was created, or None when NATS is not local."""
        if not self.local_nats or self.jetstream is None:
            return None
        return (await self.jetstream.stream_info(self.stream)).created

    def _missing_durable_deliver_policy(self, stream_created: datetime | None) -> DeliverPolicy:
        """Choose where a missing durable starts in the stream."""
        # A durable is deleted with its stream. Everything in a stream re-created since this
        # process last consumed was published after the loss, possibly before any durable
        # existed, whichever process re-created it.
        if stream_created is not None and self._consumed_stream_created not in (
            None,
            stream_created,
        ):
            return DeliverPolicy.ALL
        return DeliverPolicy.NEW

    def _consumer_config(self, deliver_policy: DeliverPolicy) -> ConsumerConfig:
        """Build this process's fixed durable configuration."""
        return ConsumerConfig(
            deliver_policy=deliver_policy,
            ack_policy=AckPolicy.EXPLICIT,
            ack_wait=CONSUMER_ACK_WAIT_SECONDS,
            durable_name=self.queue,
            filter_subject=self.subject,
            max_deliver=CONSUMER_MAX_DELIVER,
        )

    def _consumer_configuration_mismatches(self, existing: ConsumerInfo) -> list[str]:
        """Return behavior-affecting differences from the runtime's consumer settings."""
        config = existing.config
        mismatches = []
        if config.durable_name != self.queue:
            mismatches.append(f"durable_name={config.durable_name!r} expected {self.queue!r}")
        if config.filter_subject != self.subject:
            mismatches.append(f"filter_subject={config.filter_subject!r} expected {self.subject!r}")
        if config.ack_policy != AckPolicy.EXPLICIT:
            mismatches.append(
                f"ack_policy={getattr(config.ack_policy, 'value', None)!r} "
                f"expected {AckPolicy.EXPLICIT.value!r}"
            )
        if config.ack_wait != CONSUMER_ACK_WAIT_SECONDS:
            mismatches.append(f"ack_wait={config.ack_wait!r} expected {CONSUMER_ACK_WAIT_SECONDS}")
        if config.max_deliver != CONSUMER_MAX_DELIVER:
            mismatches.append(f"max_deliver={config.max_deliver!r} expected {CONSUMER_MAX_DELIVER}")
        return mismatches

    def _cache_max_deliver(self, consumer_info: ConsumerInfo) -> None:
        """Track the durable's delivery limit, which is what JetStream enforces."""
        max_deliver = consumer_info.config.max_deliver
        if max_deliver is None:
            self.max_deliver = -1
        elif isinstance(max_deliver, int):
            self.max_deliver = max_deliver

    async def _resilient_message_handler(self, msg: Msg) -> None:
        """Wrapper around message_handler with additional error handling."""
        self._handler_started = time.monotonic()
        CONSUMER_PROCESSING_STARTED.labels(*self._metric_labels).set_to_current_time()
        try:
            await self.message_handler(msg)
        except Exception as e:
            self.logger.error("Error in message handler: %s", str(e), exc_info=e)
            # Don't bubble up since these are processing errors, not consumer errors
            try:
                await self._retry_or_give_up(
                    msg, f"message on consumer {self.queue}", "every delivery failed", e
                )
            except Exception as nak_error:
                self.logger.error("Failed to nak message after handler error: %s", str(nak_error))
        finally:
            CONSUMER_PROCESSING_DURATION.labels(*self._metric_labels).observe(
                time.monotonic() - self._handler_started
            )
            CONSUMER_PROCESSING_STARTED.labels(*self._metric_labels).set(0)
            CONSUMER_LAST_PROGRESS.labels(*self._metric_labels).set_to_current_time()
            self._handler_started = None

    async def _retry_or_give_up(
        self, msg: Msg, subject: str, reason: str, error: BaseException | None = None
    ) -> None:
        """Redeliver a failed message with backoff, or drop it on its last delivery."""
        if _is_last_delivery(msg, self.max_deliver):
            await self._give_up(msg, subject, reason, GIVE_UP_FAILED, error)
        else:
            await self.nak(msg, delay=_retry_delay(msg))

    async def _give_up(
        self,
        msg: Msg,
        subject: str,
        reason: str,
        metric_reason: str,
        error: BaseException | None = None,
    ) -> None:
        """Drop a message JetStream will not redeliver.

        ``error`` is the failure of the last delivery, when there was one.

        A failed termination is logged rather than raised: JetStream will not
        redeliver the message anyway, and raising would make the caller give up
        on it again under another reason.

        A device's queued flag needs no cleanup here: it expires within
        QUEUED_FLAG_TTL_SECONDS, after which the next change queues a new render.
        """
        self.logger.error(
            "Giving up on %s after %d deliveries: %s",
            subject,
            self.max_deliver,
            reason,
        )
        try:
            terminated = await self.term(msg)
        except Exception:  # pylint: disable=broad-exception-caught
            return
        if terminated:
            CONSUMER_GIVEN_UP.labels(self.queue, self.stream, self.namespace, metric_reason).inc()
            if error is not None:
                CONSUMER_GIVEN_UP_BY_CAUSE.labels(
                    self.queue, self.stream, self.namespace, render_failure_class(error)
                ).inc()

    async def _drain_active_handler(self) -> None:
        """Give the message being handled time to finish before the connection closes.

        A render that completes after its connection is closed cannot
        acknowledge its message, so JetStream delivers work that is already
        done a second time. The fetch loop stops on its own once ``running``
        is false, so only the handler in flight is waited for.
        """
        if self._handler_started is None:
            return
        self.logger.info("Waiting for the message being handled before closing NATS")
        deadline = time.monotonic() + SHUTDOWN_DRAIN_SECONDS
        while self._handler_started is not None and time.monotonic() < deadline:
            await asyncio.sleep(SHUTDOWN_DRAIN_POLL_SECONDS)
        if self._handler_started is not None:
            self.logger.warning(
                "Message still being handled after %.0fs, closing NATS; it will be redelivered",
                SHUTDOWN_DRAIN_SECONDS,
            )

    def _clean_exit(self) -> None:
        """Stop fetching, let the active handler finish, then close the connection to NATS."""
        self.logger.info("Received shutdown signal, initiating clean exit...")
        self.running = False
        self._stop_requested = True

        async def close_connection() -> None:
            await self._drain_active_handler()
            #
            # This quells "returning true from eof_received() has no"
            # effect when using ssl". Ref: asyncio/sslproto.py:_call_eof_received()
            old_asyncio_loglevel = asyncio.log.logger.level
            asyncio.log.logger.setLevel(logging.ERROR)

            try:
                if self.nats_conn and not self.nats_conn.is_closed:
                    # Clear the shared connections before closing
                    nats_manager = NATSConnectionManager()
                    nats_manager.clear_connection()

                    await self.nats_conn.close()
                    self.logger.info("NATS connection closed successfully")
            except ssl.SSLError:
                # This has been occasionally seen during shutdown.
                self.logger.debug(
                    "SSL error during NATS connection close (expected during shutdown)"
                )
            except Exception as e:
                self.logger.warning("Error closing NATS connection: %s", str(e))

            #
            # This is almost certainly pointless since we've closed the NATS connection
            # at this point, but it can't hurt.
            asyncio.log.logger.setLevel(old_asyncio_loglevel)

        # Closing the NATS connection will stop the subscriber task
        if self._close_task is None and self.loop and not self.loop.is_closed():
            try:
                self._close_task = self.loop.create_task(close_connection())
            except RuntimeError as e:
                self.logger.warning("Could not schedule close_connection task: %s", str(e))


class PullDCIMConsumer(PullConsumer):
    """Pull-based consumer for provider-neutral DCIM change events."""

    def __init__(self) -> None:
        """Initialize a DCIM change-event consumer."""
        stream, subject = nats_dcim_change_config()
        api_prefix = nats_nautobot_api_prefix()
        super().__init__(
            stream=stream,
            subject=subject,
            queue_suffix="dcim",
            api_prefix=api_prefix,
            consumer_name_key="nautobot_consumer_name",
        )

    async def message_handler(self, msg: Msg) -> None:
        """Normalize and process one provider change event."""
        try:
            event = normalize_dcim_event(json.loads(msg.data.decode()))
            await self.dispatcher.dcim_event_dispatch(event, event_key=_event_key(msg))
            # Only acknowledge if processing succeeded
            await self.ack(msg)
        except DeviceNotEnabledError:
            # No need to redeliver render exceptions, they won't succeed on retry
            await self.ack(msg)
        except Exception as e:
            self.logger.error("Error processing nautobot message", exc_info=e)
            await self._retry_or_give_up(msg, "DCIM change event", "every delivery failed", e)


class PullNautobotConsumer(PullConsumer):
    """Compatibility consumer for the historical Nautobot-only configuration."""

    def __init__(self) -> None:
        """Initialize a legacy Nautobot changelog consumer."""
        stream, subject = nats_nautobot_change_config()
        api_prefix = nats_nautobot_api_prefix()
        super().__init__(
            stream=stream,
            subject=subject,
            queue_suffix="nautobot",
            api_prefix=api_prefix,
            consumer_name_key="nautobot_consumer_name",
        )

    async def message_handler(self, msg: Msg) -> None:
        """Normalize and process a legacy Nautobot changelog message."""
        try:
            event = normalize_dcim_event(json.loads(msg.data.decode()))
            await self.dispatcher.dcim_event_dispatch(event, event_key=_event_key(msg))
            await self.ack(msg)
        except DeviceNotEnabledError:
            await self.ack(msg)
        except Exception as e:
            self.logger.error("Error processing legacy DCIM message", exc_info=e)
            await self._retry_or_give_up(
                msg, "legacy DCIM change event", "every delivery failed", e
            )


class PullDeviceChangeConsumer(PullConsumer):
    """Pull-based consumer for configured render-triggering changes."""

    def __init__(self) -> None:
        """Initialize a render-triggering change consumer."""
        stream, subject = nats_render_change_config()
        api_prefix = nats_config_manager_api_prefix()
        super().__init__(
            stream=stream,
            subject=subject,
            queue_suffix="device",
            api_prefix=api_prefix,
            consumer_name_key="config_manager_consumer_name",
        )

    async def message_handler(self, msg: Msg) -> None:
        """Process a device change triggered render."""
        data = json.loads(msg.data.decode())
        device_id = data["device_id"]

        lock = await create_lock(device_id, blocking=False)
        acquired = await lock.acquire()
        if not acquired:
            if _is_last_delivery(msg, self.max_deliver):
                await self._give_up(
                    msg, f"render for {device_id}", "it never won the device lock", GIVE_UP_LOCK
                )
                return
            self.logger.info("Another process owns the lock for %s, nacking.", device_id)
            await self.nak(msg, delay=_lock_retry_delay(msg))
            return
        try:
            # Clear the queued flag only after successfully acquiring the lock
            await clear_queued(device_id, token=data.get("queue_claim_token"))
            superseded = await superseded_by_newer_request(device_id, data.get("@timestamp"))
            # Dispatch is now async, so we can await it directly
            await self.dispatcher.nautobot_change_dispatch(data, superseded=superseded)
            await self.ack(msg)
        except (FilterException, RenderException):
            # No need to redeliver render exceptions, they won't succeed on retry
            await self.ack(msg)
        except Exception as e:
            self.logger.error("Error processing device change message: %s", data, exc_info=e)
            await self._retry_or_give_up(msg, f"render for {device_id}", "every delivery failed", e)
        finally:
            try:
                await lock.release()
            except Exception as e:
                self.logger.error("Error releasing lock for %s", device_id, exc_info=e)


def _num_delivered(msg: Msg) -> int | None:
    """Return how many times JetStream has delivered this message."""
    try:
        delivered = msg.metadata.num_delivered
    except Exception:  # pylint: disable=broad-exception-caught
        # Not a JetStream message, so there is no delivery count.
        return None
    return delivered if isinstance(delivered, int) else None


def _event_key(msg: Msg) -> str | None:
    """Identify a stored message across its redeliveries.

    The stream sequence is the same on every delivery. The stored timestamp
    keeps a re-created stream, whose sequences start over, from matching an
    earlier stream's messages.
    """
    try:
        metadata = msg.metadata
        stream, sequence, stored = metadata.stream, metadata.sequence.stream, metadata.timestamp
    except Exception:  # pylint: disable=broad-exception-caught
        # Not a JetStream message, so there is nothing to identify it by.
        return None
    if (
        not isinstance(stream, str)
        or not isinstance(sequence, int)
        or not isinstance(stored, datetime)
    ):
        return None
    identity = f"{stream}:{sequence}:{stored.isoformat()}"
    return hashlib.sha256(identity.encode()).hexdigest()


def _is_last_delivery(msg: Msg, max_deliver: int) -> bool:
    """Return whether JetStream will not deliver this message again."""
    delivered = _num_delivered(msg)
    return max_deliver > 0 and delivered is not None and delivered >= max_deliver


def _retry_delay(msg: Msg) -> int:
    """Return how long to wait before redelivering a message that failed."""
    attempt = _num_delivered(msg) or 1
    return min(1 << min(attempt - 1, 6), RETRY_BACKOFF_MAX_SECONDS)


def _lock_retry_delay(msg: Msg) -> int:
    """Return how long to wait before retrying a message that lost the device lock."""
    attempt = _num_delivered(msg) or 1
    return min(LOCK_RETRY_INITIAL_SECONDS << min(attempt - 1, 3), LOCK_RETRY_MAX_SECONDS)


def main() -> None:
    """Entry point for the pull consumer."""
    # Start Prometheus Server
    start_http_server(8000)

    restart_on_config_change()

    consumer: PullConsumer
    consumer_name = os.getenv("NATS_CONSUMER")
    if consumer_name == "dcim":
        consumer = PullDCIMConsumer()
    elif consumer_name == "nautobot":
        consumer = PullNautobotConsumer()
    elif consumer_name == "device":
        consumer = PullDeviceChangeConsumer()
    else:
        raise NotImplementedError(f"No consumer implemented for {consumer_name}.")

    consumer.run()
    get_logger(__name__, category=LogCategory.RENDER_EVENT).info("Exiting...")


if __name__ == "__main__":
    main()
