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
"""Regression tests for the DSX Air template plugin."""

import ipaddress
from pathlib import Path

import pytest
import yaml
from jinja2 import ChoiceLoader, FileSystemLoader
from nv_config_manager_dcim import (
    DeviceRenderData,
    LocationRenderData,
    RenderConnectedDevice,
    RenderConnectedInterface,
    RenderData,
    RenderDeviceIdentity,
    RenderFirmwareData,
    RenderInterface,
    RenderIPAddress,
    RenderL2Vni,
    RenderLocation,
    RenderLocationAddressSpace,
    RenderOverlayData,
    RenderPrefix,
    RenderRoutingData,
    RenderVlan,
)
from nv_config_manager_templates.render import Renderer

REPOSITORY_ROOT = Path(__file__).parents[3]
PLUGIN_TEMPLATE_ROOT = (
    REPOSITORY_ROOT
    / "development/air_sim/template_plugins/superpod-template-plugin/src"
    / "nv_config_manager_superpod_templates/templates"
)
BRIDGE_TEMPLATE = "cumulus-linux/superpod-demo-common/include/bridge.j2"
INTERFACE_TEMPLATE = "cumulus-linux/superpod-demo-common/include/interface.j2"


def test_hyperreach_port_stays_full_width_alongside_spx_breakouts() -> None:
    """An unaddressed LLDP fixture port is not an implicit two-way breakout."""
    location = RenderLocation(name="SPO01", kind="Site")
    render_data = RenderData(
        device=DeviceRenderData(
            identity=RenderDeviceIdentity(
                id="cin-leaf",
                name="su01-cin-leaf-r01",
                platform="Cumulus Linux",
                role="CIN-LEAF",
                model="SN5600",
                location=location,
            ),
            interfaces=tuple(
                RenderInterface(name=name, type="400GBASE_X_QSFPDD", enabled=True, mtu=9216)
                for name in ("swp2", "swp3s0", "swp3s1")
            ),
            firmware=RenderFirmwareData(desired_version="5.16.1"),
        ),
        location=LocationRenderData(location=location),
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = ChoiceLoader(
        [FileSystemLoader(PLUGIN_TEMPLATE_ROOT), renderer.environment.loader]
    )
    renderer.environment.globals["superpod_spectrumx"] = True

    interfaces = yaml.safe_load(renderer.render(INTERFACE_TEMPLATE, render_data))["interface"]

    assert interfaces["swp2"]["link"] == {"mtu": 9216, "state": {"up": {}}}
    assert interfaces["swp2"]["type"] == "swp"
    assert "ipv4" not in interfaces["swp2"]
    assert "bridge" not in interfaces["swp2"]
    assert interfaces["swp3"]["link"]["breakout"] == {"2x": {}}
    assert interfaces["swp3s0"]["link"]["state"] == {"up": {}}
    assert interfaces["swp3s1"]["link"]["state"] == {"up": {}}


def test_bridge_uses_provider_neutral_overlay_data() -> None:
    """Air VLAN-to-VNI mappings render from the typed overlay contract."""
    location = RenderLocation(name="SPO01", kind="Site")
    vlan = RenderVlan(vid=100, name="OOB-MGMT")
    render_data = RenderData(
        device=DeviceRenderData(
            identity=RenderDeviceIdentity(
                id="air-oob-mleaf-01",
                name="oob-mleaf-01",
                platform="Cumulus Linux",
                role="OOB-MLEAF",
                model="Cumulus VX",
                location=location,
            ),
            interfaces=(
                RenderInterface(
                    name="vlan100",
                    type="VIRTUAL",
                    enabled=True,
                    untagged_vlan=vlan,
                ),
            ),
            overlays=RenderOverlayData(
                l2_vnis=(RenderL2Vni(vlan=vlan, vni=10100),),
            ),
            firmware=RenderFirmwareData(desired_version="5.16.1"),
        ),
        location=LocationRenderData(location=location),
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = ChoiceLoader(
        [FileSystemLoader(PLUGIN_TEMPLATE_ROOT), renderer.environment.loader]
    )

    rendered = yaml.safe_load(renderer.render(BRIDGE_TEMPLATE, render_data))

    assert rendered["bridge"]["domain"]["br_default"]["vlan"]["100"]["vni"] == {"10100": {}}


def test_demo_management_interface_renders_its_ipv6_address() -> None:
    location = RenderLocation(name="SPO01", kind="Site")
    render_data = RenderData(
        device=DeviceRenderData(
            identity=RenderDeviceIdentity(
                id="demo",
                name="demo",
                platform="Cumulus Linux",
                role="TAN-HLEAF",
                model="SN5600",
                location=location,
            ),
            interfaces=(
                RenderInterface(
                    name="eth0",
                    type="1000BASE_T",
                    enabled=True,
                    addresses=(
                        RenderIPAddress(
                            address=ipaddress.ip_interface("fd00::10/64"),
                            host=ipaddress.ip_address("fd00::10"),
                            version=6,
                        ),
                    ),
                ),
            ),
            firmware=RenderFirmwareData(desired_version="5.16.1"),
        ),
        location=LocationRenderData(location=location),
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = ChoiceLoader(
        [FileSystemLoader(PLUGIN_TEMPLATE_ROOT), renderer.environment.loader]
    )
    rendered = yaml.safe_load(renderer.render(INTERFACE_TEMPLATE, render_data))
    assert rendered["interface"]["eth0"]["ipv6"]["address"] == {"fd00::10/64": {}}


def test_air_ipv6_management_renders_gateway_and_bgp_paths() -> None:
    location = RenderLocation(name="TRIAL01", kind="Site")

    def address(value: str) -> RenderIPAddress:
        parsed = ipaddress.ip_interface(value)
        return RenderIPAddress(address=parsed, host=parsed.ip, version=parsed.version)

    render_data = RenderData(
        device=DeviceRenderData(
            identity=RenderDeviceIdentity(
                id="oob",
                name="oob",
                platform="Cumulus Linux",
                role="OOB-MLEAF",
                model="Cumulus VX",
                location=location,
            ),
            interfaces=(
                RenderInterface(
                    name="swp1",
                    type="1000BASE_T",
                    enabled=True,
                    addresses=(address("10.120.0.1/31"), address("fd00:6e76:636d:1::1/64")),
                    connected_interface=RenderConnectedInterface(
                        name="eth1",
                        addresses=(address("10.120.0.0/31"), address("fd00:6e76:636d:1::2/64")),
                        device=RenderConnectedDevice(
                            name="server", role="OOB-Server", routing_asn="65000"
                        ),
                    ),
                ),
                RenderInterface(
                    name="Vlan100",
                    type="VIRTUAL",
                    enabled=True,
                    untagged_vlan=RenderVlan(vid=100),
                    addresses=(address("10.120.1.1/24"), address("fd00:6e76:636d:2::1/64")),
                ),
                RenderInterface(
                    name="eth0",
                    type="1000BASE_T",
                    enabled=True,
                    addresses=(address("192.0.2.10/24"), address("fd00:10::10/64")),
                ),
            ),
            firmware=RenderFirmwareData(desired_version="5.16.1"),
        ),
        location=LocationRenderData(location=location),
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = ChoiceLoader(
        [FileSystemLoader(PLUGIN_TEMPLATE_ROOT), renderer.environment.loader]
    )
    config = yaml.safe_load(
        renderer.render("cumulus-linux/superpod-demo-common/include/vrf.j2", render_data)
    )["vrf"]
    bgp = config["default"]["router"]["bgp"]
    assert bgp["address-family"]["ipv6-unicast"]["redistribute"]["connected"]["state"] == "enabled"
    assert bgp["neighbor"]["fd00:6e76:636d:1::2"]["peer-group"] == "IPV6-MANAGEMENT"
    assert (
        bgp["peer-group"]["IPV6-MANAGEMENT"]["address-family"]["ipv6-unicast"]["state"] == "enabled"
    )
    assert config["mgmt"]["router"]["static"]["::/0"]["via"] == {
        "fd00:10::1": {"type": "ipv6-address"}
    }
    interfaces = yaml.safe_load(renderer.render(INTERFACE_TEMPLATE, render_data))["interface"]
    assert interfaces["Vlan100"]["ipv6"]["address"] == {"fd00:6e76:636d:2::1/64": {}}


@pytest.mark.parametrize("local_families", [(4,), (6,), (4, 6)])
@pytest.mark.parametrize("peer_families", [(4,), (6,), (4, 6)])
@pytest.mark.parametrize("peer_ipv6_mode", ["global", "link-local-first", "link-local-only"])
def test_air_link_families_render_independently(
    local_families: tuple[int, ...], peer_families: tuple[int, ...], peer_ipv6_mode: str
) -> None:
    def addresses(values: dict[int, str], families: tuple[int, ...]) -> tuple[RenderIPAddress, ...]:
        result = []
        for family in families:
            parsed = ipaddress.ip_interface(values[family])
            result.append(RenderIPAddress(address=parsed, host=parsed.ip, version=parsed.version))
        return tuple(result)

    local_addresses = addresses({4: "10.120.0.1/31", 6: "fd00:6e76:636d:1::1/64"}, local_families)
    management_addresses = addresses({4: "192.0.2.10/24", 6: "fd00:10::10/64"}, local_families)
    peer_addresses = addresses({4: "10.120.0.0/31", 6: "fd00:6e76:636d:1::2/64"}, peer_families)
    if 6 in peer_families and peer_ipv6_mode != "global":
        if peer_ipv6_mode == "link-local-only":
            peer_addresses = tuple(address for address in peer_addresses if address.version != 6)
        peer_addresses = addresses({6: "fe80::2/64"}, (6,)) + peer_addresses
    location = RenderLocation(name="TRIAL01", kind="Site")
    render_data = RenderData(
        device=DeviceRenderData(
            identity=RenderDeviceIdentity(
                id="oob",
                name="oob",
                platform="Cumulus Linux",
                role="OOB-MLEAF",
                model="Cumulus VX",
                location=location,
            ),
            interfaces=(
                RenderInterface(
                    name="swp1",
                    type="1000BASE_T",
                    enabled=True,
                    addresses=local_addresses,
                    connected_interface=RenderConnectedInterface(
                        name="eth1",
                        addresses=peer_addresses,
                        device=RenderConnectedDevice(
                            name="server", role="OOB-Server", routing_asn="65000"
                        ),
                    ),
                ),
                # A discovered child must not make an addressed parent a breakout.
                RenderInterface(name="swp1s0", type="1000BASE_T", enabled=True),
                RenderInterface(
                    name="eth0", type="1000BASE_T", enabled=True, addresses=management_addresses
                ),
                # BGP still needs a 32-bit router ID; transport links can be IPv6-only.
                RenderInterface(
                    name="lo",
                    type="LOOPBACK",
                    enabled=True,
                    addresses=addresses({4: "192.0.2.1/32"}, (4,)),
                ),
            ),
            routing=RenderRoutingData(default_asn="65001"),
        ),
        location=LocationRenderData(
            location=location,
            address_space=RenderLocationAddressSpace(
                prefixes=(
                    RenderPrefix(prefix=ipaddress.ip_network("192.0.2.0/24"), role="Loopback"),
                )
            ),
        ),
    )
    renderer = Renderer(enable_plugins=False)
    renderer.environment.loader = ChoiceLoader(
        [FileSystemLoader(PLUGIN_TEMPLATE_ROOT), renderer.environment.loader]
    )
    common = "cumulus-linux/superpod-demo-common/include/"
    vrfs = yaml.safe_load(renderer.render(common + "vrf.j2", render_data))["vrf"]
    bgp = vrfs["default"]["router"]["bgp"]
    expected_neighbors = {
        {4: "10.120.0.0", 6: "fd00:6e76:636d:1::2"}[family]
        for family in set(local_families) & set(peer_families)
        if family != 6 or peer_ipv6_mode != "link-local-only"
    }
    neighbors = bgp.get("neighbor", {})
    assert set(neighbors) == expected_neighbors
    for neighbor in neighbors.values():
        assert neighbor["remote-as"] == 65000
        assert neighbor["type"] == "numbered"
    assert set(bgp.get("peer-group", {})) == {
        neighbor["peer-group"] for neighbor in neighbors.values()
    }
    for family in (4, 6):
        af = f"ipv{family}-unicast"
        assert (af in bgp["address-family"]) == (family in local_families)
        if family in local_families:
            assert bgp["address-family"][af]["state"] == "enabled"
    if "fd00:6e76:636d:1::2" in neighbors:
        group = bgp["peer-group"]["IPV6-MANAGEMENT"]["address-family"]
        assert group["ipv4-unicast"]["state"] == "disabled"
        assert group["ipv6-unicast"]["state"] == "enabled"

    routes = vrfs["mgmt"]["router"]["static"]
    assert set(routes) == {{4: "0.0.0.0/0", 6: "::/0"}[family] for family in local_families}
    for family in local_families:
        route = routes[{4: "0.0.0.0/0", 6: "::/0"}[family]]
        assert route["address-family"] == f"ipv{family}-unicast"
        assert route["via"] == {
            {4: "192.0.2.1", 6: "fd00:10::1"}[family]: {"type": f"ipv{family}-address"}
        }
    interfaces = yaml.safe_load(renderer.render(INTERFACE_TEMPLATE, render_data))["interface"]
    assert "breakout" not in interfaces["swp1"]["link"]
    for name, expected in (("swp1", local_addresses), ("eth0", management_addresses)):
        for family in (4, 6):
            key = f"ipv{family}"
            assert (key in interfaces[name]) == (family in local_families)
            if family in local_families:
                assert set(interfaces[name][key]["address"]) == {
                    str(address.address) for address in expected if address.version == family
                }

    router = yaml.safe_load(renderer.render(common + "router.j2", render_data))["router"]
    assert router["bgp"]["state"] == "enabled"
    assert router["bgp"]["autonomous-system"] == 65001
