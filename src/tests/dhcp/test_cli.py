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
"""Tests for DHCP sync hash reconciliation and reconcile-loop observability."""

import asyncio
import contextlib
import logging
import os
import secrets
import signal
from collections.abc import AsyncIterator, Callable
from configparser import ConfigParser
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch
from urllib.parse import urlunsplit

import click
import pytest
from aiohttp import ClientConnectionError, ClientError, ClientResponseError

from nv_config_manager.dcim import DCIMConnectivityError, DCIMReadCancelledError
from nv_config_manager.dhcp import cli
from nv_config_manager.dhcp.kea import KeaException
from nv_config_manager.dhcp.metrics import (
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


@pytest.fixture(autouse=True)
def config_watch() -> Any:
    """Keep the click commands from starting a real watcher thread."""
    with patch.object(cli, "restart_on_config_change") as watch:
        yield watch


DESIRED_CONFIG: dict[str, Any] = {"Dhcp4": {"subnet4": ["desired"]}}
CHANGED_CONFIG: dict[str, Any] = {"Dhcp4": {"subnet4": ["changed"]}}

# A distinctive lease-DB password used to prove secrets never reach the logs.
_SECRET_PASSWORD = "P@ssw0rd-SUPER-SECRET-DoNotLog"

_INI_WITH_SECRET = f"""
[dhcp.kea]
server = localhost
port = 8000

[dhcp.lease_db]
local = no
host = dhcp-db.example.local
database = kea_dhcp
user = kea_user
password = {_SECRET_PASSWORD}

[redis]
host = localhost
port = 6379
db = 0
lock_db = 0
ssl = false
"""


def _assert_no_secret_leak(text: str, *, min_run: int = 8) -> None:
    """Fail if any run of ``min_run`` secret characters survives redaction.

    Asserting only ``_SECRET_PASSWORD not in text`` is too weak to be worth
    much: because the password starts with ``P@``, a redaction that stops at
    the first ``@`` strips just those two characters and leaves the remaining
    28 readable, yet the verbatim string is gone and the assertion still holds.
    Checking for any surviving fragment closes that gap.
    """
    leaked = sorted(
        {
            _SECRET_PASSWORD[index : index + min_run]
            for index in range(len(_SECRET_PASSWORD) - min_run + 1)
            if _SECRET_PASSWORD[index : index + min_run] in text
        }
    )
    assert not leaked, f"redaction leaked secret fragments: {leaked}"


class _StopLoop(Exception):
    """Sentinel raised from a patched asyncio.sleep to exit the sync loop."""


def _patch_hash_clients(
    mocker: Any,
    *,
    load_kea_config: AsyncMock,
    set_config: AsyncMock,
    get_config_hash: AsyncMock,
) -> tuple[AsyncMock, AsyncMock]:
    """Wire mock KEA/Redis clients into the hash-reconciliation tests."""
    kea_client = AsyncMock()
    kea_client.set_config = set_config
    kea_client.get_config_hash = get_config_hash
    kea_client.close = AsyncMock()

    redis_client = AsyncMock()
    redis_client.load_kea_config = load_kea_config
    redis_client.close = AsyncMock()

    mocker.patch.object(cli.KeaClient, "from_config", return_value=kea_client)
    mocker.patch.object(cli.RedisClient, "from_config", return_value=redis_client)
    # Keep configs comparable: skip lease-db secret injection.
    mocker.patch.object(cli, "inject_lease_db_config", side_effect=lambda cfg, ver: cfg)
    return kea_client, redis_client


def _patch_sleep_to_break(mocker: Any) -> AsyncMock:
    """Patch asyncio.sleep so the loop's tail sleep raises to break the loop."""
    return mocker.patch.object(cli.asyncio, "sleep", side_effect=_StopLoop)


async def test_matching_hash_does_not_reapply(mocker: Any) -> None:
    """When Redis is unchanged and KEA's hash matches, nothing is reapplied."""
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, DESIRED_CONFIG])
    set_config = AsyncMock(return_value="HASH_A")
    get_config_hash = AsyncMock(return_value="HASH_A")
    kea_client, _ = _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    # Only the unconditional startup apply happened; no reapply on match.
    set_config.assert_awaited_once_with(DESIRED_CONFIG, version=4)
    kea_client.close.assert_awaited_once()


async def test_mismatched_hash_reapplies(mocker: Any) -> None:
    """When Redis is unchanged but KEA's hash drifts, the config is reapplied."""
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, DESIRED_CONFIG])
    set_config = AsyncMock(return_value="HASH_A")
    # startup verify -> drift detected -> reapply verify
    get_config_hash = AsyncMock(side_effect=["HASH_A", "DRIFT_HASH", "HASH_A"])
    kea_client, _ = _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    # Startup apply + reapply on drift, both with the desired config.
    assert set_config.await_args_list == [
        call(DESIRED_CONFIG, version=4),
        call(DESIRED_CONFIG, version=4),
    ]


async def test_kea_restart_bootstrap_recovery_with_unchanged_redis(
    mocker: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """A KEA restart to bootstrap config is recovered even when Redis is unchanged.

    This is the EKS-upgrade failure mode: the Kea container restarts from its
    bootstrap /etc/kea/kea-dhcp4.conf while the sidecar keeps running, so Redis
    never changes. The loop must still detect the effective-hash drift and
    reapply the desired configuration.

    This is also the only sync-loop path that counts a hash mismatch, because it
    is the only one that reads Kea's effective hash back and compares it.
    """
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, DESIRED_CONFIG])
    set_config = AsyncMock(return_value="DESIRED_HASH")
    # startup verify -> bootstrap hash after Kea restart -> reapply verify
    get_config_hash = AsyncMock(side_effect=["DESIRED_HASH", "BOOTSTRAP_HASH", "DESIRED_HASH"])
    kea_client, _ = _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    mismatches_before = _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4")

    with caplog.at_level(logging.INFO), pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    assert set_config.await_count == 2
    assert set_config.await_args_list[-1] == call(DESIRED_CONFIG, version=4)
    assert _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4") == mismatches_before + 1

    drift = [
        rec
        for rec in caplog.records
        if getattr(rec, "sync_state", None) == SyncState.DRIFT_DETECTED
    ]
    assert drift
    # The observed hash is Kea's, not a cached stand-in.
    assert drift[0].running_hash == "BOOTSTRAP_HASH"
    assert drift[0].desired_hash == "DESIRED_HASH"


async def test_redis_changed_reapplies_new_config(mocker: Any) -> None:
    """When the desired config in Redis changes, the new config is applied."""
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, CHANGED_CONFIG])
    set_config = AsyncMock(side_effect=["HASH_A", "HASH_B"])
    get_config_hash = AsyncMock(side_effect=["HASH_A", "HASH_B"])
    kea_client, _ = _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    assert set_config.await_args_list == [
        call(DESIRED_CONFIG, version=4),
        call(CHANGED_CONFIG, version=4),
    ]


async def test_config_set_failure_does_not_abort_sync(mocker: Any) -> None:
    """A failed initial config-set is retried instead of exiting the sidecar.

    Kea shares the pod with this process and may not be listening yet, so the
    first apply is a dependency call like any other. Letting it propagate would
    CrashLoopBackOff the container over an outage a restart cannot fix.
    """
    load_kea_config = AsyncMock(return_value=DESIRED_CONFIG)
    set_config = AsyncMock(side_effect=KeaException("Failed to set configuration: boom"))
    get_config_hash = AsyncMock(return_value="HASH_A")
    kea_client, redis_client = _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    config_set_before = _counter_value(
        DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4"
    )
    metric = mocker.patch.object(cli, "DHCP_CACHE_REFRESH_ERRORS", MagicMock())

    # Reaching the retry sleep proves the failure was absorbed, not raised.
    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    get_config_hash.assert_not_awaited()
    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4")
        == config_set_before + 1
    )
    metric.labels.assert_called_once_with(ip_version="4")
    metric.labels.return_value.inc.assert_called_once()
    kea_client.close.assert_awaited_once()
    redis_client.close.assert_awaited_once()


async def test_config_hash_get_failure_is_handled_without_reapply(mocker: Any) -> None:
    """A config-hash-get failure is counted as an error and does not reapply."""
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, DESIRED_CONFIG])
    set_config = AsyncMock(return_value="HASH_A")
    # startup verify succeeds; drift check raises.
    get_config_hash = AsyncMock(
        side_effect=["HASH_A", KeaException("Failed to get configuration hash: down")]
    )
    kea_client, _ = _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    metric = mocker.patch.object(cli, "DHCP_CACHE_REFRESH_ERRORS", MagicMock())
    hash_get_before = _counter_value(
        DHCP_SYNC_FAILURES, operation=SyncOperation.HASH_GET, ip_version="4"
    )

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    # Only the startup apply happened; the hash failure did not trigger a reapply.
    set_config.assert_awaited_once_with(DESIRED_CONFIG, version=4)
    metric.labels.assert_called_once_with(ip_version="4")
    metric.labels.return_value.inc.assert_called_once()
    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.HASH_GET, ip_version="4")
        == hash_get_before + 1
    )


@pytest.mark.parametrize(
    "startup_error",
    [
        KeaException("Failed to get configuration hash: down"),
        TimeoutError("KEA Request timed out, are you running within a KEA Docker Container?"),
        ClientError("Connection reset"),
    ],
    ids=["kea_exception", "timeout", "client_error"],
)
async def test_startup_hash_get_failure_does_not_abort_sync(
    mocker: Any, startup_error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    """A config-hash-get failure at startup must not abort the sync loop.

    config-set has already applied and persisted the desired config at that
    point, so only the verification read failed -- the same failure the refresh
    loop tolerates. Aborting would crash-loop the sidecar over a config that is
    actually applied. TimeoutError and aiohttp.ClientError are included because
    get_config_hash re-raises both instead of wrapping them in KeaException.

    The next successful hash read is also not confirmed drift: expected_hash is
    still unknown, so counting it as a mismatch would fire a false drift alert.
    """
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, DESIRED_CONFIG])
    set_config = AsyncMock(return_value="HASH_A")
    # Startup verification fails; the later hash read succeeds and the reapply
    # verifies. A third HASH_A is the post-reapply verification read.
    get_config_hash = AsyncMock(side_effect=[startup_error, "HASH_A", "HASH_A"])
    _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    mismatches_before = _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4")

    # Reaching the loop's tail sleep proves startup was not aborted.
    with caplog.at_level(logging.INFO), pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    # Startup apply, plus a reapply once the unverified hash is re-checked.
    assert set_config.await_args_list == [
        call(DESIRED_CONFIG, version=4),
        call(DESIRED_CONFIG, version=4),
    ]
    assert _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4") == mismatches_before
    assert not [
        rec
        for rec in caplog.records
        if getattr(rec, "sync_state", None) == SyncState.DRIFT_DETECTED
    ]


async def test_apply_verification_transport_failure_is_unverified() -> None:
    """A transport error after config-set is an unverified apply, not a retry.

    aiohttp.ClientError is not wrapped in KeaException. Letting it escape would
    make startup and reconciliation retry config-set for a config already applied.
    """
    kea_client = MagicMock()
    kea_client.set_config = AsyncMock(return_value="APPLIED_HASH")
    kea_client.get_config_hash = AsyncMock(side_effect=ClientError("Connection reset"))
    mismatches_before = _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4")
    hash_get_before = _counter_value(
        DHCP_SYNC_FAILURES, operation=SyncOperation.HASH_GET, ip_version="4"
    )

    expected_hash, verified = await cli._apply_and_verify_kea_config(kea_client, DESIRED_CONFIG, 4)

    assert expected_hash is None
    assert verified is False
    kea_client.set_config.assert_awaited_once_with(DESIRED_CONFIG, version=4)
    assert _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4") == mismatches_before
    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.HASH_GET, ip_version="4")
        == hash_get_before + 1
    )


def _counter_value(metric: Any, **labels: str) -> float:
    """Return the current value of a labeled counter (0.0 if never touched)."""
    return metric.labels(**labels)._value.get()  # noqa: SLF001


def _gauge_value(metric: Any, **labels: str) -> float:
    """Return the current value of a labeled gauge."""
    return metric.labels(**labels)._value.get()  # noqa: SLF001


def _has_child(metric: Any, *label_values: str) -> bool:
    """Report whether a labeled child exists, without creating one.

    ``metric.labels(...)`` would materialize the series being asked about, so
    the registry has to be inspected directly.
    """
    return tuple(label_values) in metric._metrics  # noqa: SLF001


def _make_clients(
    load_side_effect: list[Any],
    set_config_side_effect: Any = None,
    *,
    config_hash: str | None = "verified-hash",
) -> tuple[MagicMock, MagicMock]:
    """Build mock Kea and Redis clients wired for the observability tests."""
    kea_client = MagicMock()
    if set_config_side_effect is None:
        kea_client.set_config = AsyncMock(return_value=config_hash)
    else:
        kea_client.set_config = AsyncMock(side_effect=set_config_side_effect)
    kea_client.get_config_hash = AsyncMock(return_value=config_hash)
    kea_client.close = AsyncMock()

    redis_client = MagicMock()
    redis_client.load_kea_config = AsyncMock(side_effect=load_side_effect)
    redis_client.close = AsyncMock()
    return kea_client, redis_client


def _patch_obs_clients(kea_client: MagicMock, redis_client: MagicMock) -> Any:
    """Patch the client factories and a loop-breaking ``asyncio.sleep``."""
    return (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client),
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        patch.object(cli.asyncio, "sleep", new=AsyncMock(side_effect=_StopLoop())),
    )


async def _run_sync_until_stop(
    kea_client: MagicMock,
    redis_client: MagicMock,
    *,
    ip_version: int = 4,
    refresh_interval: int = 1,
    debug: bool = False,
) -> None:
    """Run the sync loop with mocked clients, swallowing the stop sentinel."""
    patch_kea, patch_redis, patch_sleep = _patch_obs_clients(kea_client, redis_client)
    with patch_kea, patch_redis, patch_sleep:
        try:
            await cli._sync_kea_configuration_async(ip_version, refresh_interval, debug)
        except _StopLoop:
            pass


def test_record_sync_failure_increments_operation_label() -> None:
    """Each operation label is incremented independently on failure."""
    before = {
        op: _counter_value(DHCP_SYNC_FAILURES, operation=op, ip_version="4")
        for op in (
            SyncOperation.REDIS_READ,
            SyncOperation.CONFIG_GENERATION,
            SyncOperation.CONFIG_SET,
            SyncOperation.HASH_GET,
            SyncOperation.CONFIG_TEST,
            SyncOperation.POSTGRES,
        )
    }

    for op in before:
        cli._record_sync_failure(op, 4, RuntimeError("boom"))

    for op, prior in before.items():
        assert _counter_value(DHCP_SYNC_FAILURES, operation=op, ip_version="4") == prior + 1


def test_record_sync_failure_escapes_newlines_and_hides_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The dependency-error log escapes newlines and redacts DSN credentials."""
    with caplog.at_level(logging.ERROR):
        cli._record_sync_failure(
            SyncOperation.REDIS_READ,
            4,
            RuntimeError(
                f"could not connect to postgresql://kea_user:{_SECRET_PASSWORD}"
                f"@dhcp-db.example.local/kea_dhcp\nretry"
            ),
        )

    blob = _log_blob(caplog)
    assert "\\nretry" in blob
    _assert_no_secret_leak(blob)
    assert ":<redacted>@" in blob
    assert any(rec.sync_state == SyncState.DEPENDENCY_ERROR for rec in caplog.records)

    with caplog.at_level(logging.ERROR):
        caplog.clear()
        cli._record_sync_failure(
            SyncOperation.REDIS_READ,
            4,
            RuntimeError(f"could not connect to redis://:{_SECRET_PASSWORD}@localhost:6379/0"),
        )
    blob = _log_blob(caplog)
    _assert_no_secret_leak(blob)
    assert ":<redacted>@" in blob


async def test_sync_loop_records_redis_read_failure() -> None:
    """A Redis read error in the loop increments the redis_read failure label."""
    initial = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[initial, ConnectionError("redis down")],
    )
    before = _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.REDIS_READ, ip_version="4")

    await _run_sync_until_stop(kea_client, redis_client)

    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.REDIS_READ, ip_version="4")
        == before + 1
    )


async def test_sync_loop_refresh_error_log_redacts_redis_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The reconcile loop's Redis-read error log must not leak a Redis DSN password.

    The read has its own handler (separate from the outer reconcile handler) so
    that an unreachable Redis cannot skip the drift check, so this asserts that
    handler's message rather than the outer one.
    """
    initial = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[
            initial,
            ConnectionError(f"redis://:{_SECRET_PASSWORD}@localhost:6379/0"),
        ],
    )

    with caplog.at_level(logging.ERROR):
        await _run_sync_until_stop(kea_client, redis_client)

    blob = _log_blob(caplog)
    _assert_no_secret_leak(blob)
    assert ":<redacted>@" in blob
    assert "Error loading the desired KEA config from Redis:" in caplog.text


async def test_sync_loop_records_config_set_failure() -> None:
    """A Kea config-set error increments the config_set failure label."""
    initial = {"Dhcp4": {"subnet4": []}}
    changed = {"Dhcp4": {"subnet4": [{"subnet": "10.0.0.0/24"}]}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[initial, changed],
        set_config_side_effect=["verified-hash", RuntimeError("config-set failed")],
    )
    before = _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4")

    await _run_sync_until_stop(kea_client, redis_client)

    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4")
        == before + 1
    )


def _patch_sleep_after_one_retry(mocker: Any) -> None:
    """Allow a single startup retry, then break out at the loop's tail sleep."""
    sleeps = {"n": 0}

    async def sleep(_seconds: float) -> None:
        sleeps["n"] += 1
        if sleeps["n"] > 1:
            raise _StopLoop()

    mocker.patch.object(cli.asyncio, "sleep", new=sleep)


async def test_startup_survives_a_redis_outage(mocker: Any) -> None:
    """Redis being down before the first apply must not exit the sidecar."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[ConnectionError("redis down"), config, config],
    )
    before = _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.REDIS_READ, ip_version="4")
    _patch_sleep_after_one_retry(mocker)

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client),
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        pytest.raises(_StopLoop),
    ):
        await cli._sync_kea_configuration_async(4, 1, False)

    # The outage was counted, and the loop went on to apply once Redis returned.
    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.REDIS_READ, ip_version="4")
        == before + 1
    )
    kea_client.set_config.assert_awaited_once()


async def test_sync_client_timeout_follows_kea_op_timeout(mocker: Any) -> None:
    """The Kea client's HTTP timeout must track the sync kea_timeout.

    Otherwise a shorter inner client timeout fires before the asyncio.wait_for
    deadline and raising kea_timeout has no effect.
    """
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(load_side_effect=[config, config])
    mocker.patch.object(cli, "KEA_OP_TIMEOUT_SECONDS", 37.0)
    _patch_sleep_after_one_retry(mocker)

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client) as from_config,
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        pytest.raises(_StopLoop),
    ):
        await cli._sync_kea_configuration_async(4, 1, False)

    assert from_config.call_args.kwargs["timeout_seconds"] == 37.0
    assert from_config.call_args.kwargs["attached"] is True


async def test_ini_sync_timeout_sets_client_and_apply_deadlines(
    mocker: Any, sync_ini: Callable[..., None]
) -> None:
    """[dhcp.sync] kea_timeout overrides the default for every Kea deadline."""
    sync_ini(kea_timeout="40")
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(load_side_effect=[config, config])
    mocker.patch.object(cli, "KEA_OP_TIMEOUT_SECONDS", 37.0)
    apply = mocker.patch.object(
        cli, "_apply_and_verify_kea_config", wraps=cli._apply_and_verify_kea_config
    )
    _patch_sleep_after_one_retry(mocker)

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client) as from_config,
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        pytest.raises(_StopLoop),
    ):
        await cli._sync_kea_configuration_async(4, 1, False)

    assert from_config.call_args.kwargs["timeout_seconds"] == 40.0
    assert apply.await_args.args[3] == 40.0


async def test_sync_redis_reads_keep_the_startup_redis_timeout(
    mocker: Any, sync_ini: Callable[..., None]
) -> None:
    """Every Redis read uses the redis_timeout the recorded heartbeat threshold was built from."""
    sync_ini(redis_timeout="7")
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(load_side_effect=[config, config])
    original_load = cli._load_kea_config_with_timeout

    async def load_then_change_ini(*args: Any) -> dict[str, Any] | None:
        result = await original_load(*args)
        sync_ini(redis_timeout="120")
        return result

    load = mocker.patch.object(
        cli, "_load_kea_config_with_timeout", side_effect=load_then_change_ini
    )
    _patch_sleep_after_one_retry(mocker)

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client),
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        pytest.raises(_StopLoop),
    ):
        await cli._sync_kea_configuration_async(4, 1, False)

    assert load.await_count >= 2
    assert {call.args[2] for call in load.await_args_list} == {7.0}


@pytest.mark.parametrize(
    ("options", "refresh_interval", "expected"),
    [
        ({}, 10, 90.0),
        ({"kea_timeout": "60"}, 10, 220.0),
        ({"kea_timeout": "60"}, 60, 270.0),
        ({}, 300, 375.0),
        ({"redis_timeout": "40"}, 10, 115.0),
        ({"heartbeat_max_age": "300"}, 10, 300.0),
        ({"heartbeat_max_age": "30"}, 10, 85.0),
    ],
)
def test_sync_heartbeat_max_age_covers_one_sync_iteration(
    sync_ini: Callable[..., None],
    options: dict[str, str],
    refresh_interval: int,
    expected: float,
) -> None:
    """heartbeat_max_age is a floor, raised to cover the sleep plus a long sync iteration."""
    sync_ini(**options)

    assert cli._sync_heartbeat_max_age(cli.load_config(), refresh_interval) == expected


@pytest.mark.parametrize("value", ["0", "-1", "inf", "nan", "soon"])
def test_invalid_kea_timeout_is_rejected_before_sync(
    sync_ini: Callable[..., None], value: str
) -> None:
    sync_ini(kea_timeout=value)

    with pytest.raises(click.ClickException, match="kea_timeout"):
        cli._validate_sync_settings()


async def test_startup_survives_a_kea_outage(mocker: Any) -> None:
    """Kea not yet listening before the first apply must not exit the sidecar."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[config, config],
        set_config_side_effect=[ConnectionError("kea down"), "verified-hash"],
    )
    before = _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4")
    _patch_sleep_after_one_retry(mocker)

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client),
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        pytest.raises(_StopLoop),
    ):
        await cli._sync_kea_configuration_async(4, 1, False)

    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4")
        == before + 1
    )
    # The apply was retried, not abandoned.
    assert kea_client.set_config.await_count == 2


async def test_startup_apply_error_log_redacts_redis_password(
    mocker: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The startup retry's error log must not leak a DSN password."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[config, config],
        set_config_side_effect=[
            RuntimeError(f"postgresql://kea:{_SECRET_PASSWORD}@lease-db:5432/kea"),
            "verified-hash",
        ],
    )
    _patch_sleep_after_one_retry(mocker)

    with caplog.at_level(logging.ERROR):
        with (
            patch.object(cli.KeaClient, "from_config", return_value=kea_client),
            patch.object(cli.RedisClient, "from_config", return_value=redis_client),
            pytest.raises(_StopLoop),
        ):
            await cli._sync_kea_configuration_async(4, 1, False)

    blob = _log_blob(caplog)
    _assert_no_secret_leak(blob)
    assert ":<redacted>@" in blob
    assert "Error applying the initial KEA config (attempt 1/" in caplog.text


async def test_desired_config_update_is_not_counted_as_drift(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A new config in Redis is a desired-state update, not confirmed Kea drift.

    Only two Redis snapshots are compared on this path; Kea's effective hash is
    never read. Counting it as a hash mismatch would fire drift alerts on every
    routine config push.
    """
    initial = {"Dhcp4": {"subnet4": []}}
    changed = {"Dhcp4": {"subnet4": [{"subnet": "10.0.0.0/24"}]}}
    kea_client, redis_client = _make_clients(load_side_effect=[initial, changed])
    before = _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4")

    with caplog.at_level(logging.INFO):
        await _run_sync_until_stop(kea_client, redis_client)

    assert _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4") == before

    states = {getattr(rec, "sync_state", None) for rec in caplog.records}
    assert SyncState.DESIRED_CONFIG_UPDATED in states
    assert SyncState.DRIFT_DETECTED not in states
    assert SyncState.APPLYING in states
    assert SyncState.IN_SYNC in states

    updates = [
        rec
        for rec in caplog.records
        if getattr(rec, "sync_state", None) == SyncState.DESIRED_CONFIG_UPDATED
    ]
    assert updates
    update = updates[0]
    # No running_hash: this path never observed Kea's effective hash.
    assert not hasattr(update, "running_hash")
    assert update.desired_hash != update.previous_desired_hash


async def test_sync_loop_updates_last_successful_sync_gauge() -> None:
    """A successful one-shot sync sets the last-successful-sync gauge."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(load_side_effect=[config])

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client),
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        patch.object(cli.time, "time", return_value=1_800_000_000.0),
    ):
        # refresh_interval=0 => run once and return, no monitoring loop.
        await cli._sync_kea_configuration_async(4, 0, False)

    assert _gauge_value(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, ip_version="4") == 1_800_000_000.0
    kea_client.set_config.assert_awaited_once()
    kea_client.get_config_hash.assert_awaited_once()


async def test_one_shot_sync_fails_when_hash_publication_fails(mocker: Any) -> None:
    """Run-once mode reports failure because it has no loop to retry publication."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(load_side_effect=[config])
    mocker.patch.object(cli, "write_expected_config_hash", return_value=False)

    with (
        patch.object(cli.KeaClient, "from_config", return_value=kea_client),
        patch.object(cli.RedisClient, "from_config", return_value=redis_client),
        pytest.raises(KeaException, match="Failed to publish verified KEA DHCPv4"),
    ):
        await cli._sync_kea_configuration_async(4, 0, False)


def test_mark_verified_sync_publishes_expected_hash(
    tmp_path: Path,
) -> None:
    """A verified sync publishes the checksum consumed by readiness probes."""
    expected_hash_file = tmp_path / "expected-config-hash-v4"

    published = cli._mark_verified_sync(4, "verified-hash", recovered=False, log=False)

    assert published is True
    assert expected_hash_file.read_text(encoding="ascii") == "verified-hash\n"


def test_mark_verified_sync_does_not_mark_success_when_hash_write_fails(mocker: Any) -> None:
    """A failed readiness publication leaves successful-sync signals unchanged."""
    before = _gauge_value(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, ip_version="4")
    mocker.patch.object(cli, "write_expected_config_hash", return_value=False)
    log_sync_state = mocker.patch.object(cli, "_log_sync_state")

    published = cli._mark_verified_sync(4, "verified-hash", recovered=False)

    assert published is False
    assert _gauge_value(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, ip_version="4") == before
    log_sync_state.assert_not_called()


async def test_sync_loop_retries_failed_hash_publication(mocker: Any) -> None:
    """The monitoring iteration republishes a hash that startup could not write."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[config, config],
        config_hash="verified-hash",
    )
    write_expected_hash = mocker.patch.object(
        cli,
        "write_expected_config_hash",
        side_effect=[False, True],
    )

    await _run_sync_until_stop(kea_client, redis_client)

    assert write_expected_hash.call_args_list == [
        call("verified-hash", 4),
        call("verified-hash", 4),
    ]


async def test_sync_loop_does_not_mark_verified_when_hash_unavailable() -> None:
    """Two missing hashes are not a verified match; the gauge must stay put."""
    config = {"Dhcp4": {"subnet4": []}}
    kea_client, redis_client = _make_clients(
        load_side_effect=[config, config],
        config_hash=None,
    )
    before = _gauge_value(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, ip_version="4")

    await _run_sync_until_stop(kea_client, redis_client)

    assert _gauge_value(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, ip_version="4") == before


async def test_sync_loop_logs_waiting_for_initial_redis_config(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The loop emits the waiting-for-initial-Redis-config state until config exists."""
    config = {"Dhcp4": {"subnet4": []}}
    # First read: nothing in Redis (waiting), second read: config appears.
    kea_client, redis_client = _make_clients(load_side_effect=[None, config])

    with caplog.at_level(logging.INFO):
        with (
            patch.object(cli.KeaClient, "from_config", return_value=kea_client),
            patch.object(cli.RedisClient, "from_config", return_value=redis_client),
            patch.object(cli.asyncio, "sleep", new=AsyncMock()),
        ):
            await cli._sync_kea_configuration_async(4, 0, False)

    states = {getattr(rec, "sync_state", None) for rec in caplog.records}
    assert SyncState.WAITING_FOR_INITIAL_REDIS_CONFIG in states


async def test_sync_loop_never_logs_secrets_or_full_config(
    caplog: pytest.LogCaptureFixture,
    custom_ini: Any,
) -> None:
    """Lease-DB credentials and full config bodies must never appear in logs."""
    custom_ini(_INI_WITH_SECRET)

    # Marker embedded in the config body to prove full configs are not logged.
    config_marker = "UNIQUE-CONFIG-MARKER-9f3a"
    initial = {"Dhcp4": {"subnet4": [], "note": config_marker}}
    changed = {"Dhcp4": {"subnet4": [{"subnet": "10.0.0.0/24"}], "note": config_marker}}
    kea_client, redis_client = _make_clients(load_side_effect=[initial, changed])

    with caplog.at_level(logging.DEBUG):
        await _run_sync_until_stop(kea_client, redis_client, debug=True)

    blob = _log_blob(caplog)
    _assert_no_secret_leak(blob)
    assert config_marker not in blob
    # The lease-database dict that inject_lease_db_config adds must not leak.
    assert "lease-database" not in blob


def test_sync_kea_configuration_starts_metrics_server() -> None:
    """The click command must export this process's registry before the loop.

    The reconcile metrics live in config-sync-v4, which has no other HTTP
    server. Without this call they are unreachable from the PodMonitor.
    """
    with (
        patch.object(cli, "start_http_server") as start_http_server,
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_sync_kea_configuration_async"),
        patch.object(cli.asyncio, "run"),
    ):
        cli.sync_kea_configuration.callback(
            ini_file="/tmp/nv-config-manager.ini",
            ip_version=4,
            refresh_interval=0,
            heartbeat_file=cli.DEFAULT_HEARTBEAT_FILE,
            debug=True,
        )

    start_http_server.assert_called_once_with(cli.CONFGEN_METRICS_PORT)


def test_sync_kea_configuration_continues_when_metrics_port_is_bound(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A metrics bind failure must not prevent the reconcile loop from starting."""
    with (
        patch.object(cli, "start_http_server", side_effect=OSError("address already in use")),
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_sync_kea_configuration_async"),
        patch.object(cli.asyncio, "run") as asyncio_run,
        caplog.at_level(logging.ERROR),
    ):
        cli.sync_kea_configuration.callback(
            ini_file="/tmp/nv-config-manager.ini",
            ip_version=4,
            refresh_interval=0,
            heartbeat_file=cli.DEFAULT_HEARTBEAT_FILE,
            debug=True,
        )

    asyncio_run.assert_called_once()
    assert "continuing without metrics export" in caplog.text


def test_confgen_metrics_port_is_scrapeable() -> None:
    """CONFGEN_METRICS_PORT must match the chart ports, PodMonitors, and NetworkPolicy.

    Prometheus scrapes named ports declared on the pod, and NetworkPolicy
    enumerates those ports for the monitoring namespace. If any of these sites
    drifts, the metrics exist in-process but are never collected. Both confgen
    processes are covered: config-refresh-v4 is a separate Deployment, so it
    needs its own named port and PodMonitor endpoint.
    """
    repo = Path(__file__).resolve().parents[3]
    dhcp_yaml = (repo / "deploy/helm/templates/dhcp.yaml").read_text()
    monitoring_yaml = (repo / "deploy/helm/templates/monitoring.yaml").read_text()
    policy_yaml = (repo / "deploy/helm/templates/network-policy.yaml").read_text()

    port = cli.CONFGEN_METRICS_PORT
    assert f"containerPort: {port}" in dhcp_yaml
    assert "name: sync-metrics" in dhcp_yaml
    assert "name: refresh-metrics" in dhcp_yaml
    assert "port: sync-metrics" in monitoring_yaml
    assert "port: refresh-metrics" in monitoring_yaml
    assert f"port: {port}" in policy_yaml


def test_refresh_kea_configuration_starts_metrics_server() -> None:
    """config_generation / config_test are counted here, so this process must export.

    The config-sync-v4 registry is in a different pod and never sees them.
    """
    with (
        patch.object(cli, "start_http_server") as start_http_server,
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_refresh_loop_async"),
        patch.object(cli.asyncio, "run"),
    ):
        cli.refresh_kea_configuration.callback(
            ini_file="/tmp/nv-config-manager.ini",
            ip_version=4,
            check=False,
            refresh_interval=300,
            debug=True,
        )

    start_http_server.assert_called_once_with(cli.CONFGEN_METRICS_PORT)


def test_refresh_kea_configuration_check_mode_skips_metrics_server() -> None:
    """--check is a one-shot validation run; nothing can scrape it before it exits."""
    with (
        patch.object(cli, "start_http_server") as start_http_server,
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_refresh_loop_async"),
        patch.object(cli.asyncio, "run"),
    ):
        cli.refresh_kea_configuration.callback(
            ini_file="/tmp/nv-config-manager.ini",
            ip_version=4,
            check=True,
            refresh_interval=0,
            debug=True,
        )

    start_http_server.assert_not_called()


@pytest.mark.parametrize(("refresh_interval", "watched"), [(300, True), (0, False)])
def test_refresh_kea_configuration_watches_the_ini_only_when_looping(
    config_watch: MagicMock, refresh_interval: int, watched: bool
) -> None:
    """The loop keeps the DCIM, Redis and Kea clients it built at startup.

    Restarting the DHCP API container does not restart this one, so a rotated
    credential would go unused unless this process watches the file itself. A
    one-shot run reads the file and exits, so it has nothing to restart for.
    """
    with (
        patch.object(cli, "start_http_server"),
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_refresh_loop_async"),
        patch.object(cli.asyncio, "run"),
    ):
        cli.refresh_kea_configuration.callback(
            ini_file="/tmp/nv-config-manager.ini",
            ip_version=4,
            check=False,
            refresh_interval=refresh_interval,
            debug=True,
        )

    assert config_watch.called is watched


@pytest.mark.parametrize(("refresh_interval", "watched"), [(10, True), (0, False)])
def test_sync_kea_configuration_watches_the_ini_only_when_looping(
    config_watch: MagicMock, refresh_interval: int, watched: bool
) -> None:
    """config-sync-v4 is its own container and holds its own startup clients."""
    with (
        patch.object(cli, "start_http_server"),
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_sync_kea_configuration_async"),
        patch.object(cli.asyncio, "run"),
    ):
        cli.sync_kea_configuration.callback(
            ini_file="/tmp/nv-config-manager.ini",
            ip_version=4,
            refresh_interval=refresh_interval,
            heartbeat_file=cli.DEFAULT_HEARTBEAT_FILE,
            debug=True,
        )

    assert config_watch.called is watched


def test_sigterm_stops_a_loop_cleanly(caplog: pytest.LogCaptureFixture) -> None:
    """The loops are PID 1 in their containers, where an unhandled SIGTERM is dropped."""
    closed = []

    async def loop() -> None:
        cli._cancel_on_sigterm()
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.sleep(30)
        finally:
            closed.append(True)

    with caplog.at_level(logging.INFO):
        cli._run_until_sigterm(loop(), periodic=True)

    assert closed == [True]
    assert "Received SIGTERM, stopping" in caplog.text


def test_a_cancelled_one_shot_run_does_not_report_success() -> None:
    """A one-shot run that did not finish must not look like one that did."""

    async def cancelled() -> None:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        cli._run_until_sigterm(cancelled(), periodic=False)


@pytest.mark.parametrize(("refresh_interval", "handled"), [(300, True), (0, False)])
async def test_only_a_periodic_refresh_stops_cleanly_on_sigterm(
    refresh_interval: int, handled: bool
) -> None:
    """A one-shot run must not report success for work a shutdown cut short."""
    with (
        patch.object(cli, "_cancel_on_sigterm") as cancel_on_sigterm,
        patch.object(cli, "load_config", side_effect=_StopLoop),
        pytest.raises(_StopLoop),
    ):
        await cli._refresh_loop_async(4, False, refresh_interval)

    assert cancel_on_sigterm.called is handled


@pytest.mark.parametrize(("refresh_interval", "handled"), [(10, True), (0, False)])
async def test_only_a_periodic_sync_stops_cleanly_on_sigterm(
    refresh_interval: int, handled: bool
) -> None:
    """A one-shot sync has the same contract as a one-shot refresh."""
    with (
        patch.object(cli, "_cancel_on_sigterm") as cancel_on_sigterm,
        patch.object(cli, "load_config", side_effect=_StopLoop),
        pytest.raises(_StopLoop),
    ):
        await cli._sync_kea_configuration_async(4, refresh_interval, True)

    assert cancel_on_sigterm.called is handled


def test_exception_handler_redacts_credentials(caplog: pytest.LogCaptureFixture) -> None:
    """Tracked operations re-raise, so the unhandled-exception path must redact too.

    ``_record_sync_failure`` sanitizes before counting, but the exception keeps
    travelling and ends up here. Logging it raw would undo that redaction.
    """
    try:
        raise RuntimeError(
            f"could not connect to postgresql://kea_user:{_SECRET_PASSWORD}@dhcp-db/kea_dhcp"
        )
    except RuntimeError as exc:
        with caplog.at_level(logging.ERROR):
            cli._exception_handler(type(exc), exc, exc.__traceback__)

    blob = _log_blob(caplog)
    _assert_no_secret_leak(blob)
    assert ":<redacted>@" in blob
    # Stack frames carry no exception message, so they are still attached.
    assert "test_exception_handler_redacts_credentials" in blob


async def test_refresh_counts_config_test_rejection() -> None:
    """KEA reports a validation rejection as ``(False, error)`` instead of raising.

    The tracked-operation wrapper sees a successful await, so without an explicit
    increment the config_test label would never move.
    """
    kea_client = MagicMock()
    kea_client.get_config = AsyncMock(return_value=[{"arguments": {}}])
    kea_client.test_config = AsyncMock(return_value=(False, "subnet4[0] is malformed"))
    redis_client = MagicMock()
    redis_client.persist_kea_config = AsyncMock()
    before = _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_TEST, ip_version="4")

    with (
        patch.object(cli, "generate_config", AsyncMock(return_value=DESIRED_CONFIG)),
        pytest.raises(click.ClickException, match="Generated configuration is invalid"),
    ):
        await cli._refresh_kea_configuration_async(
            MagicMock(), kea_client, redis_client, 4, check=False
        )

    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_TEST, ip_version="4")
        == before + 1
    )
    redis_client.persist_kea_config.assert_not_awaited()


@contextlib.asynccontextmanager
async def _patched_refresh_loop(
    refresh: AsyncMock,
) -> AsyncIterator[AsyncMock]:
    """Run ``_refresh_loop_async`` against mocked dependencies and a mocked cycle."""

    @contextlib.asynccontextmanager
    async def _session(_config: Any) -> AsyncIterator[MagicMock]:
        yield MagicMock()

    with (
        patch.object(cli, "load_config", MagicMock()),
        patch.object(cli, "KeaClient", MagicMock(from_config=MagicMock(return_value=AsyncMock()))),
        patch.object(
            cli, "RedisClient", MagicMock(from_config=MagicMock(return_value=AsyncMock()))
        ),
        patch.object(cli, "dcim_client_session", _session),
        patch.object(cli, "_refresh_kea_configuration_async", refresh),
        patch.object(cli.asyncio, "sleep", AsyncMock()) as sleep,
    ):
        yield sleep


async def test_refresh_cycle_retries_a_read_the_dcim_cancelled() -> None:
    """A replica cancelling one read is not a reason to drop the cycle.

    The counter tracks skipped cycles, so a retry that goes on to publish must
    leave it alone -- otherwise a healthy pod reports skips it never made.
    """
    refresh = AsyncMock(side_effect=[DCIMReadCancelledError("replica cancelled"), False])
    before = _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.READ_CANCELLED)

    with (
        patch.object(cli, "_refresh_kea_configuration_async", refresh),
        patch.object(cli.asyncio, "sleep", AsyncMock()),
    ):
        assert (
            await cli._refresh_cycle_async(MagicMock(), MagicMock(), MagicMock(), 4, check=False)
            is False
        )

    assert refresh.await_count == 2
    assert _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.READ_CANCELLED) == before


async def test_refresh_cycle_stops_retrying_reads_that_keep_being_cancelled() -> None:
    """Every attempt re-reads the whole inventory, so the retries have to be bounded."""
    refresh = AsyncMock(side_effect=DCIMReadCancelledError("replica cancelled"))

    with (
        patch.object(cli, "_refresh_kea_configuration_async", refresh),
        patch.object(cli.asyncio, "sleep", AsyncMock()),
        pytest.raises(DCIMReadCancelledError),
    ):
        await cli._refresh_cycle_async(MagicMock(), MagicMock(), MagicMock(), 4, check=False)

    assert refresh.await_count == cli.CANCELLED_READ_ATTEMPTS


async def test_cancelled_read_is_not_recorded_as_a_generation_failure() -> None:
    """The loop retries or skips the cycle itself; a recovered read must not log an error."""
    before = _counter_value(
        DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_GENERATION, ip_version="4"
    )

    with pytest.raises(DCIMReadCancelledError):
        await cli._track_sync_operation(
            SyncOperation.CONFIG_GENERATION,
            4,
            AsyncMock(side_effect=DCIMReadCancelledError("replica cancelled"))(),
        )

    assert (
        _counter_value(
            DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_GENERATION, ip_version="4"
        )
        == before
    )


async def test_refresh_loop_skips_a_cycle_whose_reads_kept_being_cancelled() -> None:
    """The crash this replaces: the pod exited and re-ran straight into the same replica.

    The skip is still visible: ``cache_last_refresh_timestamp`` is written with
    the config, so not publishing is what the ten-minute refresh alert sees.
    """
    refresh = AsyncMock(
        side_effect=[DCIMReadCancelledError("replica cancelled")] * cli.CANCELLED_READ_ATTEMPTS
        + [True]
    )
    before = _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.READ_CANCELLED)

    async with _patched_refresh_loop(refresh) as sleep:
        await cli._refresh_loop_async(4, check=False, refresh_interval=300)

    assert refresh.await_count == cli.CANCELLED_READ_ATTEMPTS + 1
    sleep.assert_any_await(300)
    # Once per skipped cycle: counting each attempt would report this skip twice.
    assert _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.READ_CANCELLED) == before + 1


async def test_refresh_loop_fails_a_one_shot_run_whose_reads_were_cancelled() -> None:
    """Without an interval there is no later cycle to recover in, so it must surface."""
    refresh = AsyncMock(side_effect=DCIMReadCancelledError("replica cancelled"))
    before = _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.READ_CANCELLED)

    async with _patched_refresh_loop(refresh):
        with pytest.raises(DCIMReadCancelledError):
            await cli._refresh_loop_async(4, check=False, refresh_interval=0)

    # A failed one-shot run is not a skipped periodic cycle.
    assert _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.READ_CANCELLED) == before


def _server_error(status: int) -> ClientResponseError:
    return ClientResponseError(request_info=MagicMock(), history=(), status=status, message="error")


@pytest.mark.parametrize(
    "error",
    [
        _server_error(500),
        _server_error(503),
        TimeoutError(),
        ClientConnectionError("connection refused"),
        DCIMConnectivityError("unreachable"),
    ],
    ids=["500", "503", "timeout", "connection", "provider-connectivity"],
)
async def test_refresh_reports_a_dcim_it_could_not_reach_as_unavailable(
    error: BaseException,
) -> None:
    """A database failover answers 500s and timeouts for a minute or two, then recovers."""
    kea_client = MagicMock()
    kea_client.get_config = AsyncMock(return_value=[{"arguments": {}}])
    redis_client = MagicMock()
    redis_client.persist_kea_config = AsyncMock()

    with (
        patch.object(cli, "generate_config", AsyncMock(side_effect=error)),
        pytest.raises(DCIMConnectivityError),
    ):
        await cli._refresh_kea_configuration_async(
            MagicMock(), kea_client, redis_client, 4, check=False
        )

    redis_client.persist_kea_config.assert_not_awaited()


async def test_refresh_does_not_report_a_dcim_client_error_as_unavailable() -> None:
    """A rejected request fails identically every cycle, so it must still restart the pod."""
    kea_client = MagicMock()
    kea_client.get_config = AsyncMock(return_value=[{"arguments": {}}])

    with (
        patch.object(cli, "generate_config", AsyncMock(side_effect=_server_error(400))),
        pytest.raises(ClientResponseError),
    ):
        await cli._refresh_kea_configuration_async(
            MagicMock(), kea_client, MagicMock(), 4, check=False
        )


async def test_refresh_does_not_blame_the_dcim_for_a_kea_timeout() -> None:
    """Kea raises the same timeout type; only a failure reading the DCIM is classified."""
    kea_client = MagicMock()
    kea_client.get_config = AsyncMock(return_value=[{"arguments": {}}])
    kea_client.test_config = AsyncMock(side_effect=TimeoutError())

    with (
        patch.object(cli, "generate_config", AsyncMock(return_value=DESIRED_CONFIG)),
        pytest.raises(TimeoutError),
    ):
        await cli._refresh_kea_configuration_async(
            MagicMock(), kea_client, MagicMock(), 4, check=False
        )


async def test_refresh_loop_skips_a_cycle_while_the_dcim_is_unavailable() -> None:
    """The crash this replaces: a DCIM failover restarted the pod into a CrashLoopBackOff."""
    refresh = AsyncMock(side_effect=[DCIMConnectivityError("500 Internal Server Error"), True])
    before = _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.UNAVAILABLE)

    async with _patched_refresh_loop(refresh) as sleep:
        await cli._refresh_loop_async(4, check=False, refresh_interval=300)

    # Not retried within the cycle: a failover outlasts any short retry.
    assert refresh.await_count == 2
    sleep.assert_any_await(300)
    assert _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.UNAVAILABLE) == before + 1


async def test_refresh_loop_redacts_a_provider_connectivity_error_it_skips(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A provider raises this type directly, so its message never went through redaction."""
    refresh = AsyncMock(
        side_effect=[DCIMConnectivityError("connect failed: password=hunter2"), True]
    )

    async with _patched_refresh_loop(refresh):
        with caplog.at_level(logging.ERROR):
            await cli._refresh_loop_async(4, check=False, refresh_interval=300)

    skip_logs = [r.getMessage() for r in caplog.records if "DCIM was unavailable" in r.getMessage()]
    assert skip_logs
    assert all("hunter2" not in message for message in skip_logs)


async def test_refresh_loop_fails_a_one_shot_run_while_the_dcim_is_unavailable() -> None:
    """Without an interval there is no later cycle to recover in, so it must surface."""
    refresh = AsyncMock(side_effect=DCIMConnectivityError("500 Internal Server Error"))
    before = _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.UNAVAILABLE)

    async with _patched_refresh_loop(refresh):
        with pytest.raises(DCIMConnectivityError):
            await cli._refresh_loop_async(4, check=False, refresh_interval=0)

    assert _counter_value(DHCP_QUERY_ERRORS, error_type=QueryErrorType.UNAVAILABLE) == before


async def test_refresh_check_mode_reports_invalid_config() -> None:
    """--check must fail on a rejected config rather than logging it as valid."""
    kea_client = MagicMock()
    kea_client.get_config = AsyncMock(return_value=[{"arguments": {}}])
    kea_client.test_config = AsyncMock(return_value=(False, "subnet4[0] is malformed"))

    with (
        patch.object(cli, "generate_config", AsyncMock(return_value=DESIRED_CONFIG)),
        pytest.raises(click.ClickException, match="Generated configuration is invalid"),
    ):
        await cli._refresh_kea_configuration_async(
            MagicMock(), kea_client, MagicMock(), 4, check=True
        )


async def test_refresh_rejection_message_redacts_quoted_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A KEA rejection echoes the offending config, so Click must not render it raw.

    The config is JSON, so the lease-DB password arrives as a quoted key. Both
    the CLI message and the failure log have to redact it.
    """
    rejection = (
        '{"Dhcp4": {"lease-database": {"type": "postgresql", '
        f'"password": "{_SECRET_PASSWORD}"}}}}}} is malformed'
    )
    kea_client = MagicMock()
    kea_client.get_config = AsyncMock(return_value=[{"arguments": {}}])
    kea_client.test_config = AsyncMock(return_value=(False, rejection))

    with (
        patch.object(cli, "generate_config", AsyncMock(return_value=DESIRED_CONFIG)),
        caplog.at_level(logging.ERROR),
        pytest.raises(click.ClickException) as excinfo,
    ):
        await cli._refresh_kea_configuration_async(
            MagicMock(), kea_client, MagicMock(), 4, check=True
        )

    _assert_no_secret_leak(str(excinfo.value))
    assert '"password": <redacted>' in str(excinfo.value)
    _assert_no_secret_leak(_log_blob(caplog))


def test_redact_secrets_covers_quoted_and_bare_keys() -> None:
    """Every assignment spelling redacts, including asymmetric and spaced values."""
    assert cli._redact_secrets("password=hunter2") == "password=<redacted>"
    assert cli._redact_secrets("password: hunter2") == "password: <redacted>"
    assert cli._redact_secrets('"password": "hunter2"') == '"password": <redacted>'
    assert cli._redact_secrets("'passwd': 'hunter2'") == "'passwd': <redacted>"
    # A bare-run fallback would stop at the first space and leak the remainder.
    assert cli._redact_secrets('"secret": "a b c"') == '"secret": <redacted>'
    # Quotes are matched independently, so malformed pairing still redacts.
    assert "hunter2" not in cli._redact_secrets('password": "hunter2"')
    assert "hunter2" not in cli._redact_secrets('password\' : "hunter2"')
    # An escaped quote inside the value must not terminate the match early.
    assert "secret" not in cli._redact_secrets(r'"password": "a\"secret"')
    assert cli._redact_secrets(r'"password": "a\"secret"') == '"password": <redacted>'
    assert cli._redact_secrets("no secrets here") == "no secrets here"


def test_redact_secrets_consumes_a_dsn_password_containing_an_at_sign() -> None:
    """A DSN password may itself contain ``@``, and must still redact whole.

    Stopping the password at the first ``@`` leaves the rest of it in the log
    and only removes the leading fragment, which defeats the redaction while
    still satisfying a plain ``secret not in text`` assertion.
    """
    # Generate credentials at runtime: exercise embedded @ characters without
    # committing static credential-shaped URLs that secret scanners must flag.
    examples = []
    expected = []
    for scheme, user, host, path in (
        ("redis", "", "localhost:6379", "/0"),
        ("postgresql", "kea", "lease-db:5432", "/kea"),
    ):
        password = f"test@{secrets.token_hex(12)}@value"
        original = urlunsplit((scheme, f"{user}:{password}@{host}", path, "", ""))
        redacted = urlunsplit((scheme, f"{user}:<redacted>@{host}", path, "", ""))
        assert cli._redact_secrets(original) == redacted
        examples.append(original)
        expected.append(redacted)
    # No userinfo to redact: the host:port must survive untouched.
    assert cli._redact_secrets("redis://localhost:6379/0") == "redis://localhost:6379/0"
    # Two DSNs in one message are redacted independently.
    assert cli._redact_secrets(" ".join(examples)) == " ".join(expected)


async def test_apply_verification_mismatch_counts_drift() -> None:
    """A config-set / config-hash-get disagreement is drift and must be counted.

    Both calls return successfully, so this raise bypasses the tracked-operation
    wrappers entirely.
    """
    kea_client = MagicMock()
    kea_client.set_config = AsyncMock(return_value="APPLIED_HASH")
    kea_client.get_config_hash = AsyncMock(return_value="SOMETHING_ELSE")
    mismatches_before = _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4")
    failures_before = _counter_value(
        DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4"
    )

    with pytest.raises(KeaException, match="does not match"):
        await cli._apply_and_verify_kea_config(kea_client, DESIRED_CONFIG, 4)

    assert _counter_value(DHCP_CONFIG_HASH_MISMATCHES, ip_version="4") == mismatches_before + 1
    assert (
        _counter_value(DHCP_SYNC_FAILURES, operation=SyncOperation.CONFIG_SET, ip_version="4")
        == failures_before + 1
    )


# Unused IP versions, so these assertions see a registry no other test has touched.
_SYNC_SEED_VERSION = 94
_REFRESH_SEED_VERSION = 96


def test_initialize_sync_metrics_seeds_series_before_first_sync() -> None:
    """A pod whose initial sync never succeeds must still export a stale gauge.

    prometheus_client creates a labeled child on first use, so without seeding
    there would be no series at all -- and an alert on the age of a missing
    series cannot fire.
    """
    version = str(_SYNC_SEED_VERSION)
    initialize_sync_metrics(_SYNC_SEED_VERSION)

    assert _gauge_value(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, ip_version=version) == 0
    for operation in (
        SyncOperation.REDIS_READ,
        SyncOperation.CONFIG_SET,
        SyncOperation.HASH_GET,
        SyncOperation.POSTGRES,
    ):
        assert _has_child(DHCP_SYNC_FAILURES, operation, version)
    # Recorded by config-refresh-v4, whose registry is in another pod; seeding
    # them here would export series that can never move off zero.
    assert not _has_child(DHCP_SYNC_FAILURES, SyncOperation.CONFIG_GENERATION, version)
    assert not _has_child(DHCP_SYNC_FAILURES, SyncOperation.CONFIG_TEST, version)


def test_initialize_refresh_metrics_seeds_only_refresh_operations() -> None:
    """The refresh process must not claim a sync timestamp it can never advance."""
    version = str(_REFRESH_SEED_VERSION)
    initialize_refresh_metrics(_REFRESH_SEED_VERSION)

    for operation in (SyncOperation.CONFIG_GENERATION, SyncOperation.CONFIG_TEST):
        assert _has_child(DHCP_SYNC_FAILURES, operation, version)
    assert not _has_child(DHCP_SYNC_FAILURES, SyncOperation.REDIS_READ, version)
    # It generates and validates config but never applies it to KEA.
    assert not _has_child(DHCP_LAST_SUCCESSFUL_SYNC_TIMESTAMP, version)


def _log_blob(caplog: pytest.LogCaptureFixture) -> str:
    """Flatten every captured record (message + structured fields) to one string."""
    parts: list[str] = []
    for record in caplog.records:
        parts.append(record.getMessage())
        for key, value in record.__dict__.items():
            parts.append(f"{key}={value!r}")
    return "\n".join(parts)


async def test_redis_failure_still_recovers_kea_drift(mocker: Any) -> None:
    """An unreachable Redis must not disable drift recovery.

    The drift check needs only the last applied config and its hash, both held in
    memory, so a Kea restart to bootstrap config during a Redis outage is still
    repaired. Skipping it would leave the pod on bootstrap config -- unready, and
    therefore out of the external DHCP Service -- until Redis came back.
    """
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, ConnectionError("redis down")])
    set_config = AsyncMock(return_value="DESIRED_HASH")
    # startup verify -> bootstrap hash after Kea restart -> reapply verify
    get_config_hash = AsyncMock(side_effect=["DESIRED_HASH", "BOOTSTRAP_HASH", "DESIRED_HASH"])
    _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    metric = mocker.patch.object(cli, "DHCP_CACHE_REFRESH_ERRORS", MagicMock())
    reconciled = mocker.patch.object(cli, "record_successful_reconciliation")

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    assert set_config.await_args_list == [
        call(DESIRED_CONFIG, version=4),
        call(DESIRED_CONFIG, version=4),
    ]
    metric.labels.return_value.inc.assert_called_once()
    # Repairing from the cached config cannot confirm agreement with published
    # desired state, so only the startup apply marks a successful reconciliation
    # and the staleness gauge keeps ageing for the duration of the outage.
    reconciled.assert_called_once()


async def test_redis_failure_without_drift_does_not_reapply(mocker: Any) -> None:
    """With Redis unreachable and KEA still in sync, nothing is reapplied."""
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, ConnectionError("redis down")])
    set_config = AsyncMock(return_value="DESIRED_HASH")
    get_config_hash = AsyncMock(side_effect=["DESIRED_HASH", "DESIRED_HASH"])
    _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    metric = mocker.patch.object(cli, "DHCP_CACHE_REFRESH_ERRORS", MagicMock())
    reconciled = mocker.patch.object(cli, "record_successful_reconciliation")

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    set_config.assert_awaited_once_with(DESIRED_CONFIG, version=4)
    metric.labels.return_value.inc.assert_called_once()
    reconciled.assert_called_once()


async def test_empty_redis_still_recovers_kea_drift(mocker: Any) -> None:
    """A missing Redis key is desired-state-unknown, not a reason to skip drift.

    An empty read is not an error, so nothing is counted, but the cached config
    is still reconciled against KEA's effective hash.
    """
    load_kea_config = AsyncMock(side_effect=[DESIRED_CONFIG, None])
    set_config = AsyncMock(return_value="DESIRED_HASH")
    get_config_hash = AsyncMock(side_effect=["DESIRED_HASH", "BOOTSTRAP_HASH", "DESIRED_HASH"])
    _patch_hash_clients(
        mocker,
        load_kea_config=load_kea_config,
        set_config=set_config,
        get_config_hash=get_config_hash,
    )
    _patch_sleep_to_break(mocker)
    metric = mocker.patch.object(cli, "DHCP_CACHE_REFRESH_ERRORS", MagicMock())
    reconciled = mocker.patch.object(cli, "record_successful_reconciliation")

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(ip_version=4, refresh_interval=5, debug=False)

    assert set_config.await_args_list == [
        call(DESIRED_CONFIG, version=4),
        call(DESIRED_CONFIG, version=4),
    ]
    metric.labels.return_value.inc.assert_not_called()
    reconciled.assert_called_once()


@pytest.mark.parametrize("sync,interval", [(False, 41), (True, 7)])
def test_watch_uses_ini_interval_and_family_specific_heartbeat(sync, interval):
    ini = ConfigParser()
    ini.read_dict({"dhcp.sync": {"refresh_interval": "41", "sync_interval": "7"}})
    loop_name = "_sync_kea_configuration_async" if sync else "_refresh_loop_async"
    with (
        patch.object(cli, "load_config", return_value=ini),
        patch.object(cli, "_set_config_path"),
        patch.object(cli, "_start_metrics_server"),
        patch.object(cli, "restart_on_config_change"),
        patch.object(cli, loop_name) as loop,
        patch.object(cli, "_run_until_sigterm", side_effect=lambda coro, **kwargs: coro.close()),
    ):
        if sync:
            cli.sync_kea_configuration.callback(
                ini_file="/tmp/config.ini",
                ip_version=6,
                refresh_interval=0,
                heartbeat_file=None,
                debug=True,
                watch=True,
            )
            loop.assert_called_once_with(6, interval, True, "/tmp/config-sync-v6.heartbeat")
        else:
            cli.refresh_kea_configuration.callback(
                ini_file="/tmp/config.ini",
                ip_version=6,
                refresh_interval=0,
                check=False,
                debug=True,
                watch=True,
            )
            loop.assert_called_once_with(6, False, interval)
