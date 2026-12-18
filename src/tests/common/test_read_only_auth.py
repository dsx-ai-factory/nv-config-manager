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
"""Per-service read_only_groups admit callers for GET, HEAD, and OPTIONS only."""

from configparser import ConfigParser
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from nv_config_manager.common import auth

ALL_METHODS = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]


def service_config(**service: str) -> ConfigParser:
    config = ConfigParser()
    config.read_dict(
        {
            "auth": {"required": "true", "accept_request_headers": "true"},
            "config_store.api": service,
        }
    )
    return config


def load(config: ConfigParser) -> auth.AuthConfig:
    with patch.dict("os.environ", {"NV_CONFIG_MANAGER_SERVICE": "config_store.api"}):
        auth._auth_config = None
        auth._auth_config_source = None
        return auth.load_auth_config(config)


@pytest.fixture(autouse=True)
def restore_auth_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore the cached auth configuration after each test."""
    for name in ("_auth_config", "_auth_config_source", "_auth_config_tracks_file"):
        monkeypatch.setattr(auth, name, getattr(auth, name))


@pytest.fixture
def service_api(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, list[str]]:
    monkeypatch.setattr(auth, "_auth_config_tracks_file", False)
    monkeypatch.setattr(
        auth,
        "_auth_config",
        auth.AuthConfig(
            required=True,
            accept_request_headers=True,
            allowed_groups=("config-writer",),
            read_only_groups=("config-reader",),
        ),
    )
    app = FastAPI()
    called: list[str] = []

    @app.api_route("/resource", methods=ALL_METHODS)
    def resource() -> dict[str, bool]:
        called.append("resource")
        return {"ok": True}

    @app.api_route("/device/resource", methods=ALL_METHODS)
    def device_resource(
        identity: auth.SSOIdentity | None = Depends(auth.require_sso_or_device),
    ) -> dict[str, bool]:
        called.append("device")
        return {"ok": True}

    @app.post("/healthcheck")
    def healthcheck() -> dict[str, bool]:
        called.append("healthcheck")
        return {"ok": True}

    auth.install_identity_probe(app, deferred_auth_prefixes=("/device",))
    return TestClient(app), called


def headers(groups: str) -> dict[str, str]:
    return {"X-Auth-Request-Email": "reader@example.com", "X-Auth-Request-Groups": groups}


def test_read_only_groups_parsed_from_service_section() -> None:
    config = load(
        service_config(allowed_groups="config-writer", read_only_groups="reader-a, reader-b, ")
    )
    assert config.read_only_groups == ("reader-a", "reader-b")


def test_read_only_groups_default_to_empty() -> None:
    assert load(service_config(allowed_groups="config-writer")).read_only_groups == ()


def test_read_only_groups_require_allowed_groups() -> None:
    """Without allowed_groups every identity has full access, so the grant would do nothing."""
    with pytest.raises(ValueError, match="requires allowed_groups"):
        load(service_config(read_only_groups="config-reader"))


@pytest.mark.parametrize("path", ["/resource", "/device/resource"])
@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_reader_can_read(service_api: tuple[TestClient, list[str]], path: str, method: str) -> None:
    client, called = service_api
    assert client.request(method, path, headers=headers("config-reader")).status_code == 200
    assert len(called) == 1


@pytest.mark.parametrize("path", ["/resource", "/device/resource"])
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_reader_cannot_mutate(
    service_api: tuple[TestClient, list[str]], path: str, method: str
) -> None:
    client, called = service_api
    response = client.request(method, path, headers=headers("config-reader"))
    assert response.status_code == 403
    assert "read-only" in response.json()["detail"]
    assert called == []


@pytest.mark.parametrize("method", ALL_METHODS)
def test_allowed_group_keeps_full_access_with_reader_group(
    service_api: tuple[TestClient, list[str]], method: str
) -> None:
    """Read-only membership adds access; it never removes a full grant."""
    client, called = service_api
    response = client.request(method, "/resource", headers=headers("config-reader,config-writer"))
    assert response.status_code == 200
    assert called == ["resource"]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_other_groups_remain_denied(service_api: tuple[TestClient, list[str]], method: str) -> None:
    client, called = service_api
    response = client.request(method, "/resource", headers=headers("other-team"))
    assert response.status_code == 403
    assert "not a member of any authorized group" in response.json()["detail"]
    assert called == []


def test_unauthenticated_paths_are_unchanged(service_api: tuple[TestClient, list[str]]) -> None:
    client, called = service_api
    assert client.post("/healthcheck", headers=headers("config-reader")).status_code == 200
    assert called == ["healthcheck"]


@pytest.mark.parametrize("source", ["spiffe", "mtls"])
def test_service_and_device_identities_are_unchanged(
    service_api: tuple[TestClient, list[str]], monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    """Group checks apply to user and JWT identities only, as for allowed_groups."""
    identity = auth.SSOIdentity(
        email="", user="service", groups={"all", "config-reader"}, source=source
    )
    monkeypatch.setattr(auth, "extract_identity", lambda *_args, **_kwargs: identity)
    client, called = service_api
    assert client.post("/resource").status_code == 200
    assert called == ["resource"]
