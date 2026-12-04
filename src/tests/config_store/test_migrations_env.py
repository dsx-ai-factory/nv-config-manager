# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
"""When db/migrations/env.py migrates and when it leaves a newer schema alone."""

import argparse
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import ANY, MagicMock, call

import pytest
import sqlalchemy.ext.asyncio
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext, MigrationStep
from alembic.script import ScriptDirectory
from alembic.util import CommandError, load_python_file
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

MIGRATIONS = Path(__file__).resolve().parents[3] / "db" / "migrations"
ALLOW_NEWER = ["allow_newer_schema=true"]
LoadEnv = Callable[[str | None, list[str]], tuple[bool, ModuleType]]
RunEnv = Callable[[str | None, list[str]], bool]


@pytest.fixture
def load_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LoadEnv:
    """Run env.py against a SQLite file stamped at ``revision``.

    Returns the migration decision and the loaded module. Revisions are
    PostgreSQL-specific, so the upgrade path is resolved but not applied.
    """
    database = tmp_path / "config_store.db"
    real_create_async_engine = sqlalchemy.ext.asyncio.create_async_engine

    def create_test_engine(_url: str | URL, **kwargs: Any) -> AsyncEngine:
        return real_create_async_engine(f"sqlite+aiosqlite:///{database}", **kwargs)

    monkeypatch.setattr(sqlalchemy.ext.asyncio, "create_async_engine", create_test_engine)

    def run(revision: str | None, x_arguments: list[str]) -> tuple[bool, ModuleType]:
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
            if revision is not None:
                connection.execute("INSERT INTO alembic_version VALUES (?)", (revision,))

        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        config.cmd_opts = argparse.Namespace(x=x_arguments)
        script = ScriptDirectory.from_config(config)
        migrated: list[tuple[str, ...]] = []

        def upgrade(current: tuple[str, ...], _context: MigrationContext) -> list[MigrationStep]:
            migrated.append(current)
            script._upgrade_revs("head", current[0] if current else "base")
            return []

        with EnvironmentContext(config, script, fn=upgrade, destination_rev="head"):
            module = load_python_file(str(MIGRATIONS), "env.py")
        return bool(migrated), module

    return run


@pytest.fixture
def run_env(load_env: LoadEnv) -> RunEnv:
    """Return whether the real env.py requested migration."""

    def run(revision: str | None, x_arguments: list[str]) -> bool:
        return load_env(revision, x_arguments)[0]

    return run


@pytest.mark.parametrize("heads", [[], ["005"]])
def test_postgresql_lock_is_inside_transaction_before_revision_check(
    load_env: LoadEnv, monkeypatch: pytest.MonkeyPatch, heads: list[str]
) -> None:
    """Both upgrade and skip paths acquire the lock before reading heads."""
    _, module = load_env(None, [])
    calls = MagicMock()
    connection = calls.connection
    connection.dialect.name = "postgresql"
    calls.context.get_x_argument.return_value = {"allow_newer_schema": "true"}
    calls.schema_heads.return_value = heads
    monkeypatch.setattr(module, "context", calls.context)
    monkeypatch.setattr(module, "unknown_revisions", calls.schema_heads)

    module.do_run_migrations(connection)

    statement, parameters = connection.execute.call_args.args
    assert str(statement) == "SELECT pg_advisory_xact_lock(:lock_id)"
    assert parameters == {"lock_id": module.MIGRATION_LOCK_ID}
    assert (
        calls.mock_calls.index(call.context.begin_transaction().__enter__())
        < calls.mock_calls.index(call.connection.execute(ANY, parameters))
        < calls.mock_calls.index(call.schema_heads())
        < calls.mock_calls.index(call.context.begin_transaction().__exit__(None, None, None))
    )
    if heads:
        calls.context.run_migrations.assert_not_called()
    else:
        calls.context.run_migrations.assert_called_once_with()
        assert calls.mock_calls.index(call.schema_heads()) < calls.mock_calls.index(
            call.context.run_migrations()
        )


@pytest.mark.parametrize("revision", [None, "003", "004"])
@pytest.mark.parametrize("x_arguments", [[], ALLOW_NEWER])
def test_known_schema_is_migrated(
    run_env: RunEnv, revision: str | None, x_arguments: list[str]
) -> None:
    """An empty database, an older revision, and head all go through Alembic."""
    assert run_env(revision, x_arguments)


def test_newer_schema_is_left_alone_when_allowed(
    run_env: RunEnv, caplog: pytest.LogCaptureFixture
) -> None:
    """With the operator's flag, an unknown revision is left alone and the pod starts."""
    with caplog.at_level(logging.WARNING, logger="alembic.env"):
        assert not run_env("005", ALLOW_NEWER)
    assert "Database is at revision 005" in caplog.text


@pytest.mark.parametrize("x_arguments", [[], ["allow_newer_schema=false"]])
def test_newer_schema_fails_unless_allowed(run_env: RunEnv, x_arguments: list[str]) -> None:
    """Without the flag an unknown revision stops the pod with an actionable message."""
    with pytest.raises(
        CommandError, match="Database is at revision 005, which this image does not have"
    ):
        run_env("005", x_arguments)
