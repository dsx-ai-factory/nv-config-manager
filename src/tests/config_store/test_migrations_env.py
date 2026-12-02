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
from pathlib import Path
from unittest.mock import ANY, MagicMock, call

import pytest
import sqlalchemy.ext.asyncio
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError, load_python_file

MIGRATIONS = Path(__file__).resolve().parents[3] / "db" / "migrations"
ALLOW_NEWER = ["allow_newer_schema=true"]


@pytest.fixture
def load_env(tmp_path, monkeypatch):
    """Run env.py against a SQLite file stamped at ``revision``.

    Returns whether env.py asked Alembic to migrate. The revisions themselves
    are PostgreSQL-specific, so the upgrade path is resolved but not applied.
    """
    database = tmp_path / "config_store.db"
    real_create_async_engine = sqlalchemy.ext.asyncio.create_async_engine
    monkeypatch.setattr(
        sqlalchemy.ext.asyncio,
        "create_async_engine",
        lambda _url, **kwargs: real_create_async_engine(
            f"sqlite+aiosqlite:///{database}", **kwargs
        ),
    )

    def run(revision: str | None, x_arguments: list[str]):
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
            if revision is not None:
                connection.execute("INSERT INTO alembic_version VALUES (?)", (revision,))

        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        config.cmd_opts = argparse.Namespace(x=x_arguments)
        script = ScriptDirectory.from_config(config)
        migrated = []

        def upgrade(current, _context):
            migrated.append(current)
            script._upgrade_revs("head", current)
            return []

        with EnvironmentContext(config, script, fn=upgrade, destination_rev="head"):
            module = load_python_file(str(MIGRATIONS), "env.py")
        return bool(migrated), module

    return run


@pytest.fixture
def run_env(load_env):
    """Return whether the real env.py requested migration."""
    return lambda revision, x_arguments: load_env(revision, x_arguments)[0]


@pytest.mark.parametrize("heads", [[], ["005"]])
def test_postgresql_lock_is_inside_transaction_before_revision_check(load_env, monkeypatch, heads):
    """Both upgrade and rollback-skip paths acquire the lock before reading heads."""
    _, module = load_env(None, [])
    calls = MagicMock()
    connection = calls.connection
    connection.dialect.name = "postgresql"
    calls.context.get_x_argument.return_value = {"allow_newer_schema": "true"}
    calls.schema_heads.return_value = heads
    monkeypatch.setattr(module, "context", calls.context)
    monkeypatch.setattr(module, "revisions_ahead_of_image", calls.schema_heads)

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
def test_known_schema_is_migrated(run_env, revision, x_arguments) -> None:
    """An empty database, an older revision, and head all go through Alembic."""
    assert run_env(revision, x_arguments)


def test_newer_schema_is_left_alone_when_allowed(run_env, caplog) -> None:
    """A rolled-back image exits cleanly instead of failing on an unknown revision."""
    with caplog.at_level(logging.WARNING, logger="alembic.env"):
        assert not run_env("005", ALLOW_NEWER)
    assert "Database is at revision 005" in caplog.text


@pytest.mark.parametrize("x_arguments", [[], ["allow_newer_schema=false"]])
def test_newer_schema_fails_unless_allowed(run_env, x_arguments) -> None:
    """Without the flag Alembic still rejects a revision it does not have."""
    with pytest.raises(CommandError, match="Can't locate revision identified by '005'"):
        run_env("005", x_arguments)
