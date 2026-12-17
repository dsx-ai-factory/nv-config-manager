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
"""Tests for config store configuration."""

from configparser import ConfigParser
from pathlib import Path

import pytest

from nv_config_manager.common.config.loader import clear_config_cache
from nv_config_manager.config_store import config as config_module
from nv_config_manager.config_store.config import Settings


def test_cors_origins_loaded_from_default():
    """Test that CORS origins are loaded from default config."""
    # Default conftest INI has config_store.api.cors_origins set
    settings = Settings()
    assert settings.cors_origins == ["https://config-manager.example.com"]


def test_cors_origins_strips_whitespace_and_filters_empty(custom_ini):
    """Test that CORS origins are stripped and empty strings filtered."""
    custom_ini(
        """
        [config_store.api]
        cors_origins =  https://example.com  ,,  https://test.com  ,
        """
    )

    settings = Settings()
    assert settings.cors_origins == ["https://example.com", "https://test.com"]


def test_dcim_settings_override_legacy_nautobot_settings(custom_ini):
    """Config Store follows canonical generic DCIM connection settings."""
    custom_ini(
        """
        [dcim]
        provider = nautobot-2x
        server = https://dcim.example.com
        token = dcim-token
        cache_refresh_interval = 120
        cache_ttl = 240
        """
    )

    settings = Settings()

    assert settings.nautobot_url == "https://dcim.example.com"
    assert settings.nautobot_token == "dcim-token"
    assert settings.nautobot_cache_refresh_interval == 120
    assert settings.nautobot_cache_ttl == 240


@pytest.mark.parametrize("pinned", [False, True])
def test_database_target_and_rotated_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pinned: bool
) -> None:
    """Pinned chart targets survive stale INIs; credentials still follow the INI."""
    overrides = {"HOST": "db.example.com", "PORT": "5433", "NAME": "config_store_v2"}
    for key, value in overrides.items():
        env = f"NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_{key}"
        if pinned:
            monkeypatch.setenv(env, value)
        else:
            monkeypatch.delenv(env, raising=False)
    for generation in ("old", "new"):
        path = tmp_path / "config.ini"
        path.write_text(
            f"""
            [config_store]
            database_host = {generation}.example.com
            database_port = 5432
            database = config_store_{generation}
            database_user = user_{generation}
            database_password = password_{generation}

            [redis]
            socket_timeout = 5
            socket_connect_timeout = 5
            """
        )
        monkeypatch.setenv("NV_CONFIG_MANAGER_INI", str(path))
        clear_config_cache()
        url = Settings().database_url_obj
        assert url.host == ("db.example.com" if pinned else f"{generation}.example.com")
        assert url.port == (5433 if pinned else 5432)
        assert url.database == ("config_store_v2" if pinned else f"config_store_{generation}")
        assert url.username == f"user_{generation}"
        assert url.password == f"password_{generation}"


def test_pinned_database_target_does_not_need_ini_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the target in the environment, the INI only has to carry credentials."""
    parser = ConfigParser()
    parser.read_string(
        """
        [config_store]
        database_user = user
        database_password = password

        [redis]
        host = localhost
        port = 6379
        db = 0
        ssl = false
        socket_timeout = 5
        socket_connect_timeout = 5
        """
    )
    monkeypatch.setattr(config_module, "load_config", lambda: parser)
    monkeypatch.setenv("NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_HOST", "db.example.com")
    monkeypatch.setenv("NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_PORT", "5433")
    monkeypatch.setenv("NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_NAME", "config_store_v2")

    url = Settings().database_url_obj

    assert (url.host, url.port, url.database) == ("db.example.com", 5433, "config_store_v2")
