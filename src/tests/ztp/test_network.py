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
"""Test device authorization across native and mapped IPv6 connections."""

import socket
from configparser import ConfigParser
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from nv_config_manager.ztp.api import device_v1, metrics
from nv_config_manager.ztp.api.main import main
from nv_config_manager.ztp.network import normalize_address
from nv_config_manager.ztp.sftp import main as sftp_main


@pytest.mark.parametrize(
    "peer,expected",
    [
        ("::ffff:192.0.2.20", "192.0.2.20"),
        ("2001:0db8:0000::1", "2001:db8::1"),
        ("testclient", "testclient"),
    ],
)
def test_canonical_device_address(peer, expected):
    assert normalize_address(peer) == expected


@pytest.mark.parametrize(
    "peer,allowed,status",
    [
        ("::ffff:192.0.2.20", "192.0.2.20", 200),
        ("2001:db8::1", "2001:0db8:0000::1", 200),
        ("::ffff:192.0.2.21", "192.0.2.20", 403),
    ],
)
async def test_anonymous_device_authorization_canonicalizes_addresses(peer, allowed, status):
    device = SimpleNamespace(addresses=[allowed])
    request = Request({"type": "http", "client": (peer, 12345)})
    with (
        patch.object(device_v1, "auth_required", return_value=True),
        patch.object(device_v1, "require_sso_or_device", new_callable=AsyncMock, return_value=None),
        patch.object(device_v1, "_get_device_data", new_callable=AsyncMock, return_value=device),
    ):
        if status == 200:
            assert await device_v1._authorize_request(request, "device-id") is device
        else:
            with pytest.raises(HTTPException) as exc:
                await device_v1._authorize_request(request, "device-id")
            assert exc.value.status_code == 403


def test_ztp_http_listener_accepts_ipv4_and_ipv6(monkeypatch):
    if not socket.has_dualstack_ipv6():
        pytest.skip("host has no dual-stack IPv6 sockets")
    monkeypatch.setattr("sys.argv", ["ztp", "--host", "::", "--port", "0"])

    def verify_listener(*, sockets):
        listener = sockets[0]
        port = listener.getsockname()[1]
        listener.settimeout(2)
        for family, host in [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")]:
            with socket.socket(family, socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect((host, port))
                conn, _ = listener.accept()
                conn.close()

    with (
        patch("nv_config_manager.ztp.api.main.restart_on_config_change"),
        patch("nv_config_manager.ztp.api.main.uvicorn.Server") as server,
    ):
        server.return_value.run.side_effect = verify_listener
        main()
        server.return_value.run.assert_called_once()


@pytest.mark.parametrize(
    "peer,expected",
    [("::ffff:127.0.0.1", None), ("::1", None), ("::ffff:192.0.2.20", "192.0.2.20")],
)
def test_device_metrics_normalize_and_filter_loopback_peers(peer, expected):
    info = SimpleNamespace(
        request=SimpleNamespace(
            client=SimpleNamespace(host=peer),
            path_params={"device_uuid": "switch"},
            base_url="http://ztp/",
        )
    )
    counter = Mock()
    with patch.object(metrics, "Counter", return_value=counter):
        metrics.device_http_requests()(info)
    if expected is None:
        counter.labels.assert_not_called()
    else:
        counter.labels.assert_called_once_with(expected, "http://ztp/", "switch")
        counter.labels.return_value.inc.assert_called_once_with()


@pytest.mark.parametrize("device,expected", [(False, 9010), (True, 8010)])
def test_ztp_listener_role_reads_ini(device, expected, monkeypatch):
    ini = ConfigParser()
    ini.read_dict({"ztp": {"listen_host": "127.0.0.2", "api_port": "9010", "device_port": "8010"}})
    monkeypatch.setattr("sys.argv", ["ztp"] + (["--device"] if device else []))
    with (
        patch("nv_config_manager.ztp.api.main.load_config", return_value=ini),
        patch("nv_config_manager.ztp.api.main.restart_on_config_change"),
        patch("nv_config_manager.ztp.api.main.uvicorn.Config") as config,
        patch("nv_config_manager.ztp.api.main.uvicorn.Server"),
    ):
        main()
    assert config.call_args.kwargs["host"] == "127.0.0.2"
    assert config.call_args.kwargs["port"] == expected


def test_sftp_listener_reads_ini(monkeypatch):
    ini = ConfigParser()
    ini.read_dict({"ztp": {"listen_host": "::", "sftp_port": "2223"}})
    monkeypatch.setattr("sys.argv", ["ztp-sftp"])
    with (
        patch.object(sftp_main, "load_config", return_value=ini),
        patch.object(sftp_main, "restart_on_config_change"),
        patch.object(sftp_main, "start_server") as start,
    ):
        sftp_main.main()
    start.assert_called_once_with(host="::", port=2223, level="INFO")
