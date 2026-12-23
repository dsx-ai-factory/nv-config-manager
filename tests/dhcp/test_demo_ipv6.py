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
"""Generate Kea6 from the same IPv6 device data imported by the demo designs."""

import ipaddress
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from nv_config_manager.dhcp.kea_dhcp_confgen import generate_config

ROOT = Path(__file__).resolve().parents[2] / "development/mock_topology/context"


def demo_provider(blueprint: str) -> Mock:
    provider = Mock()
    contexts = {}
    subnets = {}
    for path in sorted((ROOT / blueprint / "devices").glob("*.json")):
        device = json.loads(path.read_text()).get("data", {}).get("device") or {}
        if not device.get("primary_ip6_interface"):
            continue
        contexts[device["id"]] = device["config_context"]
        interface = next(
            i for i in device["interfaces"] if i["name"] == device["primary_ip6_interface"]
        )
        address = ipaddress.ip_interface(
            next(a["address"] for a in interface["ip_addresses"] if a.get("ip_version") == 6)
        )
        subnet = subnets.setdefault(
            str(address.network),
            {
                "prefix": address.network,
                "gateway": address.network.network_address + 1,
                "pool_ips": [],
                "reservations": [],
            },
        )
        if interface.get("dhcp_pool") and not next(
            a for a in interface["ip_addresses"] if a.get("ip_version") == 6
        ).get("dhcp_reserve"):
            subnet["pool_ips"].append(address.ip)
        else:
            subnet["reservations"].append(
                {
                    "address": address.ip,
                    "device_id": device["id"],
                    "device_name": device["name"],
                    "interface_name": interface["name"],
                    "interface_role": (interface.get("role") or {}).get("name", ""),
                    "mac_address": interface.get("mac_address"),
                    "serial": device["serial"],
                }
            )
    provider.get_dhcp_site_options = AsyncMock(return_value={})
    provider.get_dhcp_static_data = AsyncMock(return_value=[])
    provider.get_dhcp_contexts = AsyncMock(return_value=contexts)
    provider.get_dhcp_auto_subnets = AsyncMock(return_value=list(subnets.values()))
    return provider


@pytest.mark.parametrize("blueprint", ["air_trial", "air_superpod", "superpod"])
async def test_demo_data_produces_reservations_for_unmodified_clients(blueprint: str) -> None:
    config = (await generate_config(demo_provider(blueprint), version=6))["Dhcp6"]
    assert config["subnet6"]
    expected = {}
    for path in (ROOT / blueprint / "devices").glob("*.json"):
        device = json.loads(path.read_text()).get("data", {}).get("device") or {}
        if not device.get("primary_ip6_interface"):
            continue
        interface = next(
            i for i in device["interfaces"] if i["name"] == device["primary_ip6_interface"]
        )
        address = next(
            a["address"].split("/")[0]
            for a in interface["ip_addresses"]
            if a.get("ip_version") == 6
        )
        options = device["config_context"]["dhcp"]["options"]["ipv6"]
        expected[address] = (
            {"duid": options["client_id_template"]}
            if "client_id_template" in options
            else {"hw-address": interface["mac_address"]}
        )
    assert {r["ip-addresses"][0] for r in config["reservations"]} == set(expected)
    for reservation in config["reservations"]:
        identifier = expected[reservation["ip-addresses"][0]]
        key, value = next(iter(identifier.items()))
        assert reservation[key] == value
        assert ("hw-address" if key == "duid" else "duid") not in reservation
    assert all(
        ipaddress.ip_address(a).version == 6
        for r in config["reservations"]
        for a in r["ip-addresses"]
    )
