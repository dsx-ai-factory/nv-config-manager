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
"""Tests for the config-sync liveness heartbeat.

Covers:
- The ``check-sync-heartbeat`` CLI subcommand exit codes (fresh / stale / missing).
- The reconcile loop advancing the heartbeat after a completed attempt,
  including when a recoverable error occurred.
- Bounded timeouts around Redis/Kea calls so a hung dependency cannot block
  heartbeat advancement.
- "Last successful reconciliation" being tracked separately from loop progress.
"""

import asyncio
import os
import stat
import time
from collections.abc import Callable
from configparser import ConfigParser
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from click import ClickException
from click.testing import CliRunner

from nv_config_manager.dhcp import cli, heartbeat
from nv_config_manager.dhcp.cli import cli as cli_group
from nv_config_manager.dhcp.kea import KeaException
from nv_config_manager.dhcp.metrics import DHCP_CACHE_REFRESH_ERRORS

CONFIG = {"Dhcp4": {}}


class _StopLoop(BaseException):
    """Break out of the otherwise-infinite sync loop from a patched sleep."""


def _error_count() -> float:
    return DHCP_CACHE_REFRESH_ERRORS.labels(ip_version="4")._value.get()


# --------------------------------------------------------------------------- #
# heartbeat module primitives
# --------------------------------------------------------------------------- #


def test_touch_heartbeat_creates_and_refreshes(tmp_path) -> None:
    """Heartbeat updates create an owner-only file and refresh its timestamp."""
    hb = str(tmp_path / "hb")
    assert heartbeat.heartbeat_age_seconds(hb) is None

    heartbeat.touch_heartbeat(hb)
    assert os.path.exists(hb)
    assert stat.S_IMODE(os.stat(hb).st_mode) == 0o600

    old = time.time() - 1000
    os.utime(hb, (old, old))
    heartbeat.touch_heartbeat(hb)
    # mtime moved back to ~now, so age is small again.
    assert heartbeat.heartbeat_age_seconds(hb) < 5


def test_touch_heartbeat_rejects_symlink(tmp_path) -> None:
    """Heartbeat updates do not follow a link to an attacker-selected file."""
    target = tmp_path / "target"
    target.write_text("")
    old = time.time() - 1000
    os.utime(target, (old, old))
    hb = tmp_path / "hb"
    hb.symlink_to(target)

    with pytest.raises(OSError):
        heartbeat.touch_heartbeat(str(hb))

    assert os.stat(target).st_mtime == pytest.approx(old)
    assert heartbeat.heartbeat_age_seconds(str(hb)) is None


def test_heartbeat_rejects_publicly_writable_file(tmp_path) -> None:
    """Heartbeat updates and reads reject files writable by other users."""
    hb = tmp_path / "hb"
    hb.write_text("")
    hb.chmod(0o666)

    with pytest.raises(PermissionError):
        heartbeat.touch_heartbeat(str(hb))

    assert heartbeat.heartbeat_age_seconds(str(hb)) is None


@pytest.mark.timeout(1)
def test_touch_heartbeat_rejects_fifo_without_blocking(tmp_path) -> None:
    """Heartbeat updates fail promptly when the configured path is a FIFO."""
    hb = tmp_path / "hb"
    os.mkfifo(hb)

    with pytest.raises(OSError):
        heartbeat.touch_heartbeat(str(hb))


def test_touch_heartbeat_repairs_owner_read_only_file(tmp_path) -> None:
    """An owner-read-only heartbeat is safely restored to writable mode."""
    hb = tmp_path / "hb"
    hb.write_text("")
    hb.chmod(0o400)

    heartbeat.touch_heartbeat(str(hb))

    assert stat.S_IMODE(os.stat(hb).st_mode) == 0o600
    assert heartbeat.heartbeat_age_seconds(str(hb)) < 5


def test_heartbeat_is_fresh_vs_stale(tmp_path) -> None:
    hb = str(tmp_path / "hb")
    heartbeat.touch_heartbeat(hb)
    assert heartbeat.heartbeat_is_fresh(hb, max_age=60) is True

    old = time.time() - 3600
    os.utime(hb, (old, old))
    assert heartbeat.heartbeat_is_fresh(hb, max_age=60) is False


def test_future_dated_heartbeat_is_stale(tmp_path) -> None:
    """A clock step backwards must not make a wedged loop look healthy forever."""
    hb = str(tmp_path / "hb")
    heartbeat.touch_heartbeat(hb)
    ahead = time.time() + 3600
    os.utime(hb, (ahead, ahead))

    assert heartbeat.heartbeat_age_seconds(hb) < 0
    assert heartbeat.heartbeat_is_fresh(hb, max_age=60) is False

    result = CliRunner().invoke(
        cli_group,
        ["check-sync-heartbeat", "--heartbeat-file", hb, "--max-age", "60"],
    )
    assert result.exit_code == 1
    assert "stale" in result.output


def test_unreadable_heartbeat_path_is_not_fresh(tmp_path) -> None:
    """A stat failure other than "missing" must not escape the liveness check."""
    not_a_directory = tmp_path / "hb"
    not_a_directory.write_text("")
    hb = str(not_a_directory / "hb")  # ENOTDIR, not FileNotFoundError

    assert heartbeat.heartbeat_age_seconds(hb) is None
    assert heartbeat.heartbeat_is_fresh(hb, max_age=60) is False

    result = CliRunner().invoke(
        cli_group,
        ["check-sync-heartbeat", "--heartbeat-file", hb, "--max-age", "60"],
    )
    assert result.exit_code == 1


def test_record_successful_reconciliation_tracks_timestamp() -> None:
    heartbeat._last_successful_reconciliation = None
    assert heartbeat.last_successful_reconciliation() is None
    heartbeat.record_successful_reconciliation(now=123.0)
    assert heartbeat.last_successful_reconciliation() == 123.0


# --------------------------------------------------------------------------- #
# check-sync-heartbeat CLI subcommand exit codes
# --------------------------------------------------------------------------- #


def test_check_sync_heartbeat_fresh_exits_zero(tmp_path) -> None:
    hb = tmp_path / "hb"
    hb.write_text("")  # mtime == now
    result = CliRunner().invoke(
        cli_group,
        ["check-sync-heartbeat", "--heartbeat-file", str(hb), "--max-age", "60"],
    )
    assert result.exit_code == 0, result.output


def test_check_sync_heartbeat_stale_exits_nonzero(tmp_path) -> None:
    hb = tmp_path / "hb"
    hb.write_text("")
    old = time.time() - 3600
    os.utime(hb, (old, old))
    result = CliRunner().invoke(
        cli_group,
        ["check-sync-heartbeat", "--heartbeat-file", str(hb), "--max-age", "60"],
    )
    assert result.exit_code == 1
    assert "stale" in result.output


def test_check_sync_heartbeat_missing_exits_nonzero(tmp_path) -> None:
    result = CliRunner().invoke(
        cli_group,
        [
            "check-sync-heartbeat",
            "--heartbeat-file",
            str(tmp_path / "does-not-exist"),
            "--max-age",
            "60",
        ],
    )
    assert result.exit_code == 1
    assert "missing" in result.output


def _age_heartbeat(hb: str | Path, seconds: float) -> None:
    """Backdate the heartbeat file's mtime by ``seconds``."""
    old = time.time() - seconds
    os.utime(hb, (old, old))


def test_record_heartbeat_max_age_survives_touches(tmp_path: Path) -> None:
    """The recorded threshold is owner-only and kept by later mtime-only touches."""
    hb = str(tmp_path / "hb")
    heartbeat.record_heartbeat_max_age(220.0, hb)
    heartbeat.touch_heartbeat(hb)

    assert heartbeat.recorded_heartbeat_max_age(hb) == 220.0
    assert stat.S_IMODE(os.stat(hb).st_mode) == 0o600

    heartbeat.record_heartbeat_max_age(90.0, hb)
    assert heartbeat.recorded_heartbeat_max_age(hb) == 90.0


@pytest.mark.parametrize("contents", ["", "abc", "0", "-5", "inf", "nan"])
def test_recorded_heartbeat_max_age_ignores_invalid_contents(tmp_path: Path, contents: str) -> None:
    """Empty, non-numeric, non-positive, and non-finite contents are not used as a threshold."""
    hb = tmp_path / "hb"
    hb.write_text(contents)

    assert heartbeat.recorded_heartbeat_max_age(str(hb)) is None


def test_recorded_heartbeat_max_age_ignores_unsafe_files(tmp_path: Path) -> None:
    """Missing, symlinked, and publicly writable files are not trusted."""
    assert heartbeat.recorded_heartbeat_max_age(str(tmp_path / "missing")) is None

    target = tmp_path / "target"
    target.write_text("1000")
    link = tmp_path / "link"
    link.symlink_to(target)
    assert heartbeat.recorded_heartbeat_max_age(str(link)) is None

    target.chmod(0o666)
    assert heartbeat.recorded_heartbeat_max_age(str(target)) is None


@pytest.mark.parametrize(("recorded", "exit_code"), [(None, 1), (220.0, 0)])
def test_check_sync_heartbeat_default_max_age_uses_recorded_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorded: float | None, exit_code: int
) -> None:
    """Without --max-age, a 150s-old heartbeat is stale only at the 90s fallback."""
    monkeypatch.delenv("CONFIG_SYNC_HEARTBEAT_MAX_AGE", raising=False)
    hb = tmp_path / "hb"
    hb.write_text("")
    if recorded is not None:
        heartbeat.record_heartbeat_max_age(recorded, str(hb))
    _age_heartbeat(hb, 150)

    result = CliRunner().invoke(cli_group, ["check-sync-heartbeat", "--heartbeat-file", str(hb)])

    assert result.exit_code == exit_code, result.output


def test_check_sync_heartbeat_explicit_max_age_beats_recorded_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit --max-age is not raised by the recorded threshold."""
    monkeypatch.delenv("CONFIG_SYNC_HEARTBEAT_MAX_AGE", raising=False)
    hb = tmp_path / "hb"
    heartbeat.record_heartbeat_max_age(220.0, str(hb))
    _age_heartbeat(hb, 150)

    result = CliRunner().invoke(
        cli_group, ["check-sync-heartbeat", "--heartbeat-file", str(hb), "--max-age", "60"]
    )

    assert result.exit_code == 1
    assert "stale" in result.output


# --------------------------------------------------------------------------- #
# reconcile loop: heartbeat advancement, error handling, timeouts
# --------------------------------------------------------------------------- #


@pytest.fixture()
def sync_env(mocker, tmp_path):
    """Patch clients/helpers so the sync loop runs one bounded iteration."""
    heartbeat._last_successful_reconciliation = None

    kea = MagicMock()
    kea.set_config = AsyncMock(return_value="HASH")
    kea.get_config_hash = AsyncMock(return_value="HASH")
    kea.close = AsyncMock()

    redis = MagicMock()
    redis.close = AsyncMock()

    mocker.patch.object(cli.KeaClient, "from_config", return_value=kea)
    mocker.patch.object(cli.RedisClient, "from_config", return_value=redis)
    mocker.patch.object(cli, "inject_lease_db_config", side_effect=lambda config, version: config)

    touch = mocker.patch.object(cli, "touch_heartbeat")
    record = mocker.patch.object(cli, "record_successful_reconciliation")

    # Break the infinite loop deterministically at the end-of-iteration sleep.
    mocker.patch.object(cli.asyncio, "sleep", new=AsyncMock(side_effect=_StopLoop()))

    return MagicMock(kea=kea, redis=redis, touch=touch, record=record, hb=str(tmp_path / "hb"))


async def test_loop_advances_heartbeat_on_success(sync_env) -> None:
    # Initial load + one loop load, both returning config unchanged.
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, CONFIG])

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # Pre-read seed + post-apply seed + one loop-iteration touch.
    assert sync_env.touch.call_count == 3
    # Successful reconciliation recorded for both the initial set and the iteration.
    assert sync_env.record.call_count == 2


async def test_check_keeps_the_running_loops_threshold_after_an_ini_change(
    sync_env: MagicMock, monkeypatch: pytest.MonkeyPatch, sync_ini: Callable[..., None]
) -> None:
    """Lowering kea_timeout in the live INI does not shrink a running loop's threshold."""
    monkeypatch.delenv("CONFIG_SYNC_HEARTBEAT_MAX_AGE", raising=False)
    sync_ini(kea_timeout="60")
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, CONFIG])

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    assert heartbeat.recorded_heartbeat_max_age(sync_env.hb) == 220.0
    sync_ini(kea_timeout="15")
    _age_heartbeat(sync_env.hb, 150)

    result = CliRunner().invoke(
        cli_group, ["check-sync-heartbeat", "--heartbeat-file", sync_env.hb]
    )

    assert result.exit_code == 0, result.output


async def test_loop_threshold_covers_a_long_refresh_interval(
    sync_env: MagicMock, monkeypatch: pytest.MonkeyPatch, sync_ini: Callable[..., None]
) -> None:
    """A heartbeat older than the default but within one sleep plus iteration is fresh."""
    monkeypatch.delenv("CONFIG_SYNC_HEARTBEAT_MAX_AGE", raising=False)
    sync_ini(kea_timeout="15")
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, CONFIG])

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 300, False, sync_env.hb)

    assert heartbeat.recorded_heartbeat_max_age(sync_env.hb) == 375.0
    _age_heartbeat(sync_env.hb, 350)

    result = CliRunner().invoke(
        cli_group, ["check-sync-heartbeat", "--heartbeat-file", sync_env.hb]
    )

    assert result.exit_code == 0, result.output


async def test_loop_advances_heartbeat_after_recoverable_error(sync_env) -> None:
    before = _error_count()
    # Initial load OK; the loop's load raises a recoverable error.
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, RuntimeError("redis blip")])

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # Heartbeat still advanced after the failed attempt (seeds + loop finally).
    assert sync_env.touch.call_count == 3
    # But the failed iteration did NOT count as a successful reconciliation
    # (only the initial set did) -- the two are tracked separately.
    assert sync_env.record.call_count == 1
    # The recoverable error was counted.
    assert _error_count() == before + 1


async def test_hung_dependency_is_bounded_and_heartbeat_advances(sync_env, mocker) -> None:
    before = _error_count()
    mocker.patch.object(cli, "REDIS_OP_TIMEOUT_SECONDS", 0.05)

    calls = {"n": 0}

    async def load(ip_version):
        calls["n"] += 1
        if calls["n"] == 1:
            return CONFIG
        # Simulate a Redis call that hangs forever; wait_for must bound it.
        await asyncio.Event().wait()

    sync_env.redis.load_kea_config = load

    start = time.monotonic()
    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)
    elapsed = time.monotonic() - start

    # The hung call was cancelled well within a second, not left to block.
    assert elapsed < 2.0
    # Heartbeat advanced despite the hang (seeds + loop finally).
    assert sync_env.touch.call_count == 3
    # The timeout was surfaced as a recoverable error.
    assert _error_count() == before + 1
    # A hung reconcile is not a success.
    assert sync_env.record.call_count == 1


async def test_heartbeat_advances_while_waiting_for_initial_config(sync_env, mocker) -> None:
    """A cold start with no config published yet must keep the heartbeat fresh.

    Polling Redis for a config that has not been published is legitimate
    progress, not a wedged loop. If the heartbeat stalled here, the exec
    livenessProbe would restart-loop the sidecar once its grace period expired.
    """
    # No config for the first two reads, then it appears.
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[None, None, CONFIG, CONFIG])

    sleeps = {"n": 0}

    async def sleep(_seconds):
        sleeps["n"] += 1
        # Let both wait-loop polls run, then break out at the refresh sleep.
        if sleeps["n"] > 2:
            raise _StopLoop()

    mocker.patch.object(cli.asyncio, "sleep", new=sleep)

    at_first_apply = {}

    async def set_config(*_args, **_kwargs):
        at_first_apply["touches"] = sync_env.touch.call_count
        at_first_apply["records"] = sync_env.record.call_count

    sync_env.kea.set_config = AsyncMock(side_effect=set_config)

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # Pre-read seed plus one touch per poll, all before any config was applied.
    assert at_first_apply["touches"] == 3
    # Waiting is loop progress, never a successful reconciliation.
    assert at_first_apply["records"] == 0
    # Both reconciliations happen only once the config appears.
    assert sync_env.record.call_count == 2


@pytest.fixture()
def _startup_failure(mocker):
    """Stop the sync loop at its second sleep: one startup retry, then the refresh sleep."""
    sleeps = {"n": 0}

    async def sleep(_seconds):
        sleeps["n"] += 1
        if sleeps["n"] > 1:
            raise _StopLoop()

    mocker.patch.object(cli.asyncio, "sleep", new=sleep)


async def test_startup_survives_a_redis_outage(sync_env, _startup_failure) -> None:
    """Redis being down before the first apply must not exit into CrashLoopBackOff."""
    before = _error_count()
    sync_env.redis.load_kea_config = AsyncMock(
        side_effect=[ConnectionError("redis down"), CONFIG, CONFIG]
    )

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # The outage was counted as recoverable, and the loop went on to reconcile
    # twice (initial apply plus one monitoring iteration) once Redis came back.
    assert _error_count() == before + 1
    assert sync_env.record.call_count == 2
    # Seed + retry touch + post-apply + monitoring iteration.
    assert sync_env.touch.call_count == 4


async def test_startup_survives_a_hung_redis_call(sync_env, _startup_failure, mocker) -> None:
    """The bounded loader's TimeoutError is recoverable on the startup path too."""
    before = _error_count()
    mocker.patch.object(cli, "REDIS_OP_TIMEOUT_SECONDS", 0.05)

    calls = {"n": 0}

    async def load(ip_version):
        calls["n"] += 1
        if calls["n"] == 1:
            await asyncio.Event().wait()
        return CONFIG

    sync_env.redis.load_kea_config = load

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    assert _error_count() == before + 1
    assert sync_env.record.call_count == 2


async def test_startup_survives_a_kea_outage(sync_env, _startup_failure) -> None:
    """Kea being down before the first apply must not exit into CrashLoopBackOff."""
    before = _error_count()
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, CONFIG])
    sync_env.kea.set_config = AsyncMock(side_effect=[ConnectionError("kea down"), "HASH"])

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # The outage was counted as recoverable, and the loop went on to reconcile
    # twice (initial apply plus one monitoring iteration) once Kea came up.
    assert _error_count() == before + 1
    assert sync_env.record.call_count == 2
    # Seed + retry touch + post-apply + monitoring iteration.
    assert sync_env.touch.call_count == 4


@pytest.mark.parametrize(
    "verification_error",
    [
        KeaException("Failed to get configuration hash: down"),
        TimeoutError("KEA Request timed out"),
    ],
    ids=["kea_exception", "timeout"],
)
async def test_unverified_startup_apply_is_not_a_successful_reconciliation(
    sync_env, verification_error
) -> None:
    """An apply whose verification read failed must not record success.

    config-set succeeded, so the config is applied and the sidecar keeps going,
    but nothing has confirmed KEA is running it. Recording success here would
    freshen the staleness gauge on an unverified apply. The monitoring loop's
    drift check reapplies and re-verifies, and only that counts.
    """
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, CONFIG])
    # Startup verification fails; the reapply and its verification then succeed.
    sync_env.kea.get_config_hash = AsyncMock(side_effect=[verification_error, "HASH", "HASH"])

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # Startup apply plus the reapply triggered by the unverified hash.
    assert sync_env.kea.set_config.await_count == 2
    # Only the verified reconcile in the monitoring loop counted.
    assert sync_env.record.call_count == 1


async def test_startup_survives_a_hung_kea_call(sync_env, _startup_failure, mocker) -> None:
    """The bounded apply's TimeoutError is recoverable on the startup path too."""
    before = _error_count()
    mocker.patch.object(cli, "KEA_OP_TIMEOUT_SECONDS", 0.05)
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[CONFIG, CONFIG])

    calls = {"n": 0}

    async def set_config(*_args, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            await asyncio.Event().wait()
        return "HASH"

    sync_env.kea.set_config = set_config

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    assert _error_count() == before + 1
    assert sync_env.record.call_count == 2


# --------------------------------------------------------------------------- #
# startup apply: deterministic rejections must not retry a fixed payload forever
# --------------------------------------------------------------------------- #

_BAD_CONFIG = {"Dhcp4": {"subnet4": "not-a-list"}}
_REJECTED = KeaException("Failed to set configuration: not a valid subnet4 list")


def _reject_only(bad_config):
    """Fail set_config for ``bad_config``, succeed for anything else."""

    async def set_config(configuration, *_args, **_kwargs):
        if configuration == bad_config:
            raise _REJECTED
        return "HASH"

    return set_config


async def test_startup_apply_is_bounded_and_self_heals_on_a_corrected_config(
    sync_env, mocker
) -> None:
    """A config KEA deterministically rejects must not spin at 1Hz forever.

    The startup apply retries a payload held in memory, so a rejection that is
    not going to start working (config-set returning non-zero) would otherwise
    be retried indefinitely while the heartbeat stayed fresh -- a silent hang
    that no restart and no corrected config could clear. Attempts are bounded
    and the loop hands off to the monitoring loop, which re-reads Redis and so
    picks up a correction.
    """
    mocker.patch.object(cli, "STARTUP_APPLY_ATTEMPTS", 3)
    # The rejected config is published first, then corrected.
    sync_env.redis.load_kea_config = AsyncMock(side_effect=[_BAD_CONFIG, CONFIG, CONFIG])
    sync_env.kea.set_config = AsyncMock(side_effect=_reject_only(_BAD_CONFIG))

    sleeps = {"n": 0}

    async def sleep(_seconds):
        sleeps["n"] += 1
        # Let all three bounded startup retries run, then break at the
        # monitoring loop's end-of-iteration sleep.
        if sleeps["n"] > 3:
            raise _StopLoop()

    mocker.patch.object(cli.asyncio, "sleep", new=sleep)

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # Exactly the bounded number of startup attempts, then the corrected config.
    applied = [call.args[0] for call in sync_env.kea.set_config.await_args_list]
    assert applied == [_BAD_CONFIG, _BAD_CONFIG, _BAD_CONFIG, CONFIG]
    # Only the corrected apply counted; the rejected startup never did.
    assert sync_env.record.call_count == 1


async def test_rejected_startup_config_does_not_block_the_drift_check(sync_env, mocker) -> None:
    """With nothing applied and Redis unavailable there is no baseline to drift from.

    Handing off with no applied config means the monitoring loop must not treat
    the exhausted payload as a drift baseline: reapplying it would resume the
    same rejected apply, and there is no published desired state to reconcile.
    """
    mocker.patch.object(cli, "STARTUP_APPLY_ATTEMPTS", 1)
    # Rejected config at startup, then Redis goes away.
    sync_env.redis.load_kea_config = AsyncMock(
        side_effect=[_BAD_CONFIG, ConnectionError("redis down")]
    )
    sync_env.kea.set_config = AsyncMock(side_effect=_reject_only(_BAD_CONFIG))

    sleeps = {"n": 0}

    async def sleep(_seconds):
        sleeps["n"] += 1
        if sleeps["n"] > 1:
            raise _StopLoop()

    mocker.patch.object(cli.asyncio, "sleep", new=sleep)

    with pytest.raises(_StopLoop):
        await cli._sync_kea_configuration_async(4, 10, False, sync_env.hb)

    # Only the single bounded startup attempt -- the payload is not reapplied.
    assert sync_env.kea.set_config.await_count == 1
    # No baseline exists, so the drift check is skipped rather than comparing
    # against a hash for a config that was never applied.
    assert sync_env.kea.get_config_hash.await_count == 0
    assert sync_env.record.call_count == 0
    # The iteration still completed, so the heartbeat advanced.
    assert sync_env.touch.called


async def test_run_once_startup_apply_failure_is_fatal(sync_env, mocker) -> None:
    """Run-once mode has no monitoring loop, so it must not exit 0 on a failed apply."""
    mocker.patch.object(cli, "STARTUP_APPLY_ATTEMPTS", 2)
    sync_env.redis.load_kea_config = AsyncMock(return_value=_BAD_CONFIG)
    sync_env.kea.set_config = AsyncMock(side_effect=_reject_only(_BAD_CONFIG))
    mocker.patch.object(cli.asyncio, "sleep", new=AsyncMock())

    with pytest.raises(KeaException, match="after 2 attempts"):
        await cli._sync_kea_configuration_async(4, 0, False, sync_env.hb)

    assert sync_env.kea.set_config.await_count == 2
    assert sync_env.record.call_count == 0


def test_ipv6_probe_uses_its_own_derived_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(heartbeat, "DEFAULT_HEARTBEAT_FILE", str(tmp_path / "sync-v4.heartbeat"))
    heartbeat.touch_heartbeat(heartbeat.heartbeat_path(6))
    result = CliRunner().invoke(cli_group, ["check-sync-heartbeat", "--ip-version", "6"])
    assert result.exit_code == 0, result.output
    assert not (tmp_path / "sync-v4.heartbeat").exists()


@pytest.mark.parametrize("ini_override", [False, True])
def test_heartbeat_legacy_path_and_age_with_ini_precedence(monkeypatch, tmp_path, ini_override):
    legacy = tmp_path / "legacy"
    selected = tmp_path / "selected" if ini_override else legacy
    heartbeat.touch_heartbeat(str(selected))
    old = time.time() - 30
    os.utime(selected, (old, old))
    monkeypatch.setenv("CONFIG_SYNC_HEARTBEAT_FILE", str(legacy))
    monkeypatch.setenv("CONFIG_SYNC_HEARTBEAT_MAX_AGE", "invalid" if ini_override else "60")
    config = ConfigParser()
    if ini_override:
        config.read_dict(
            {"dhcp.sync": {"heartbeat_file_v6": str(selected), "heartbeat_max_age": "60"}}
        )
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(heartbeat, "load_config", lambda: config)
    assert heartbeat.heartbeat_path(6) == str(selected)
    result = CliRunner().invoke(cli_group, ["check-sync-heartbeat", "--ip-version", "6"])
    assert result.exit_code == 0, result.output
    result = CliRunner().invoke(
        cli_group, ["check-sync-heartbeat", "--ip-version", "6", "--max-age", "1"]
    )
    assert result.exit_code == 1
    explicit = tmp_path / "explicit"
    heartbeat.touch_heartbeat(str(explicit))
    result = CliRunner().invoke(
        cli_group, ["check-sync-heartbeat", "--heartbeat-file", str(explicit), "--max-age", "1"]
    )
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("ini_override", [False, True])
async def test_redis_timeout_legacy_fallback_and_ini_precedence(monkeypatch, ini_override):
    config = ConfigParser()
    if ini_override:
        config.read_dict({"dhcp.sync": {"redis_timeout": "7"}})
    monkeypatch.setenv("CONFIG_SYNC_REDIS_TIMEOUT", "invalid" if ini_override else "11")
    monkeypatch.setattr(cli, "load_config", lambda: config)
    timeouts = []

    async def wait_for(awaitable, timeout):
        timeouts.append(timeout)
        return await awaitable

    monkeypatch.setattr(cli.asyncio, "wait_for", wait_for)
    redis = MagicMock(load_kea_config=AsyncMock(return_value=CONFIG))
    assert await cli._load_kea_config_with_timeout(redis, 4) == CONFIG
    assert timeouts == [7 if ini_override else 11]


@pytest.mark.parametrize("ini_override", [False, True])
async def test_kea_timeout_legacy_fallback_and_ini_precedence(monkeypatch, ini_override):
    config = ConfigParser()
    if ini_override:
        config.read_dict({"dhcp.sync": {"kea_timeout": "7"}})
    monkeypatch.setenv("CONFIG_SYNC_KEA_TIMEOUT", "invalid" if ini_override else "11")
    monkeypatch.setattr(cli, "load_config", lambda: config)
    timeouts = []

    async def wait_for(awaitable, timeout):
        timeouts.append(timeout)
        return await awaitable

    monkeypatch.setattr(cli.asyncio, "wait_for", wait_for)
    kea = MagicMock(
        set_config=AsyncMock(return_value="HASH"), get_config_hash=AsyncMock(return_value="HASH")
    )
    assert await cli._apply_and_verify_kea_config(kea, CONFIG, 4) == ("HASH", True)
    assert timeouts == [7 if ini_override else 11] * 2


@pytest.mark.parametrize("ini_override", [False, True])
async def test_startup_attempts_legacy_fallback_and_ini_precedence(
    sync_env, mocker, monkeypatch, ini_override
):
    config = ConfigParser()
    if ini_override:
        config.read_dict({"dhcp.sync": {"startup_apply_attempts": "2"}})
    monkeypatch.setenv("CONFIG_SYNC_STARTUP_APPLY_ATTEMPTS", "invalid" if ini_override else "2")
    mocker.patch.object(cli, "load_config", return_value=config)
    sync_env.redis.load_kea_config = AsyncMock(return_value=_BAD_CONFIG)
    sync_env.kea.set_config = AsyncMock(side_effect=_reject_only(_BAD_CONFIG))
    mocker.patch.object(cli.asyncio, "sleep", new=AsyncMock())
    with pytest.raises(KeaException, match="after 2 attempts"):
        await cli._sync_kea_configuration_async(4, 0, False, sync_env.hb)
    assert sync_env.kea.set_config.await_count == 2


@pytest.mark.parametrize(
    "variable",
    [
        "CONFIG_SYNC_REDIS_TIMEOUT",
        "CONFIG_SYNC_KEA_TIMEOUT",
        "CONFIG_SYNC_STARTUP_APPLY_ATTEMPTS",
        "CONFIG_SYNC_HEARTBEAT_MAX_AGE",
    ],
)
async def test_invalid_legacy_setting_exits_before_dependency_loop(monkeypatch, variable):
    monkeypatch.setenv(variable, "invalid")
    monkeypatch.setattr(cli, "load_config", ConfigParser)
    client = MagicMock()
    monkeypatch.setattr(cli.KeaClient, "from_config", client)
    with pytest.raises(ClickException, match="Invalid DHCP sync setting"):
        await cli._sync_kea_configuration_async(4, 10, False)
    client.assert_not_called()


def test_empty_legacy_max_age_uses_default(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_SYNC_HEARTBEAT_MAX_AGE", "")
    monkeypatch.setattr(cli, "load_config", ConfigParser)
    hb = tmp_path / "heartbeat"
    heartbeat.touch_heartbeat(str(hb))
    result = CliRunner().invoke(cli_group, ["check-sync-heartbeat", "--heartbeat-file", str(hb)])
    assert result.exit_code == 0, result.output
    assert "90.0s" in result.output


@pytest.mark.parametrize("value", ["invalid", "0", "-1", "nan", "inf"])
def test_invalid_heartbeat_max_age_is_rejected_before_sync_and_by_probe(monkeypatch, value):
    config = ConfigParser()
    config.read_dict({"dhcp.sync": {"heartbeat_max_age": value}})
    monkeypatch.setattr(cli, "load_config", lambda: config)
    with pytest.raises(ClickException, match="Invalid DHCP sync setting heartbeat_max_age"):
        cli._validate_sync_settings()
    result = CliRunner().invoke(cli_group, ["check-sync-heartbeat"])
    assert result.exit_code != 0
    assert "positive finite number" in result.output


@pytest.mark.parametrize("command", ["sync-kea-configuration", "check-sync-heartbeat"])
def test_heartbeat_help_describes_ini_first_legacy_fallbacks(command):
    result = CliRunner().invoke(cli_group, [command, "--help"])
    assert result.exit_code == 0
    assert "CONFIG_SYNC_HEARTBEAT_FILE" in result.output
    assert "fallback only" in result.output
    assert "[env var: CONFIG_SYNC_HEARTBEAT" not in result.output


@pytest.mark.parametrize(
    "command,option",
    [
        ("sync-kea-configuration", "sync_interval"),
        ("refresh-kea-configuration", "refresh_interval"),
    ],
)
def test_watch_retains_explicit_cli_interval(monkeypatch, command, option):
    config = ConfigParser()
    config.read_dict({"dhcp.sync": {option: "41"}})
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(cli, "_set_config_path", lambda path: None)
    monkeypatch.setattr(cli, "_start_metrics_server", lambda *args: None)
    monkeypatch.setattr(cli, "restart_on_config_change", lambda: None)
    calls = []

    async def loop(*args):
        calls.append(args)

    def run(coro, **kwargs):
        asyncio.run(coro)

    monkeypatch.setattr(cli, "_run_until_sigterm", run)
    monkeypatch.setattr(
        cli,
        "_sync_kea_configuration_async" if command.startswith("sync") else "_refresh_loop_async",
        loop,
    )
    result = CliRunner().invoke(cli_group, [command, "--watch", "--refresh-interval", "23"])
    assert result.exit_code == 0, result.output
    assert calls[0][1 if command.startswith("sync") else 2] == 23
