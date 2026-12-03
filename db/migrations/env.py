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
"""Alembic environment configuration."""

import asyncio
import logging
from logging.config import fileConfig

from alembic import context
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

# Import your models here
from nv_config_manager.config_store.config import settings
from nv_config_manager.config_store.db.models import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.

# Every config-store API replica runs `alembic upgrade head` before it starts.
# The lock makes concurrent runners wait, so only the first applies revisions
# and the rest see the schema already at head.
MIGRATION_LOCK_ID = 0x6E76636D  # "nvcm"

logger = logging.getLogger("alembic.env")


def unknown_revisions() -> list[str]:
    """Return the database revisions that this image's migration files do not have."""
    known = {revision.revision for revision in ScriptDirectory.from_config(config).walk_revisions()}
    return [head for head in context.get_context().get_current_heads() if head not in known]


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    context.configure(
        url=settings.database_url_obj,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        if connection.dialect.name == "postgresql":
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": MIGRATION_LOCK_ID}
            )
        # A revision this image does not have may be newer (a rollback) or from
        # another release line; the image cannot tell which, so it refuses to
        # start. `-x allow_newer_schema=true` is the operator saying this release
        # can read that schema: the schema is then left unchanged.
        unknown = ", ".join(unknown_revisions())
        if unknown:
            if context.get_x_argument(as_dictionary=True).get("allow_newer_schema") != "true":
                raise CommandError(
                    f"Database is at revision {unknown}, which this image does not have. "
                    "If this is a rollback, downgrade the schema with the release that "
                    "applied it. To start against a schema this release is known to read, "
                    "pass -x allow_newer_schema=true (chart: configStore.api.allowNewerSchema)."
                )
            logger.warning(
                "Database is at revision %s, which this image does not have; "
                "leaving the schema unchanged",
                unknown,
            )
            return
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """

    connectable = create_async_engine(
        settings.database_url_obj,
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
