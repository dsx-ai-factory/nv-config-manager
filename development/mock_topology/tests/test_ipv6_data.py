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
"""Exercise the normal topology loaders and templates with built-in IPv6 data."""

import importlib.util
import ipaddress
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def context_module(monkeypatch: pytest.MonkeyPatch) -> Any:
    # Only Context's Django shell is replaced; all data loading and rendering
    # below executes the production topology code without a Nautobot database.
    for name in (
        "django",
        "django.utils",
        "django.utils.text",
        "nautobot_design_builder",
        "nautobot_design_builder.context",
    ):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    sys.modules["django.utils.text"].slugify = str
    builder = sys.modules["nautobot_design_builder.context"]
    builder.Context = object
    builder.context_file = lambda *args: lambda cls: cls
    spec = importlib.util.spec_from_file_location(
        f"{__package__.rsplit('.', 1)[0]}.context",
        ROOT / "context/__init__.py",
        submodule_search_locations=[str(ROOT / "context")],
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("blueprint", ["air_trial", "air_superpod", "superpod"])
def test_topology_loads_ipv6_ipam_and_primary_addresses(
    context_module: Any, blueprint: str
) -> None:
    context = context_module.BaseContext.__new__(context_module.BaseContext)
    context.context_dir = blueprint
    context.device_file_glob = "[ab]0*.json" if blueprint == "superpod" else "*.json"
    context.json = {}
    context._load_devices()
    context._load_aggregate_prefixes()
    context._load_prefixes()
    context._assign_ip_address_parent_prefixes()
    context._load_prefix_gateway_relationships()
    assert all(
        ipaddress.ip_address(relationship["gateway"]).version == 4
        for relationship in context.json["prefix_gateway_relationships"]
    )
    dhcp_prefixes = {p["prefix"] for p in context.json["prefixes"] if "dhcp-subnet" in p["tags"]}
    seen_addresses = set()
    cumulus = [
        d for d in context.json["devices"] if "Cumulus" in (d.get("platform") or {}).get("name", "")
    ]
    assert len(cumulus) >= 3
    for device in cumulus:
        name = device["primary_ip6_interface"]
        interface = next(i for i in device["interfaces"] if i["name"] == name)
        address = next(a for a in interface["ip_addresses"] if a["ip_version"] == 6)
        parsed = ipaddress.ip_interface(address["address"])
        assert str(parsed.network) in dhcp_prefixes
        assert address["parent_prefix"] == str(parsed.network)
        assert address["dhcp_reserve"] is True
        assert parsed.ip not in seen_addresses
        seen_addresses.add(parsed.ip)
        options = device["config_context"]["dhcp"]["options"]["ipv6"]
        if blueprint.startswith("air_"):
            assert "client_id_template" not in options
            assert len(bytes.fromhex(interface["mac_address"].replace(":", ""))) == 6
        else:
            assert bytes.fromhex(options["client_id_template"].replace(":", "")).startswith(
                bytes.fromhex("00030001")
            )
    environment = Environment(loader=FileSystemLoader(ROOT / "jobs/designs"))
    addresses = yaml.safe_load(
        environment.get_template("ip_addresses.yaml.j2").render(
            json=context.json,
            global_defaults={"namespace": "Global", "ip_address_status": "Active"},
        )
    )["ip_addresses"]
    routing_only = {
        ip["address"]
        for device in context.json["devices"]
        for interface in device["interfaces"]
        for ip in interface.get("ip_addresses", [])
        if ip.get("dhcp_disabled")
    }
    for address in addresses:
        if address["!create_or_update:address"] in routing_only:
            assert "tags" not in address
        if (
            ":" in address["!create_or_update:address"]
            and ipaddress.ip_interface(address["!create_or_update:address"]).ip in seen_addresses
        ):
            assert address["tags"] == [{"!get:name": "dhcp-reserve"}]
    rendered = yaml.safe_load(
        environment.get_template("primary_ip6.yaml.j2").render(json=context.json)
    )
    assert len(rendered["devices"]) == len(cumulus)
    assert all(
        ipaddress.ip_interface(d["primary_ip6"]["!get:address"]).version == 6
        for d in rendered["devices"]
    )


def test_aggregate_lookup_skips_other_address_families(context_module: Any) -> None:
    aggregates = [{"prefix": "10.0.0.0/8"}, {"prefix": "fd00::/8"}]
    assert context_module.find_containing_aggregate("fd00:1::/64", aggregates) == aggregates[1]
    assert context_module.find_containing_aggregate("10.1.0.0/16", aggregates) == aggregates[0]


@pytest.mark.parametrize("blueprint", ["air_trial", "air_superpod"])
def test_demo_explicit_interface_macs_are_unique(context_module: Any, blueprint: str) -> None:
    context = context_module.BaseContext.__new__(context_module.BaseContext)
    context.context_dir = blueprint
    context.device_file_glob = "*.json"
    context.json = {}
    context._load_devices()
    macs = [
        i["mac_address"].lower()
        for d in context.json["devices"]
        for i in d["interfaces"]
        if i.get("mac_address") and i["mac_address"] != "auto"
    ]
    assert len(macs) == len(set(macs))
