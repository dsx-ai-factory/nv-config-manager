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
"""Regression coverage for DHCPv6 configuration and independent health gates."""

import ipaddress
from configparser import ConfigParser
from unittest.mock import AsyncMock, Mock, call, patch

import pytest
from fastapi.testclient import TestClient

from nv_config_manager.dhcp import api as dhcp_api
from nv_config_manager.dhcp import cli, config_hash
from nv_config_manager.dhcp.api import app
from nv_config_manager.dhcp.api import main as dhcp_main
from nv_config_manager.dhcp.kea import KeaClient, KeaException
from nv_config_manager.dhcp.kea_dhcp_confgen import (
    DhcpConfigGenerationError,
    _add_reservation_identifier,
    _generate_reservations,
    _get_subnet_options,
    _substitute_options,
    generate_config,
)


async def test_ipv6_generated_reservation_uses_kea6_schema():
    provider = Mock()
    provider.get_dhcp_site_options = AsyncMock(return_value={})
    provider.get_dhcp_static_data = AsyncMock(return_value=[])
    provider.get_dhcp_contexts = AsyncMock(return_value={})
    provider.get_dhcp_auto_subnets = AsyncMock(
        return_value=[
            {
                "prefix": ipaddress.ip_network("2001:db8:1::/64"),
                "gateway": ipaddress.ip_address("2001:db8:1::1"),
                "pool_ips": [ipaddress.ip_address("2001:db8:1::20")],
                "reservations": [
                    {
                        "address": ipaddress.ip_address("2001:db8:1::10"),
                        "device_name": "switch-01",
                        "interface_name": "eth0",
                        "mac_address": "44:38:39:00:00:02",
                    }
                ],
            }
        ]
    )
    config = (await generate_config(provider, version=6))["Dhcp6"]
    assert config["reservations"][0]["ip-addresses"] == ["2001:db8:1::10"]
    assert "ip-address" not in config["reservations"][0]
    assert "routers" not in {opt["name"] for opt in config["subnet6"][0]["option-data"]}
    assert config["control-socket"]["socket-name"].endswith("socket_6")
    assert config["reservations"][0]["hw-address"] == "44:38:39:00:00:02"
    provider.get_dhcp_auto_subnets.assert_awaited_once_with(family=6, is_aggregate_managed=False)


def test_verified_hashes_do_not_overwrite_each_other(monkeypatch, tmp_path):
    monkeypatch.setattr(config_hash, "EXPECTED_CONFIG_HASH_FILE", str(tmp_path / "hash"))
    assert config_hash.write_expected_config_hash("ipv4", 4)
    assert config_hash.write_expected_config_hash("ipv6", 6)
    assert config_hash.read_expected_config_hash(4) == "ipv4"
    assert config_hash.read_expected_config_hash(6) == "ipv6"


@pytest.mark.parametrize(
    "running_v6,status_v6,expected_status",
    [
        ("six", 0, 200),
        ("wrong", 0, 500),
        ("six", 1, 500),
        (None, 0, 500),
    ],
)
def test_dual_stack_readiness_requires_both_families(
    monkeypatch, running_v6, status_v6, expected_status
):
    monkeypatch.setattr("nv_config_manager.dhcp.api.load_config", lambda: _dual_stack_ini())
    with (
        patch.object(
            KeaClient,
            "status",
            new_callable=AsyncMock,
            side_effect=[[{"result": 0}], [{"result": status_v6}]],
        ) as status,
        patch.object(
            KeaClient, "get_config_hash", new_callable=AsyncMock, side_effect=["four", running_v6]
        ),
        patch("nv_config_manager.dhcp.api.read_expected_config_hash", side_effect=["four", "six"]),
    ):
        response = TestClient(app).get("/healthcheck")
    assert response.status_code == expected_status
    assert status.call_args_list == [call(version=4), call(version=6)]


def test_dead_ipv6_fails_liveness_without_reading_hashes(monkeypatch):
    monkeypatch.setattr("nv_config_manager.dhcp.api.load_config", lambda: _dual_stack_ini())
    with (
        patch.object(
            KeaClient,
            "status",
            new_callable=AsyncMock,
            side_effect=[[{"result": 0}], [{"result": 1}]],
        ),
        patch.object(KeaClient, "get_config_hash", new_callable=AsyncMock) as hashes,
    ):
        assert TestClient(app).get("/livez").status_code == 500
    hashes.assert_not_called()


@pytest.mark.parametrize("family", [4, 6])
@pytest.mark.parametrize("healthy", [False, True])
def test_serving_role_probes_only_its_own_family(monkeypatch, family, healthy):
    monkeypatch.setattr("nv_config_manager.dhcp.api.load_config", lambda: _dual_stack_ini())
    monkeypatch.setattr(app.state, "probe_ip_version", family, raising=False)

    async def status_for_role(version):
        assert version == family, "A failing peer family must not be probed"
        return [{"result": 0 if healthy else 1}]

    with (
        patch.object(KeaClient, "status", new_callable=AsyncMock, side_effect=status_for_role),
        patch.object(KeaClient, "get_config_hash", new_callable=AsyncMock, return_value="verified"),
        patch("nv_config_manager.dhcp.api.read_expected_config_hash", return_value="verified"),
    ):
        client = TestClient(app)
        assert client.get("/livez").status_code == (200 if healthy else 500)
        assert client.get("/healthcheck").status_code == (200 if healthy else 500)


@pytest.mark.parametrize("host_template", ["{{ ztp_server }}", "[{{ ztp_server }}]"])
def test_ipv6_bootfile_url_brackets_literal_host(host_template):
    result = _substitute_options(
        {"bootfile-url": "http://" + host_template + "/v1/device/{{ device_id }}/boot-script"},
        {"ztp": {"ipv6": ["2001:db8::10"]}},
        {"address": ipaddress.ip_address("2001:db8::20"), "device_id": "switch"},
    )
    assert result["bootfile-url"] == "http://[2001:db8::10]/v1/device/switch/boot-script"


def test_kea_ipv6_control_endpoint_brackets_host():
    assert KeaClient(host="2001:db8::10").url == "http://[2001:db8::10]:8000/"


@pytest.mark.parametrize(
    "template,expected",
    [
        ("http://2001:db8::10/", "http://2001:db8::10/"),
        ("http://{{ ztp_server }}:8080/", "http://[2001:db8::1]:8080/"),
        ("http://{{- ztp_server -}}:8080/", "http://[2001:db8::1]:8080/"),
        ("http://{{ ztp_server|lower }}:8080/", "http://[2001:db8::1]:8080/"),
        ('http://{{ ztp_server|replace(":", "-") }}:8080/', "http://2001-db8--1:8080/"),
        ("http://[{{ ztp_server }}]:8080/", "http://[2001:db8::1]:8080/"),
        (
            "http://{{ ztp_server }}/x?next=http://2001:db8::10/",
            "http://[2001:db8::1]/x?next=http://2001:db8::10/",
        ),
    ],
)
def test_ipv6_url_host_substitution_preserves_other_addresses_and_ports(template, expected):
    result = _substitute_options(
        {"bootfile-url": template},
        {"ztp": {"ipv6": ["2001:db8::1"]}},
        {"address": ipaddress.ip_address("2001:db8::20"), "device_id": "switch"},
    )
    assert result["bootfile-url"] == expected


@pytest.mark.parametrize("interface", ["eth0", "net1"])
def test_unicast_binding_uses_local_pod_ip_without_mutating_shared_payload(monkeypatch, interface):
    shared = {"Dhcp6": {"interfaces-config": {"interfaces": ["eth0"]}}}
    config = _dual_stack_ini()
    config.set("dhcp.kea", "interface", interface)
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(
        cli.Path,
        "read_text",
        lambda self: (
            f"fd000010000000000000000000000002 02 40 00 80 {interface}\n"
            f"fd000010000000000000000000000003 02 40 00 80 {interface}\n"
        ),
    )
    monkeypatch.setenv("NV_CONFIG_MANAGER_POD_IPS", "10.244.0.2,fd00:10::2")
    first = cli._with_pod_unicast_listener(shared, 6)
    monkeypatch.setenv("NV_CONFIG_MANAGER_POD_IPS", "10.244.0.3,fd00:10::3")
    second = cli._with_pod_unicast_listener(shared, 6)
    assert first["Dhcp6"]["interfaces-config"]["interfaces"] == [f"{interface}/fd00:10::2"]
    assert second["Dhcp6"]["interfaces-config"]["interfaces"] == [f"{interface}/fd00:10::3"]
    assert shared["Dhcp6"]["interfaces-config"]["interfaces"] == ["eth0"]
    assert cli._with_pod_unicast_listener(shared, 4) is shared


@pytest.mark.parametrize("owner", ["eth0", ""])
def test_unicast_binding_rejects_wrong_interface_without_mutating_payload(monkeypatch, owner):
    config = _dual_stack_ini()
    config.set("dhcp.kea", "interface", "net1")
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setenv("NV_CONFIG_MANAGER_POD_IPS", "fd00:10::2")
    monkeypatch.setattr(
        cli.Path,
        "read_text",
        lambda self: f"fd000010000000000000000000000002 02 40 00 80 {owner}\n" if owner else "",
    )
    shared = {"Dhcp6": {"interfaces-config": {"interfaces": ["net1"]}}}
    with pytest.raises(KeaException, match="not assigned to configured interface net1"):
        cli._with_pod_unicast_listener(shared, 6)
    assert shared["Dhcp6"]["interfaces-config"]["interfaces"] == ["net1"]


def test_ipv4_only_pod_cannot_claim_dhcp6_unicast_is_configured(monkeypatch):
    monkeypatch.setenv("NV_CONFIG_MANAGER_POD_IPS", "10.244.0.2")
    with pytest.raises(KeaException, match="dual-stack cluster"):
        cli._with_pod_unicast_listener({"Dhcp6": {}}, 6)


@pytest.mark.parametrize("version", [4, 6])
async def test_interface_options_are_scoped_by_address_family(version):
    provider = Mock()
    provider.get_dhcp_site_options = AsyncMock(return_value={})
    provider.get_dhcp_static_data = AsyncMock(return_value=[])
    provider.get_dhcp_contexts = AsyncMock(
        return_value={
            "switch": {
                "dhcp": {
                    "options": {
                        "interface_names": {
                            "Management1": {
                                "reservation_options": {
                                    "boot-file-name": "http://{{ ztp_server }}/boot"
                                }
                            }
                        }
                    }
                },
                "ztp": {"ipv4": ["192.0.2.1"]},
            }
        }
    )
    prefix = "192.0.2.0/24" if version == 4 else "2001:db8:1::/64"
    gateway = "192.0.2.1" if version == 4 else "2001:db8:1::1"
    address = "192.0.2.10" if version == 4 else "2001:db8:1::10"
    provider.get_dhcp_auto_subnets = AsyncMock(
        return_value=[
            {
                "prefix": ipaddress.ip_network(prefix),
                "gateway": ipaddress.ip_address(gateway),
                "pool_ips": [],
                "reservations": [
                    {
                        "address": ipaddress.ip_address(address),
                        "device_name": "switch",
                        "device_id": "switch",
                        "interface_name": "Management1",
                        "interface_role": "management",
                        "mac_address": "44:38:39:00:00:02",
                    }
                ],
            }
        ]
    )
    config = (await generate_config(provider, version=version))[f"Dhcp{version}"]
    options = config["reservations"][0]["option-data"]
    assert options == (
        [{"name": "boot-file-name", "data": "http://192.0.2.1/boot"}] if version == 4 else []
    )


def test_explicit_ipv6_options_and_duid_do_not_inherit_ipv4_settings():
    reservation = {
        "address": ipaddress.ip_address("2001:db8::10"),
        "device_id": "switch",
        "device_name": "switch",
        "interface_name": "Management1",
        "interface_role": "management",
        "serial": "AB",
    }
    contexts = {
        "switch": {
            "dhcp": {
                "options": {
                    "client_id_template": "v4-only",
                    "interface_names": {
                        "Management1": {
                            "reservation_options": {
                                "boot-file-name": "http://{{ ztp_server }}/boot"
                            }
                        }
                    },
                    "ipv6": {
                        "client_id_template": "00:02:00:00:00:01:{{ serial | hex }}",
                        "interface_names": {
                            "Management1": {"reservation_options": {"dns-servers": "2001:db8::53"}}
                        },
                    },
                }
            }
        }
    }
    assert _get_subnet_options(reservation, contexts) == ({}, {"dns-servers": "2001:db8::53"}, {})
    entry = {}
    _add_reservation_identifier(entry, reservation, contexts)
    assert entry == {"duid": "00:02:00:00:00:01:41:42"}


def _dual_stack_ini():
    config = ConfigParser()
    config.read_dict({"dhcp.kea": {"dhcp6_enabled": "true"}})
    return config


@pytest.mark.parametrize("healthcheck,expected", [(False, 9011), (True, 9091)])
def test_dhcp_listener_role_reads_ini(healthcheck, expected, monkeypatch):
    ini = ConfigParser()
    ini.read_dict(
        {"dhcp": {"listen_host": "127.0.0.2", "api_port": "9011", "healthcheck_port": "9091"}}
    )
    monkeypatch.setattr("sys.argv", ["dhcp"] + (["--healthcheck"] if healthcheck else []))
    with (
        patch("nv_config_manager.dhcp.api.load_config", return_value=ini),
        patch("nv_config_manager.dhcp.api.restart_on_config_change"),
        patch("nv_config_manager.dhcp.api.uvicorn.Config") as config,
        patch("nv_config_manager.dhcp.api.uvicorn.Server"),
    ):
        dhcp_main()
    assert config.call_args.kwargs["host"] == "127.0.0.2"
    assert config.call_args.kwargs["port"] == expected


def test_environment_cannot_override_ini_enabled_families(monkeypatch):
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"dhcp6_enabled": "false"}})
    monkeypatch.setenv("KEA_DHCP6_ENABLED", "true")
    with patch("nv_config_manager.dhcp.api.load_config", return_value=ini):
        assert dhcp_api._enabled_ip_versions() == (4,)


@pytest.mark.parametrize(
    "automatic_address,static_address",
    [
        ("2001:db8::10", "2001:0db8:0:0:0:0:0:10"),
        ("2001:0db8:0:0:0:0:0:10", "2001:db8::10"),
    ],
)
def test_ipv6_conflict_detection_uses_canonical_keys(automatic_address, static_address):
    automatic = {
        "hostname": "automatic",
        "duid": "00:03:00:01:02:00:00:00:00:01",
        "ip-addresses": [automatic_address],
    }
    static = {
        "hostname": "static",
        "duid": "00:03:00:01:02:00:00:00:00:02",
        "ip-addresses": [static_address],
    }
    distinct = {
        "hostname": "distinct",
        "duid": "00:03:00:01:02:00:00:00:00:03",
        "ip-addresses": ["2001:0db8:0:0:0:0:0:20"],
    }
    result = _generate_reservations(
        [{"Dhcp6": {"reservations": [static, distinct]}}], [automatic], 6
    )
    assert result == [automatic, distinct]
    assert result[0]["ip-addresses"] == [automatic_address]
    assert result[1]["ip-addresses"] == ["2001:0db8:0:0:0:0:0:20"]


def test_explicit_ipv6_duid_template_takes_precedence_over_mac():
    candidate = {
        "address": ipaddress.ip_address("fd00::10"),
        "mac_address": "02:00:00:00:00:01",
        "serial": "DEMO-1",
        "device_id": "demo",
    }
    contexts = {
        "demo": {
            "dhcp": {"options": {"ipv6": {"client_id_template": "00:03:00:01:02:00:00:00:00:01"}}}
        }
    }
    entry = {}
    _add_reservation_identifier(entry, candidate, contexts)
    assert entry == {"duid": "00:03:00:01:02:00:00:00:00:01"}
    candidate["address"] = ipaddress.ip_address("192.0.2.10")
    entry = {}
    _add_reservation_identifier(entry, candidate, contexts)
    assert entry == {"hw-address": "02:00:00:00:00:01"}


@pytest.mark.parametrize("template", ["00:03:00:01:02:00:00:00:00:01", "{{ serial | hex }}"])
def test_ipv6_template_without_serial_keeps_mac_fallback(template):
    candidate = {
        "address": ipaddress.ip_address("fd00::10"),
        "mac_address": "02:00:00:00:00:01",
        "serial": "",
        "device_id": "demo",
    }
    contexts = {"demo": {"dhcp": {"options": {"ipv6": {"client_id_template": template}}}}}
    entry = {}
    _add_reservation_identifier(entry, candidate, contexts)
    assert entry == {"hw-address": "02:00:00:00:00:01"}


def test_raw_serial_fallback_is_ipv4_only():
    candidate = {
        "address": ipaddress.ip_address("fd00::10"),
        "serial": "DEMO-1",
        "device_id": "demo",
    }
    with pytest.raises(DhcpConfigGenerationError, match="DUID client_id_template"):
        _add_reservation_identifier({}, candidate, {})
    candidate["address"] = ipaddress.ip_address("192.0.2.10")
    entry = {}
    _add_reservation_identifier(entry, candidate, {})
    assert entry == {"client-id": "'DEMO-1'"}
