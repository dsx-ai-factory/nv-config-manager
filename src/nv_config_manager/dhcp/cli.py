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
"""CLI commands for DHCP ConfGen."""

# pylint: disable=too-many-arguments
import asyncio
import copy
import hashlib
import ipaddress
import json
import math
import os
import re
import signal
import sys
import time
from collections.abc import Awaitable, Coroutine
from configparser import ConfigParser
from pathlib import Path
from traceback import format_tb
from types import TracebackType
from typing import Any

import click
from aiohttp import ClientConnectionError, ClientError, ClientResponseError
from prometheus_client import start_http_server

from nv_config_manager.common.config.loader import load_config
from nv_config_manager.common.config_watch import restart_on_config_change
from nv_config_manager.common.log import (
    LogCategory,
    configure_logging,
    escape_log_newlines,
    get_logger,
)
from nv_config_manager.dcim import (
    DCIMClient,
    DCIMConnectivityError,
    DCIMReadCancelledError,
    dcim_client_session,
)
from nv_config_manager.dhcp.config_hash import write_expected_config_hash
from nv_config_manager.dhcp.heartbeat import (
    DEFAULT_HEARTBEAT_FILE,
    DEFAULT_MAX_AGE_SECONDS,
    age_is_fresh,
    heartbeat_age_seconds,
    heartbeat_path,
    record_heartbeat_max_age,
    record_successful_reconciliation,
    recorded_heartbeat_max_age,
    touch_heartbeat,
)
from nv_config_manager.dhcp.kea import KeaClient, KeaException
from nv_config_manager.dhcp.kea_dhcp_confgen import generate_config, inject_lease_db_config
from nv_config_manager.dhcp.metrics import (
    DHCP_CACHE_REFRESH_ERRORS,
    DHCP_CONFIG_HASH_MISMATCHES,
    DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP,
    DHCP_QUERY_ERRORS,
    DHCP_SYNC_FAILURES,
    QueryErrorType,
    SyncOperation,
    SyncState,
    initialize_refresh_metrics,
    initialize_sync_metrics,
)
from nv_config_manager.dhcp.redis import RedisClient
from nv_config_manager.dhcp.settings import sync_setting

configure_logging(service="dhcp")
logger = get_logger(__name__, category=LogCategory.DHCP)

# Port each confgen process serves its Prometheus registry on. The metrics below
# are incremented in-process, and neither command serves other HTTP traffic, so
# without an exporter here they are unreachable -- the /metrics endpoint in
# dhcp/api.py runs in a different container with its own registry.
#
# config-sync-v4 and config-refresh-v4 live in separate Deployments, so they can
# share one port. Not the 8000 used elsewhere in the repo: every container in the
# DHCP pod shares one network namespace, and kea already binds 8000 (plus 67,
# 9000, 9090 and the stork agent port). Changing this requires matching updates
# to the containerPorts in dhcp.yaml, the PodMonitor endpoints in monitoring.yaml,
# and the Prometheus ingress allow-list in network-policy.yaml;
# test_confgen_metrics_port_is_scrapeable fails if they drift apart.
CONFGEN_METRICS_PORT = 9091
CONFGEN_METRICS_PORT_V6 = 9092

# Bounded timeouts for the reconcile loop's dependency calls so a hung Redis or
# Kea request can never suspend the event loop indefinitely (which would freeze
# the heartbeat). On timeout the call raises TimeoutError, which the loop treats
# as a recoverable error: it is logged/counted but the heartbeat still advances.
# Prefer INI settings; deprecated 1.x environment fallbacks are resolved at use.
REDIS_OP_TIMEOUT_SECONDS = 10.0
KEA_OP_TIMEOUT_SECONDS = 15.0

# One monitoring iteration runs a Redis read and up to three Kea calls (drift
# hash check, apply, verify), each under its own deadline. Between two touches
# the loop also sleeps for the refresh interval. The slack covers scheduling
# jitter only.
_KEA_CALLS_PER_SYNC_ITERATION = 3
_HEARTBEAT_SLACK_SECONDS = 20.0

# The client already retries each cancelled request. A cycle-level attempt
# re-reads the whole inventory, so one extra is the useful maximum: it usually
# lands after the replica's replay burst and saves a whole refresh_interval of
# staleness. Once the attempts are spent the cycle is skipped, so the cost of
# giving up early is bounded by refresh_interval.
CANCELLED_READ_ATTEMPTS = 2
CANCELLED_READ_RETRY_DELAY_SECONDS = 5.0

# The startup apply retries a fixed in-memory payload, so it must be bounded: a
# config KEA deterministically rejects (config-set returns non-zero, surfacing
# as KeaException) fails identically on every attempt, and an unbounded retry
# would spin at 1Hz forever without ever re-reading Redis -- so even publishing
# a corrected config could not recover it. On exhaustion the loop hands off to
# the monitoring loop, which re-reads Redis every interval and therefore does
# pick up a correction. Sized to cover a Kea container that is slow to start.
STARTUP_APPLY_ATTEMPTS = 30

# Bound + redact dependency-error text so a Redis/PostgreSQL exception that
# embeds a DSN or password= assignment cannot leak credentials into logs.
_MAX_ERROR_CHARS = 300
# `*` also redacts DSNs with an empty username, including Redis, alongside
# PostgreSQL user/password connections.
#
# The password run deliberately allows `@`: a password containing one is legal
# in a DSN, and excluding `@` here would stop the match at the first one and
# redact only the leading fragment -- leaving most of the secret in the log
# while still satisfying a `secret not in text` assertion. Greedy matching
# therefore backtracks to the LAST `@`, which is the userinfo/host boundary.
# `/` and whitespace stay excluded so the run cannot escape its own DSN.
_DSN_USERINFO_RE = re.compile(r"(://[^:/@\s]*):([^/\s]+)@")
# The key may be quoted, because a rejected KEA config is JSON and reaches this
# as `"password": "..."`. The quotes are matched independently rather than as a
# balanced pair: over-redacting malformed input is harmless, whereas requiring
# symmetry lets `password": "..."` through. The value alternation takes a quoted
# string before a bare run so a secret containing spaces is consumed whole.
# Quoted values allow escaped characters (including \") so a JSON fragment
# like `"password": "a\"secret"` is consumed whole rather than stopping at
# the escaped quote and leaking the rest.
_PASSWORD_ASSIGN_RE = re.compile(
    r"""(?i)
    (["']?(?:password|passwd|pwd|secret)["']?\s*[:=]\s*)
    (?:
        "(?:\\.|[^"\\])*"
        |
        '(?:\\.|[^'\\])*'
        |
        \S+
    )
    """,
    re.VERBOSE,
)


def _redact_secrets(text: str) -> str:
    """Strip DSN userinfo and ``password=`` style assignments from ``text``."""
    text = _DSN_USERINFO_RE.sub(r"\1:<redacted>@", text)
    return _PASSWORD_ASSIGN_RE.sub(r"\1<redacted>", text)


def _safe_error_text(error: BaseException | str) -> str:
    """Return a log-safe, bounded error string with credentials stripped.

    Accepts a message as well as an exception because KEA reports a validation
    rejection as a returned error string rather than by raising.
    """
    raw = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    text = _redact_secrets(escape_log_newlines(raw))
    if len(text) > _MAX_ERROR_CHARS:
        return text[:_MAX_ERROR_CHARS] + "…"
    return text


def _config_fingerprint(config: dict[str, Any] | None) -> str:
    """Return a short, log-safe fingerprint of a KEA config.

    Used only for pre-apply Redis-content drift logs, when KEA has not yet
    hashed the new desired config. Apply decisions use KEA's native
    ``config-hash-get`` / ``config-set`` hashes. Only the truncated digest is
    ever logged, never the config body.
    """
    if config is None:
        return "none"
    digest = hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode())
    return digest.hexdigest()[:12]


def _log_sync_state(state: str, message: str, ip_version: int, **fields: Any) -> None:
    """Emit a structured reconcile-loop log line tagged with ``sync_state``.

    ``fields`` must only contain non-secret values (e.g. config hashes); never
    pass database credentials or full ``config-get`` responses. Values are
    newline-escaped to keep structured fields free of log-forging characters.
    """
    extra = {
        "sync_state": state,
        "ip_version": ip_version,
        **{key: escape_log_newlines(value) for key, value in fields.items()},
    }
    logger.info(message, extra=extra)


def _record_sync_failure(operation: str, ip_version: int, error: BaseException | str) -> None:
    """Count a reconcile/apply failure and emit a ``dependency-error`` log line.

    Increments the failure counter for ``operation`` and logs the operation and
    a redacted, bounded error string. Redis/PostgreSQL exceptions can embed a
    DSN or password; those are stripped before the record reaches the pipeline.
    """
    DHCP_SYNC_FAILURES.labels(operation=operation, ip_version=str(ip_version)).inc()
    logger.error(
        "DHCP sync dependency error during %s",
        operation,
        extra={
            "sync_state": SyncState.DEPENDENCY_ERROR,
            "operation": operation,
            "ip_version": ip_version,
            "error": _safe_error_text(error),
        },
    )


async def _track_sync_operation[T](
    operation: str,
    ip_version: int,
    awaitable: Awaitable[T],
) -> T:
    """Await ``awaitable``, recording a labeled failure before re-raising."""
    try:
        return await awaitable
    except DCIMReadCancelledError:
        # The refresh loop retries or skips the cycle and counts that itself;
        # recording it here would log an error for a read a retry recovers.
        raise
    except Exception as exc:
        _record_sync_failure(operation, ip_version, exc)
        raise


def _dcim_was_unavailable(exc: BaseException) -> bool:
    """Return whether a config-generation failure means the DCIM was briefly unreachable.

    Server errors count even though the DCIM client never retries a 500: a DCIM
    whose database is failing over answers 500 until a replica is promoted, and
    a read one refresh interval later succeeds. A 4xx or data that fails
    validation fails the same way every cycle, so those are not included.
    """
    if isinstance(exc, DCIMConnectivityError | TimeoutError | ClientConnectionError):
        return True
    return isinstance(exc, ClientResponseError) and exc.status >= 500


def _inject_lease_db_config_tracked(config: dict[str, Any], ip_version: int) -> dict[str, Any]:
    """Inject the PostgreSQL lease-DB config, recording a ``postgres`` failure."""
    try:
        return inject_lease_db_config(config, ip_version)
    except Exception as exc:
        _record_sync_failure(SyncOperation.POSTGRES, ip_version, exc)
        raise


def _mark_verified_sync(
    ip_version: int,
    running_hash: str,
    *,
    recovered: bool,
    log: bool = True,
) -> bool:
    """Record a successful verified sync: bump the gauge and log ``in-sync``.

    Call only after the running KEA hash matches the desired hash (or after
    ``config-set`` plus ``config-hash-get`` verification succeeds). The gauge
    and ``in-sync`` log are updated only after the readiness hash is published;
    a publication failure leaves both stale while the loop retries. ``recovered``
    marks a post-drift recovery, which must be logged. Return whether the
    readiness hash was published.
    """
    if not write_expected_config_hash(running_hash, ip_version):
        return False
    DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP.labels(ip_version=str(ip_version)).set(time.time())
    if log:
        _log_sync_state(
            SyncState.IN_SYNC,
            "KEA DHCP configuration recovered and in sync"
            if recovered
            else "KEA DHCP configuration in sync",
            ip_version,
            running_hash=running_hash,
        )
    return True


def _start_metrics_server(process: str, ip_version: int = 4) -> None:
    """Expose this process's registry so the PodMonitor can reach its metrics.

    Refresh and sync use separate pods; IPv4 and IPv6 in each pod need
    distinct ports for their process-local metric registries.
    """
    port = CONFGEN_METRICS_PORT if ip_version == 4 else CONFGEN_METRICS_PORT_V6
    try:
        start_http_server(port)
    except OSError as exc:
        # A bind failure must not prevent reconciliation, so this is logged and
        # swallowed rather than raised. A second process sharing this port in one
        # pod would otherwise CrashLoop it. Family ports are explicit in the
        # chart, PodMonitors and NetworkPolicy.
        logger.error(
            "Could not start the DHCP %s metrics server; continuing without metrics export",
            process,
            extra={"port": port, "error": escape_log_newlines(exc)},
        )


def _set_config_path(ini_file: str) -> None:
    """Set NV_CONFIG_MANAGER_INI env var for consistent config loading."""
    os.environ["NV_CONFIG_MANAGER_INI"] = ini_file


def _exception_handler(
    exception_type: type[BaseException],
    exception: BaseException,
    traceback: TracebackType | None,
) -> None:  # pylint: disable=unused-argument
    """Log an unhandled exception with credentials stripped from the message.

    Tracked reconcile operations redact the error before counting it, but they
    re-raise, and anything that escapes ``asyncio.run`` lands here. Formatting
    the exception raw -- or handing it to ``exc_info`` -- would put the original
    Redis/PostgreSQL DSN back into the log and undo that redaction. Only stack
    frames are attached, since those carry no exception message.
    """
    logger.error(
        "%s\n%s",
        _safe_error_text(exception),
        _redact_secrets("".join(format_tb(traceback))),
    )


@click.group()
def cli() -> None:
    """DHCP CLI operations."""


async def _generate_kea_configuration_async(ip_version: int) -> dict[str, Any]:
    """Async implementation of KEA config generation."""
    async with dcim_client_session(load_config()) as dcim_client:
        return await generate_config(
            dcim_client=dcim_client,
            redis_client=None,
            version=ip_version,
        )


@cli.command()
@click.option(
    "--ini-file",
    help="NVIDIA Config Manager ini file",
    default="/etc/vault/nv-config-manager.ini",
    envvar="NV_CONFIG_MANAGER_INI",
    show_envvar=True,
)
@click.option("--ip-version", default=4, help="DHCP IP Version to generate.")
@click.option("--output-file", help="Optional output file for generated configuration.")
@click.option("--debug", is_flag=True, default=False, help="display tracebacks in error output.")
def generate_kea_configuration(
    ini_file: str,
    ip_version: int,
    output_file: str,
    debug: bool,
) -> None:
    """Generate a KEA DHCP Server Configuration."""
    _set_config_path(ini_file)
    if not debug:
        sys.excepthook = _exception_handler

    config = asyncio.run(_generate_kea_configuration_async(ip_version))
    if output_file:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4)
    else:
        click.echo(json.dumps(config, indent=4))


async def _refresh_kea_configuration_async(
    dcim_client: DCIMClient,
    kea_client: KeaClient,
    redis_client: RedisClient,
    ip_version: int,
    check: bool,
) -> bool:
    """Async implementation of configuration refresh."""
    logger.info("Generating configuration from DCIM provider data.")

    # Get current Kea config to extract architecture-specific hooks path
    try:
        current_kea_config_response = await kea_client.get_config(version=ip_version)
        current_kea_config = current_kea_config_response[0].get("arguments", {})
    except Exception as exc:
        logger.warning(f"Could not fetch current Kea config, using defaults: {exc}")
        current_kea_config = None

    try:
        config = await _track_sync_operation(
            SyncOperation.CONFIG_GENERATION,
            ip_version,
            generate_config(
                dcim_client=dcim_client,
                redis_client=redis_client,
                version=ip_version,
                kea_config=current_kea_config,
            ),
        )
    except Exception as exc:
        # Kea raises the same timeout and aiohttp errors, so only a failure
        # while generating from the DCIM is classified as the DCIM being down.
        if _dcim_was_unavailable(exc) and not isinstance(exc, DCIMConnectivityError):
            raise DCIMConnectivityError(_safe_error_text(exc)) from exc
        raise

    logger.info("Validating configuration against KEA API.")
    result, error = await _track_sync_operation(
        SyncOperation.CONFIG_TEST, ip_version, kea_client.test_config(config, version=ip_version)
    )
    if not result:
        # test_config reports a KEA validation rejection as (False, error)
        # instead of raising, so the tracked-operation wrapper sees a successful
        # await and the rejection has to be counted here.
        _record_sync_failure(SyncOperation.CONFIG_TEST, ip_version, str(error))
        # KEA echoes the offending config back in the rejection, so this text can
        # carry the lease-DB password. Click renders it to stderr unredacted.
        raise click.ClickException(
            f"Generated configuration is invalid: {_safe_error_text(str(error))}"
        )

    if check:
        logger.info("Generated configuration is valid.")
        return True

    logger.info("Persisting configuration to Redis.")
    await redis_client.persist_kea_config(ip_version, config)
    logger.info(f"KEA DHCP{ip_version} Configuration Refresh Complete.")
    return False


async def _refresh_cycle_async(
    dcim_client: DCIMClient,
    kea_client: KeaClient,
    redis_client: RedisClient,
    ip_version: int,
    check: bool,
) -> bool:
    """Run one refresh, retrying while the DCIM's datastore cancels the read.

    Raises DCIMReadCancelledError once the attempts are spent, leaving the
    caller to choose between skipping a periodic cycle and failing a one-shot
    run.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            return await _refresh_kea_configuration_async(
                dcim_client, kea_client, redis_client, ip_version, check
            )
        except DCIMReadCancelledError as exc:
            if attempt >= CANCELLED_READ_ATTEMPTS:
                raise
            logger.warning(
                f"Could not read the DCIM this attempt "
                f"(attempt {attempt}/{CANCELLED_READ_ATTEMPTS}): "
                f"{escape_log_newlines(str(exc))}"
            )
            await asyncio.sleep(CANCELLED_READ_RETRY_DELAY_SECONDS)


def _cancel_on_sigterm() -> None:
    """Stop the calling periodic loop when the process is asked to shut down.

    These loops run as PID 1 in their containers, where the kernel drops a
    SIGTERM that has no handler. Without one they ran on until they were
    killed, so they outlasted the other containers in the pod on every restart.
    """
    task = asyncio.current_task()
    if task is not None:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)


def _run_until_sigterm(loop: Coroutine[Any, Any, None], periodic: bool) -> None:
    """Run a loop to completion, treating a shutdown of a periodic run as a clean exit.

    A one-shot run reports through its exit status whether the work was done,
    so a cancellation there is left to fail the command.
    """
    try:
        asyncio.run(loop)
    except asyncio.CancelledError:
        if not periodic:
            raise
        logger.info("Received SIGTERM, stopping")


async def _refresh_loop_async(
    ip_version: int,
    check: bool,
    refresh_interval: int,
) -> None:
    """Async loop for configuration refresh."""
    # A one-shot run reports through its exit status whether the work was
    # done, so only the periodic service treats a shutdown as a clean stop.
    if refresh_interval:
        _cancel_on_sigterm()
    config = load_config()
    kea_client = KeaClient.from_config(config, bootstrap=True)
    redis_client = RedisClient.from_config(config)

    try:
        async with dcim_client_session(config) as dcim_client:
            while True:
                # Leave errors uncaught so that they get raised and restart the
                # container. A DCIM read that was cancelled or found the DCIM
                # unavailable is the exception: restarting only re-runs into
                # the same busy replica or failover, and skipping the publish
                # already keeps Kea on its last good config and freezes
                # cache_last_refresh_timestamp, which the ten-minute refresh
                # alert watches.
                try:
                    should_exit = await _refresh_cycle_async(
                        dcim_client, kea_client, redis_client, ip_version, check
                    )
                except DCIMReadCancelledError as exc:
                    if not refresh_interval:
                        raise
                    # Counted once per skipped cycle, not per attempt: a retry
                    # that succeeds published normally.
                    DHCP_QUERY_ERRORS.labels(error_type=QueryErrorType.READ_CANCELLED).inc()
                    logger.error(
                        f"Skipping this refresh; could not read the DCIM: "
                        f"{escape_log_newlines(str(exc))}"
                    )
                except DCIMConnectivityError as exc:
                    if not refresh_interval:
                        raise
                    DHCP_QUERY_ERRORS.labels(error_type=QueryErrorType.UNAVAILABLE).inc()
                    logger.error(
                        f"Skipping this refresh; the DCIM was unavailable: "
                        f"{_safe_error_text(str(exc))}"
                    )
                else:
                    if should_exit or not refresh_interval:
                        return

                logger.info(f"Sleeping {refresh_interval}s...")
                await asyncio.sleep(refresh_interval)
    finally:
        await kea_client.close()
        await redis_client.close()


@cli.command()
@click.option(
    "--ini-file",
    help="NVIDIA Config Manager ini file",
    default="/etc/vault/nv-config-manager.ini",
    envvar="NV_CONFIG_MANAGER_INI",
    show_envvar=True,
)
@click.option("--ip-version", default=4, help="DHCP IP Version to generate.")
@click.option(
    "--check",
    is_flag=True,
    default=False,
    help="validate the latest configuration, but do not update.",
)
@click.option(
    "--refresh-interval",
    default=0,
    help="interval in seconds at which to run the refresh, if unset, refresh will only be run once",
)
@click.option("--watch", is_flag=True, help="Run continuously using the INI interval.")
@click.option("--debug", is_flag=True, default=False, help="display tracebacks in error output.")
def refresh_kea_configuration(
    ini_file: str,
    ip_version: int,
    check: bool,
    refresh_interval: int,
    debug: bool,
    watch: bool = False,
) -> None:
    """Refresh the KEA DHCP Server Configuration in Redis."""
    _set_config_path(ini_file)
    if watch:
        refresh_interval = _watch_interval(refresh_interval, "refresh_interval", 300)
    if refresh_interval and check:
        raise click.ClickException("Cannot run --check on a refresh interval.")

    if not debug:
        sys.excepthook = _exception_handler

    # config_generation / config_test failures are recorded in this process, so
    # they need an exporter here -- the config-sync-v4 registry is a different
    # pod and never sees them. Skipped for --check, a one-shot validation run
    # that exits long before any scrape.
    if not check:
        initialize_refresh_metrics(ip_version)
        _start_metrics_server("refresh", ip_version)

    if refresh_interval:
        restart_on_config_change()

    _run_until_sigterm(
        _refresh_loop_async(ip_version, check, refresh_interval), periodic=bool(refresh_interval)
    )


def _kea_op_timeout(config: ConfigParser) -> float:
    """Return the config-sync deadline for each bounded Kea operation."""
    return _positive_seconds(sync_setting(config, "kea_timeout", str(KEA_OP_TIMEOUT_SECONDS)))


def _redis_op_timeout(config: ConfigParser) -> float:
    """Return the config-sync deadline for each bounded Redis read."""
    return float(sync_setting(config, "redis_timeout", str(REDIS_OP_TIMEOUT_SECONDS)))


def _sync_heartbeat_max_age(config: ConfigParser, refresh_interval: int) -> float:
    """Return a staleness threshold longer than the longest gap between two touches.

    That gap is one refresh-interval sleep followed by one legitimate sync
    iteration. Never below the configured ``heartbeat_max_age``, so the chart's
    defaults keep the historical threshold.
    """
    gap = (
        refresh_interval
        + _redis_op_timeout(config)
        + _KEA_CALLS_PER_SYNC_ITERATION * _kea_op_timeout(config)
        + _HEARTBEAT_SLACK_SECONDS
    )
    configured = _heartbeat_max_age(
        sync_setting(config, "heartbeat_max_age", str(DEFAULT_MAX_AGE_SECONDS))
    )
    return max(configured, gap)


async def _load_kea_config_with_timeout(
    redis_client: RedisClient, ip_version: int, timeout: float | None = None
) -> dict[str, Any] | None:
    """Load the cached Kea config from Redis, bounded so a hung call cannot wedge the loop.

    ``timeout`` defaults to the INI ``redis_timeout``.
    """
    if timeout is None:
        timeout = _redis_op_timeout(load_config())
    return await asyncio.wait_for(redis_client.load_kea_config(ip_version), timeout=timeout)


def _with_pod_unicast_listener(config: dict[str, Any], ip_version: int) -> dict[str, Any]:
    """Bind Kea6 to this pod's IPv6 address without modifying shared Redis state.

    Kea6's bare interface name listens only for multicast/link-local traffic.
    Relays address the LoadBalancer by unicast; Kubernetes forwards that to the
    pod IPv6 address. It must therefore be added to the receiving interface.
    Refresh validates the shared, pod-independent payload before publication;
    sync adds the local address only when applying it to its attached server.
    """
    pod_ips = os.environ.get("NV_CONFIG_MANAGER_POD_IPS")
    if ip_version != 6 or not pod_ips:
        return config
    addresses = [ipaddress.ip_address(value.strip()) for value in pod_ips.split(",")]
    ipv6 = next((address for address in addresses if address.version == 6), None)
    if ipv6 is None:
        raise KeaException("DHCPv6 requires an IPv6 pod address; use a dual-stack cluster")
    interface = load_config().get("dhcp.kea", "interface", fallback="eth0")
    try:
        owned = any(
            fields[-1] == interface and ipaddress.IPv6Address(int(fields[0], 16)) == ipv6
            for line in Path("/proc/net/if_inet6").read_text().splitlines()
            if len(fields := line.split()) == 6
        )
    except OSError as exc:
        raise KeaException(
            "Cannot verify DHCPv6 interface ownership from /proc/net/if_inet6"
        ) from exc
    if not owned:
        raise KeaException(
            f"DHCPv6 pod address {ipv6} is not assigned to configured interface {interface}"
        )
    local_config = copy.deepcopy(config)
    local_config["Dhcp6"]["interfaces-config"]["interfaces"] = [f"{interface}/{ipv6}"]
    return local_config


async def _apply_and_verify_kea_config(
    kea_client: KeaClient,
    config: dict[str, Any],
    ip_version: int,
    timeout: float | None = None,
) -> tuple[str | None, bool]:
    """Apply the desired configuration to KEA and return its hash and verification.

    KEA (2.4+) returns the SHA-256 hash of the effective configuration from
    ``config-set``. Before treating the sync as successful, the running
    configuration is confirmed against that hash via ``config-hash-get`` so a
    configuration that was rolled back or only partially applied surfaces as an
    error rather than being silently trusted.

    Returns ``(effective_hash, verified)``. ``verified`` is False only when the
    verification read itself failed, which is distinct from a hash of ``None``:
    KEA versions without ``config-hash-get`` support report no digest at all, so
    they verify trivially and drift detection degrades to a no-op for them.

    Both Kea calls are bounded by ``timeout`` (default: the INI ``kea_timeout``)
    so a hung control channel cannot freeze the heartbeat (and therefore the
    exec livenessProbe).
    """
    if timeout is None:
        timeout = _kea_op_timeout(load_config())
    config = _with_pod_unicast_listener(config, ip_version)
    applied_hash = await _track_sync_operation(
        SyncOperation.CONFIG_SET,
        ip_version,
        asyncio.wait_for(kea_client.set_config(config, version=ip_version), timeout=timeout),
    )
    try:
        effective_hash = await asyncio.wait_for(
            kea_client.get_config_hash(version=ip_version), timeout=timeout
        )
    except (KeaException, TimeoutError, ClientError) as exc:
        # config-set already succeeded, so the desired config is applied and
        # persisted -- only the verification read failed. get_config_hash
        # re-raises TimeoutError and aiohttp.ClientError (it does not wrap
        # either in KeaException), and the refresh loop already swallows both.
        # Aborting here would crash-loop the sidecar over a config that is
        # actually applied, and reapplying it on a retry would hammer Kea for a
        # config it is already running, so the apply stands as unverified: the
        # caller must not report a successful reconciliation, and the next
        # drift check reapplies and re-verifies.
        _record_sync_failure(SyncOperation.HASH_GET, ip_version, exc)
        logger.warning(
            "Could not verify the applied KEA configuration hash: %s",
            _safe_error_text(exc),
        )
        return None, False
    if applied_hash is not None and effective_hash != applied_hash:
        # KEA did not keep what config-set reported, which is drift. Counted
        # here because this raise bypasses the tracked-operation wrappers: both
        # calls above returned successfully.
        DHCP_CONFIG_HASH_MISMATCHES.labels(ip_version=str(ip_version)).inc()
        _record_sync_failure(
            SyncOperation.CONFIG_SET,
            ip_version,
            f"KEA effective hash {effective_hash} does not match "
            f"the config-set hash {applied_hash}",
        )
        raise KeaException(
            f"KEA effective configuration hash ({effective_hash}) does not match "
            f"the hash returned by config-set ({applied_hash}); "
            "the configuration was not applied cleanly."
        )
    return effective_hash, True


def _validate_sync_settings() -> None:
    """Fail configuration errors before entering recoverable dependency loops."""
    config = load_config()
    for option, convert, default in (
        ("redis_timeout", float, REDIS_OP_TIMEOUT_SECONDS),
        ("kea_timeout", _positive_seconds, KEA_OP_TIMEOUT_SECONDS),
        ("startup_apply_attempts", int, STARTUP_APPLY_ATTEMPTS),
        ("heartbeat_max_age", _heartbeat_max_age, DEFAULT_MAX_AGE_SECONDS),
    ):
        try:
            convert(sync_setting(config, option, str(default)))
        except ValueError as exc:
            raise click.ClickException(
                f"Invalid DHCP sync setting {option}: expected a number"
            ) from exc


def _heartbeat_max_age(value: str | float) -> float:
    """Reject invalid thresholds before they can disable heartbeat checks."""
    age = float(value)
    if not math.isfinite(age) or age <= 0:
        raise ValueError("heartbeat_max_age must be a positive finite number")
    return age


def _positive_seconds(value: str | float) -> float:
    """Reject deadlines that would time out every call or never time out at all."""
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("expected a positive finite number of seconds")
    return seconds


def _watch_interval(interval: int, option: str, default: int) -> int:
    """Honor an explicit CLI interval while using the INI for --watch alone."""
    context = click.get_current_context(silent=True)
    explicit = (
        context.get_parameter_source("refresh_interval") == click.core.ParameterSource.COMMANDLINE
        if context is not None
        else interval != 0
    )
    if not explicit:
        interval = load_config().getint("dhcp.sync", option, fallback=default)
    if interval <= 0:
        raise click.ClickException(f"{option} must be positive in --watch mode")
    return interval


async def _sync_kea_configuration_async(
    ip_version: int,
    refresh_interval: int,
    debug: bool,
    heartbeat_file: str = DEFAULT_HEARTBEAT_FILE,
) -> None:
    """Async implementation of sync configuration."""
    if refresh_interval:
        _cancel_on_sigterm()
    _validate_sync_settings()
    # Connect to the KEA server running in the same pod
    ini_config = load_config()
    kea_timeout = _kea_op_timeout(ini_config)
    # The client's own HTTP timeout must not undercut the asyncio.wait_for
    # deadlines below, or kea_timeout would have no effect.
    kea_client = KeaClient.from_config(ini_config, attached=True, timeout_seconds=kea_timeout)
    redis_timeout = _redis_op_timeout(ini_config)
    redis_client = RedisClient.from_config(ini_config)

    try:
        # Seed the heartbeat before the first Redis read and advance it on every
        # poll below. Waiting for config to appear in Redis is legitimate
        # progress, not a wedged loop, so the probe must not fail during it --
        # otherwise a cold start with no published config restart-loops the
        # sidecar once the probe's grace period expires.
        record_heartbeat_max_age(
            _sync_heartbeat_max_age(ini_config, refresh_interval), heartbeat_file
        )
        touch_heartbeat(heartbeat_file)
        config = None
        while config is None:
            try:
                config = await _track_sync_operation(
                    SyncOperation.REDIS_READ,
                    ip_version,
                    _load_kea_config_with_timeout(redis_client, ip_version, redis_timeout),
                )
            except Exception as exc:
                # Startup follows the same contract as the monitoring loop: an
                # unreachable or slow Redis (including the bounded-timeout
                # TimeoutError) is recoverable. Letting it propagate would exit
                # the sidecar into CrashLoopBackOff during exactly the kind of
                # dependency outage this design is meant to ride out.
                DHCP_CACHE_REFRESH_ERRORS.labels(ip_version=str(ip_version)).inc()
                logger.error(
                    "Error loading the initial KEA config from Redis: %s",
                    _safe_error_text(exc),
                )
            if config is None:
                _log_sync_state(
                    SyncState.WAITING_FOR_INITIAL_REDIS_CONFIG,
                    f"Waiting for KEA DHCP{ip_version} Configuration to be available in Redis...",
                    ip_version,
                )
                touch_heartbeat(heartbeat_file)
                await asyncio.sleep(1)

        # Inject Lease DB details after loading from Redis
        # so that secrets are not stored in the Redis cache. The lease DB is a
        # PostgreSQL dependency, so failures here are labeled ``postgres``.
        config = _inject_lease_db_config_tracked(config, ip_version)

        # Apply once Redis has a config. Kea in this pod may still be coming
        # up, so a connection error or bounded timeout must not exit the
        # sidecar -- same recoverable contract as the Redis wait above.
        _log_sync_state(
            SyncState.APPLYING,
            f"Setting initial KEA DHCPv{ip_version} Configuration from Redis.",
            ip_version,
            desired_hash=_config_fingerprint(config),
        )
        expected_hash: str | None = None
        verified = False
        applied_config: dict[str, Any] | None = None
        startup_apply_attempts = int(
            sync_setting(ini_config, "startup_apply_attempts", str(STARTUP_APPLY_ATTEMPTS))
        )
        for attempt in range(1, startup_apply_attempts + 1):
            try:
                expected_hash, verified = await _apply_and_verify_kea_config(
                    kea_client, config, ip_version, kea_timeout
                )
                applied_config = config
                break
            except Exception as exc:
                DHCP_CACHE_REFRESH_ERRORS.labels(ip_version=str(ip_version)).inc()
                logger.error(
                    "Error applying the initial KEA config (attempt %s/%s): %s",
                    attempt,
                    startup_apply_attempts,
                    _safe_error_text(exc),
                )
                touch_heartbeat(heartbeat_file)
                await asyncio.sleep(1)

        if applied_config is None:
            # Attempts exhausted: retrying the same payload is not going to
            # start working. Leaving applied_config None tells the monitoring
            # loop nothing is applied yet, so it re-reads Redis every interval
            # and reapplies -- a corrected config self-heals without a restart,
            # at the refresh interval instead of 1Hz.
            logger.error(
                "Giving up on the initial KEA DHCPv%s apply after %s attempts. "
                "Handing off to the monitoring loop; this pod stays unready "
                "until an applicable configuration is published.",
                ip_version,
                startup_apply_attempts,
            )
            if not refresh_interval:
                # Run-once mode has no monitoring loop to hand off to, so
                # falling through would exit 0 and report success for a
                # configuration that was never applied.
                raise KeaException(
                    f"Failed to apply the initial KEA DHCPv{ip_version} configuration "
                    f"after {startup_apply_attempts} attempts."
                )
        if verified:
            # An apply whose verification read failed is not a successful
            # reconciliation: the config is applied but unconfirmed, so the
            # marker waits for the monitoring loop to re-verify it.
            record_successful_reconciliation()
            if expected_hash is not None:
                # A KEA without config-hash-get verifies trivially with no
                # digest, so there is no running_hash to publish; the gauge
                # waits for a KEA that reports one.
                published = _mark_verified_sync(ip_version, expected_hash, recovered=False)
                if not published and not refresh_interval:
                    raise KeaException(
                        f"Failed to publish verified KEA DHCPv{ip_version} configuration hash."
                    )
        # Seed the heartbeat immediately so the liveness probe has a fresh
        # marker before the first monitoring iteration completes.
        touch_heartbeat(heartbeat_file)

        if refresh_interval:
            logger.info(
                f"Monitoring KEA DHCPv{ip_version} Configuration for changes every {refresh_interval}s, "
                "only updates will be logged..."
            )
            # None when the startup apply never succeeded: there is no applied
            # config to use as a drift baseline, so the first published config
            # the loop reads counts as a change and gets applied.
            previous_config = applied_config
            while True:
                # Reading the desired config is separate from reconciling it. The
                # drift check below needs only previous_config/expected_hash, both
                # held in memory, so an unreachable Redis must not skip it: a Kea
                # container recycle during a Redis outage would otherwise leave
                # this pod on bootstrap config -- unready and out of the external
                # Service -- for the whole outage, with a valid desired config
                # sitting right here.
                # None means Redis did not hand us a desired config this
                # iteration (absent, unreachable, or timed out).
                published_config: dict[str, Any] | None = None
                try:
                    new_config = await _track_sync_operation(
                        SyncOperation.REDIS_READ,
                        ip_version,
                        _load_kea_config_with_timeout(redis_client, ip_version, redis_timeout),
                    )
                    if new_config is None:
                        _log_sync_state(
                            SyncState.WAITING_FOR_INITIAL_REDIS_CONFIG,
                            "No configuration found in Redis, "
                            "waiting for configuration to be available...",
                            ip_version,
                        )
                    else:
                        published_config = _inject_lease_db_config_tracked(new_config, ip_version)
                except Exception as exc:
                    DHCP_CACHE_REFRESH_ERRORS.labels(ip_version=str(ip_version)).inc()
                    logger.error(
                        "Error loading the desired KEA config from Redis: %s",
                        _safe_error_text(exc),
                    )

                verified = False
                try:
                    if published_config is not None and published_config != previous_config:
                        desired_hash = _config_fingerprint(published_config)
                        # Two Redis snapshots differ, which means config-generation
                        # published a new desired config. That is not drift: Kea's
                        # effective hash has not been read here, so nothing is known
                        # to have diverged. Counting it as a hash mismatch would fire
                        # drift alerts on every routine config push, and reporting the
                        # previously applied hash as ``running_hash`` would assert a
                        # disagreement that was never observed. Verified drift is
                        # detected in the else branch, which does read the hash back.
                        _log_sync_state(
                            SyncState.DESIRED_CONFIG_UPDATED,
                            "New desired KEA DHCP configuration published, updating.",
                            ip_version,
                            desired_hash=desired_hash,
                            previous_desired_hash=_config_fingerprint(previous_config),
                        )
                        _log_sync_state(
                            SyncState.APPLYING,
                            "Applying updated KEA DHCP configuration.",
                            ip_version,
                            desired_hash=desired_hash,
                        )
                        expected_hash, verified = await _apply_and_verify_kea_config(
                            kea_client, published_config, ip_version, kea_timeout
                        )
                        previous_config = published_config
                        if verified and expected_hash is not None:
                            _mark_verified_sync(ip_version, expected_hash, recovered=True)
                    elif previous_config is None:
                        # Startup never applied anything and Redis has not
                        # returned a config since, so there is no desired state
                        # to reconcile and no baseline to detect drift against.
                        # Wait for the next read rather than reapplying the
                        # payload startup already exhausted its attempts on.
                        logger.warning(
                            "No KEA DHCPv%s configuration has been applied yet; "
                            "waiting for an applicable configuration in Redis.",
                            ip_version,
                        )
                    else:
                        # KEA (e.g. the Kea container) may have restarted from its
                        # bootstrap config while this sidecar kept running. Compare
                        # KEA's effective config hash against the last applied hash
                        # and reapply on drift. previous_config/expected_hash are
                        # both in memory, so this runs whether or not Redis answered.
                        # Refresh the in-sync gauge only after that verification.
                        kea_running_hash = await _track_sync_operation(
                            SyncOperation.HASH_GET,
                            ip_version,
                            asyncio.wait_for(
                                kea_client.get_config_hash(version=ip_version),
                                timeout=kea_timeout,
                            ),
                        )
                        if kea_running_hash != expected_hash:
                            if expected_hash is None:
                                # The last apply could not be verified, so
                                # nothing is known to have diverged. Reapply
                                # to confirm, but do not report drift: a
                                # transient hash-read failure would otherwise
                                # fire the mismatch alert.
                                _log_sync_state(
                                    SyncState.APPLYING,
                                    "Last applied hash is unverified, reapplying "
                                    "desired KEA DHCP configuration.",
                                    ip_version,
                                    running_hash=kea_running_hash,
                                )
                            else:
                                DHCP_CONFIG_HASH_MISMATCHES.labels(ip_version=str(ip_version)).inc()
                                _log_sync_state(
                                    SyncState.DRIFT_DETECTED,
                                    "KEA DHCP configuration drift detected, updating.",
                                    ip_version,
                                    desired_hash=expected_hash,
                                    running_hash=kea_running_hash or "none",
                                )
                                logger.warning(
                                    "KEA running configuration hash (%s) does not match the "
                                    "expected hash (%s); reapplying desired configuration "
                                    "(KEA may have restarted).",
                                    kea_running_hash,
                                    expected_hash,
                                )
                                _log_sync_state(
                                    SyncState.APPLYING,
                                    "Applying updated KEA DHCP configuration.",
                                    ip_version,
                                    desired_hash=expected_hash,
                                )
                            expected_hash, verified = await _apply_and_verify_kea_config(
                                kea_client, previous_config, ip_version, kea_timeout
                            )
                            if verified and expected_hash is not None:
                                _mark_verified_sync(ip_version, expected_hash, recovered=True)
                        elif kea_running_hash is None:
                            # Kea omitted the digest (pre-2.4). The hashes agree,
                            # so this is still a reconciled iteration, but equality
                            # of two Nones is not a verified hash match: leave the
                            # gauge untouched so age-based alerts still fire.
                            verified = True
                        else:
                            verified = True
                            _mark_verified_sync(
                                ip_version,
                                kea_running_hash,
                                recovered=False,
                                log=debug,
                            )
                    if published_config is not None and verified:
                        # A successful reconciliation means *verified* agreement
                        # with *published* desired state (distinct from the
                        # loop-progress heartbeat below). An unverified apply, or
                        # drift repaired from the cached config while Redis is
                        # down, keeps DHCP serving but confirms neither, so the
                        # staleness gauge keeps ageing and alerting until a full
                        # reconcile succeeds.
                        record_successful_reconciliation()
                except Exception as exc:
                    # Recoverable dependency errors (PostgreSQL/Kea, including
                    # bounded-timeout TimeoutError; Redis is handled above) are
                    # logged and counted but MUST NOT stop the heartbeat: the
                    # event loop is still making progress, so kubelet should not
                    # restart us just because a dependency is temporarily
                    # unreachable.
                    DHCP_CACHE_REFRESH_ERRORS.labels(ip_version=str(ip_version)).inc()
                    logger.error(
                        "Error refreshing the KEA config: %s",
                        _safe_error_text(exc),
                    )
                finally:
                    # Heartbeat == event-loop progress. Advances after every
                    # completed attempt, success or recoverable failure. A
                    # genuinely wedged iteration never reaches here, so the file
                    # goes stale and the exec livenessProbe recycles the sidecar.
                    touch_heartbeat(heartbeat_file)
                if debug:
                    logger.info(f"Sleeping {refresh_interval}s...")
                await asyncio.sleep(refresh_interval)
    finally:
        await kea_client.close()
        await redis_client.close()


@cli.command()
@click.option(
    "--ini-file",
    help="NVIDIA Config Manager ini file",
    default="/etc/vault/nv-config-manager.ini",
    envvar="NV_CONFIG_MANAGER_INI",
    show_envvar=True,
)
@click.option("--ip-version", default=4, help="DHCP IP Version to sync.")
@click.option(
    "--refresh-interval",
    default=0,
    help="interval in seconds at which to run the refresh, if unset, refresh will only be run once",
)
@click.option(
    "--heartbeat-file",
    default=None,
    show_default=True,
    help="Override the INI heartbeat_file_v4/v6 path. CONFIG_SYNC_HEARTBEAT_FILE is a fallback only when the INI setting is absent.",
)
@click.option("--watch", is_flag=True, help="Run continuously using the INI interval.")
@click.option("--debug", is_flag=True, default=False, help="display tracebacks in error output.")
def sync_kea_configuration(
    ini_file: str,
    ip_version: int,
    refresh_interval: int,
    heartbeat_file: str | None,
    debug: bool,
    watch: bool = False,
) -> None:
    """Sync the Redis configuration to the KEA DHCP Server."""
    _set_config_path(ini_file)
    _validate_sync_settings()
    if watch:
        refresh_interval = _watch_interval(refresh_interval, "sync_interval", 10)
    heartbeat_file = heartbeat_file or heartbeat_path(ip_version)
    if not debug:
        sys.excepthook = _exception_handler

    initialize_sync_metrics(ip_version)
    _start_metrics_server("sync", ip_version)

    if refresh_interval:
        restart_on_config_change()

    _run_until_sigterm(
        _sync_kea_configuration_async(ip_version, refresh_interval, debug, heartbeat_file),
        periodic=bool(refresh_interval),
    )


@cli.command("check-sync-heartbeat")
@click.option("--ip-version", type=click.Choice(["4", "6"]), default="4")
@click.option(
    "--heartbeat-file",
    default=None,
    show_default=True,
    help="Override the INI heartbeat_file_v4/v6 path. CONFIG_SYNC_HEARTBEAT_FILE is a fallback only when the INI setting is absent.",
)
@click.option(
    "--max-age",
    "max_age_seconds",
    type=float,
    default=None,
    show_default=True,
    help=(
        "Override the threshold recorded by the running sync loop, which is the INI "
        "heartbeat_max_age raised to cover its sync interval plus one sync iteration. "
        "Without a recorded value, heartbeat_max_age applies directly; "
        "CONFIG_SYNC_HEARTBEAT_MAX_AGE is a fallback only when the INI setting is absent."
    ),
)
def check_sync_heartbeat(
    heartbeat_file: str | None, max_age_seconds: float | None, ip_version: str
) -> None:
    """Liveness check for the config-sync loop.

    Exits 0 only when the heartbeat file exists and its age is below the
    threshold; exits non-zero when the heartbeat is stale or missing. Designed
    to back an exec livenessProbe so a wedged reconcile loop is recycled while a
    mere dependency outage (which still advances the heartbeat) is not.
    """
    heartbeat_file = heartbeat_file or heartbeat_path(int(ip_version))
    try:
        if max_age_seconds is not None:
            max_age_seconds = _heartbeat_max_age(max_age_seconds)
        else:
            configured = _heartbeat_max_age(
                sync_setting(load_config(), "heartbeat_max_age", str(DEFAULT_MAX_AGE_SECONDS))
            )
            max_age_seconds = recorded_heartbeat_max_age(heartbeat_file) or configured
    except ValueError as exc:
        raise click.ClickException("heartbeat_max_age must be a positive finite number") from exc
    age = heartbeat_age_seconds(heartbeat_file)
    if age is None:
        click.echo(f"heartbeat missing or unreadable: {heartbeat_file}", err=True)
        sys.exit(1)
    if not age_is_fresh(age, max_age_seconds):
        click.echo(
            f"heartbeat stale: age={age:.1f}s outside 0..{max_age_seconds:.1f}s ({heartbeat_file})",
            err=True,
        )
        sys.exit(1)
    click.echo(f"heartbeat ok: age={age:.1f}s <= max-age={max_age_seconds:.1f}s")


def main() -> None:
    """CLI entrypoint."""
    cli()


if __name__ == "__main__":
    main()
