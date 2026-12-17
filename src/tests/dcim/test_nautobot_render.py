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
"""Tests for the built-in provider's Render contract implementation."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, call

import pytest
from nv_config_manager_dcim import DCIMInvalidDataError, RenderDataRequirement
from nv_config_manager_dcim_nautobot_2x.client import NautobotException
from nv_config_manager_dcim_nautobot_2x.provider import NautobotDCIMClient
from nv_config_manager_dcim_nautobot_2x.render import (
    _bgp_instances,
    _bgp_peer,
    _overlay_data,
    _routing_asn_from_instances,
)

from nv_config_manager.dcim import IntendedConfigurationUpdate, RenderDataRequest
from nv_config_manager_workflows.activities.cable_validation.helpers import (
    _check_lldp_validity,
    _check_port_description_validity,
)
from nv_config_manager_workflows.clients.device.models import (
    DeviceNeighborData,
    InterfaceNeighborData,
)


def _client() -> NautobotDCIMClient:
    """Build a provider client without opening an HTTP session."""
    return NautobotDCIMClient("https://nautobot.example", "token")


def test_peer_asn_allows_a_single_instance_without_router_id():
    """A peer router ID is optional when its one BGP instance is unambiguous."""
    assert (
        _routing_asn_from_instances(
            [{"autonomous_system": {"asn": 65001}, "router_id": None}],
            "EXIT",
            "device 'example-wan-1'",
        )
        == "65001"
    )


def test_bgp_instance_allows_an_unset_router_id():
    """Native routing instances can exist before a router ID is assigned."""
    instances = _bgp_instances(
        [
            {
                "status": {"name": "Active"},
                "autonomous_system": {"asn": 65001},
                "router_id": None,
                "endpoints": [],
            }
        ],
        "example-switch",
    )

    assert instances[0].router_id_interface is None
    assert instances[0].peers == ()


def test_bgp_peer_requires_source_interface_for_nautobot_vrf_association():
    """The BGP plugin's source IP cannot supply the peer interface VRF."""
    with pytest.raises(
        DCIMInvalidDataError,
        match="BGP peer is missing required source_interface.*VRF association on source_ip",
    ):
        _bgp_peer(
            {
                "peer": {
                    "source_ip": {"address": "192.0.2.1/31"},
                    "source_interface": None,
                }
            },
            "example-switch",
        )


@pytest.mark.parametrize(
    ("description", "expected"),
    [("WAN neighbor", "WAN neighbor"), ("", "spine-1"), (None, "spine-1")],
)
def test_bgp_peer_uses_endpoint_description_with_device_name_fallback(description, expected):
    """Configured peer descriptions are optional and preserve the historical fallback."""
    peer = _bgp_peer(
        {
            "peer": {
                "description": description,
                "source_interface": {"name": "swp1", "ip_addresses": []},
                "routing_instance": {
                    "device": {"name": "spine-1", "role": {"name": "Spine"}},
                    "status": {"name": "Active"},
                    "autonomous_system": {"asn": 65001},
                },
            }
        },
        "leaf-1",
    )

    assert peer is not None
    assert peer.name == "spine-1"
    assert peer.description == expected


def test_overlay_inventory_is_scoped_to_device_vlans_and_vrfs():
    """Global Nautobot VXLAN results retain only records used by one device."""
    payload = {
        "overlay_assignments": [],
        "vxlans": [
            {
                "id": "vxlan-201",
                "vnid": 2001,
                "vni_type": "L2",
                "overlay": {"id": "overlay-201", "name": "Vlan201"},
                "vlan": {"id": "vlan-201", "vid": 201, "name": "Vlan201"},
            },
            {
                "id": "vxlan-301",
                "vnid": 3001,
                "vni_type": "L2",
                "overlay": {"id": "overlay-301", "name": "Vlan301"},
                "vlan": {"id": "vlan-301", "vid": 301, "name": "Vlan301"},
            },
            {
                "id": "vxlan-oob",
                "vnid": 2000,
                "vni_type": "L3",
                "overlay": {"id": "overlay-oob", "name": "OOB-L3"},
                "vrf": {"id": "vrf-oob", "name": "OOB"},
            },
            {
                "id": "vxlan-storage",
                "vnid": 3000,
                "vni_type": "L3",
                "overlay": {"id": "overlay-storage", "name": "STORAGE-L3"},
                "vrf": {"id": "vrf-storage", "name": "STORAGE"},
            },
        ],
    }
    device = {
        "vrfs": [{"id": "vrf-oob", "name": "OOB"}],
        "interfaces": [
            {
                "untagged_vlan": {"id": "vlan-201", "vid": 201, "name": "Vlan201"},
                "tagged_vlans": [],
                "vrf": {"id": "vrf-oob", "name": "OOB"},
            }
        ],
    }

    overlays = _overlay_data(payload, device, "example-switch")

    assert [entry.vlan.vid for entry in overlays.l2_vnis] == [201]
    assert [entry.vrf.name for entry in overlays.l3_vnis] == ["OOB"]


@pytest.mark.asyncio
async def test_get_render_data_loads_provider_owned_queries():
    """The provider owns both template data queries and location resolution."""
    client = _client()
    client.graphql_query = AsyncMock(
        side_effect=[
            {
                "data": {
                    "device": {
                        "id": "device-id",
                        "name": "leaf-1",
                        "platform": {"name": "Cumulus Linux"},
                        "role": {"name": "Leaf"},
                        "device_type": {"model": "SN5600"},
                        "tags": [],
                        "interfaces": [],
                        "bgp_routing_instances": [
                            {
                                "status": {"name": "Active"},
                                "autonomous_system": {"asn": 65000},
                                "router_id": {"interfaces": [{"name": "lo", "vrf": None}]},
                                "endpoints": [
                                    {
                                        "source_interface": {"vrf": {"name": "EXIT"}},
                                        "peer": {
                                            "source_interface": {
                                                "name": "swp1",
                                                "ip_addresses": [],
                                            },
                                            "routing_instance": {
                                                "device": {
                                                    "name": "spine-1",
                                                    "role": {"name": "Spine"},
                                                },
                                                "status": {"name": "Active"},
                                                "autonomous_system": {"asn": 65001},
                                            },
                                        },
                                    }
                                ],
                            }
                        ],
                        "config_context": {"backbone": {"schema_version": 1}},
                        "location": {
                            "name": "Rack 1",
                            "location_type": {"name": "Rack"},
                            "parent": {
                                "name": "Site A",
                                "location_type": {"name": "Site"},
                                "parent": None,
                            },
                        },
                    }
                }
            },
            {
                "data": {
                    "locations": [
                        {
                            "name": "Site A",
                            "location_type": {"name": "Site"},
                        }
                    ]
                }
            },
            {"data": {"custom_devices": [{"name": "leaf-1"}]}},
        ]
    )

    render_data = await client.get_render_data(
        RenderDataRequest(
            device_id="device-id",
            plugin_data_requirements={
                "custom_graphql": RenderDataRequirement(
                    parameters={"graphql_query": "query Custom { custom_devices { name } }"}
                ),
                "custom_context": RenderDataRequirement(
                    parameters={"config_context_keys": ["backbone"]}
                ),
            },
        )
    )

    assert render_data.device.identity.location.name == "Rack 1"
    assert render_data.location.location.name == "Site A"
    assert render_data.device.routing.bgp_instances[0].vrfs == ("EXIT", "default")
    assert render_data.plugin_data["custom_graphql"].data == {
        "data": {"custom_devices": [{"name": "leaf-1"}]}
    }
    assert render_data.plugin_data["custom_context"].data == {
        "config_context": {"backbone": {"schema_version": 1}}
    }
    first_call, second_call, third_call = client.graphql_query.await_args_list
    assert first_call.args[1] == {"id": "device-id", "id_str": "device-id"}
    assert second_call.args[1] == {"location": "Site A"}
    assert third_call.args[1] == {"id": "device-id", "hostname": "leaf-1"}


@pytest.mark.asyncio
async def test_get_render_data_rejects_missing_required_interface_type():
    """Provider errors name the device, object, and missing typed field."""
    client = _client()
    client.graphql_query = AsyncMock(
        side_effect=[
            {
                "data": {
                    "device": {
                        "id": "device-id",
                        "name": "leaf-1",
                        "platform": {"name": "Cumulus Linux"},
                        "role": {"name": "Leaf"},
                        "device_type": {"model": "SN5600"},
                        "tags": [],
                        "interfaces": [{"name": "swp1", "type": None, "enabled": True}],
                        "config_context": {},
                        "location": {
                            "name": "Site A",
                            "location_type": {"name": "Site"},
                            "parent": None,
                        },
                    }
                }
            },
            {
                "data": {
                    "locations": [
                        {
                            "name": "Site A",
                            "location_type": {"name": "Site"},
                        }
                    ]
                }
            },
        ]
    )

    with pytest.raises(
        DCIMInvalidDataError,
        match="Nautobot device 'leaf-1' interface 'swp1' is missing required field 'type'",
    ):
        await client.get_render_data(RenderDataRequest(device_id="device-id"))


def _cabled_interface(name: str, peer: dict) -> dict:
    """Return a leaf port cabled to ``peer``, a direct or module-bay connection."""
    return {
        "name": name,
        "type": "400gbase-x-qsfpdd",
        "enabled": True,
        "connected_interface": {"name": "swp1", "vrf": None, "ip_addresses": [], **peer},
    }


def _spine(device_id: str) -> dict:
    return {"id": device_id, "name": device_id, "role": {"name": "Spine"}, "tags": []}


def _render_payload(interfaces: list[dict]) -> dict:
    return {
        "data": {
            "device": {
                "id": "device-id",
                "name": "leaf-1",
                "platform": {"name": "Cumulus Linux"},
                "role": {"name": "Leaf"},
                "device_type": {"model": "SN5600"},
                "tags": [],
                "interfaces": interfaces,
                "config_context": {},
                "location": {
                    "name": "Site A",
                    "location_type": {"name": "Site"},
                    "parent": None,
                },
            }
        }
    }


_SITE_A = {"data": {"locations": [{"name": "Site A", "location_type": {"name": "Site"}}]}}


@pytest.mark.asyncio
async def test_get_render_data_reads_peer_contexts_once_per_device():
    """Every port to the same neighbor shares one context read, module bays included."""
    client = _client()
    client.graphql_query = AsyncMock(
        side_effect=[
            _render_payload(
                [
                    _cabled_interface("swp1", {"device": _spine("spine-1")}),
                    _cabled_interface("swp2", {"device": _spine("spine-1")}),
                    _cabled_interface(
                        "swp3",
                        {
                            "device": None,
                            "module": {"parent_module_bay": {"parent_device": _spine("spine-2")}},
                        },
                    ),
                ]
            ),
            {
                "data": {
                    "devices": [
                        {"id": "spine-1", "config_context": {"bgp": {"asn": 65101}}},
                        {"id": "spine-2", "config_context": {"bgp": {"asn": 65102}}},
                    ]
                }
            },
            _SITE_A,
        ]
    )

    render_data = await client.get_render_data(RenderDataRequest(device_id="device-id"))

    peers = [interface.connected_interface.device for interface in render_data.device.interfaces]
    assert [(peer.name, peer.routing_asn) for peer in peers] == [
        ("spine-1", "65101"),
        ("spine-1", "65101"),
        ("spine-2", "65102"),
    ]
    contexts_call = client.graphql_query.await_args_list[1]
    assert contexts_call.args[0].operation_name == "ListDeviceContexts"
    assert contexts_call.args[1] == {"ids": ["spine-1", "spine-2"]}


@pytest.mark.asyncio
async def test_get_render_data_rejects_a_peer_without_a_context():
    """A neighbor missing from the context read would render without its BGP data."""
    client = _client()
    client.graphql_query = AsyncMock(
        side_effect=[
            _render_payload([_cabled_interface("swp1", {"device": _spine("spine-1")})]),
            {"data": {"devices": []}},
        ]
    )

    with pytest.raises(
        DCIMInvalidDataError,
        match="no configuration context for 1 of 1 connected devices of device-id",
    ):
        await client.get_render_data(RenderDataRequest(device_id="device-id"))


@pytest.mark.asyncio
async def test_render_state_operations_map_to_normalized_models():
    """Provider-normalized state hides Nautobot query and REST details."""
    client = _client()
    client.graphql_query = AsyncMock(
        side_effect=[
            {
                "data": {
                    "config_manager_device": {
                        "render_enabled": True,
                        "is_aggregate_managed": False,
                    }
                }
            },
            {
                "data": {
                    "config_manager_devices": [
                        {"id": "device-1"},
                        {"id": "device-2"},
                    ]
                }
            },
            {"data": {"devices": []}},
        ]
    )

    status = await client.get_render_device_status("device-1")
    enabled_ids = await client.get_render_enabled_device_ids(False)
    assert status and status.render_enabled is True
    assert enabled_ids == ["device-1", "device-2"]
    assert client.graphql_query.await_args_list[1].args[1] == {"is_aggregate_managed": False}


@pytest.mark.asyncio
async def test_intended_configuration_writes_are_provider_owned():
    """Render code supplies intent, while the provider owns plugin REST paths."""
    client = _client()
    client.post = AsyncMock()
    client.patch = AsyncMock()
    update = IntendedConfigurationUpdate(
        device_id="device-id",
        config_store_instance="https://config-store/",
        path="startup.yaml",
        commit_id="commit-id",
        updated="2026-07-20T00:00:00+00:00",
        updated_by="user",
        commit_message="render",
        template_version="version",
    )

    await client.upsert_intended_configuration(update)
    await client.update_render_template_version("device-id", "next-version")

    client.post.assert_not_awaited()
    client.patch.assert_has_awaits(
        [
            call(
                "plugins/nv-config-manager/intendedconfig/device-id/",
                {
                    "config_store_instance": "https://config-store/",
                    "path": "startup.yaml",
                    "commit_id": "commit-id",
                    "updated": "2026-07-20T00:00:00+00:00",
                    "updated_by": "user",
                    "commit_message": "render",
                    "template_version": "version",
                },
            ),
            call(
                "plugins/nv-config-manager/intendedconfig/device-id/",
                {"template_version": "next-version"},
            ),
        ]
    )


@pytest.mark.asyncio
async def test_intended_configuration_creates_record_when_patch_returns_404() -> None:
    """First render falls back to POST when no intended-configuration record exists yet."""
    client = _client()
    client.patch = AsyncMock(
        side_effect=NautobotException(
            "Nautobot API error: PATCH plugins/nv-config-manager/intendedconfig/device-id/ "
            "returned 404: {'detail': 'Not found.'}",
            status_code=404,
        )
    )
    client.post = AsyncMock()
    update = IntendedConfigurationUpdate(
        device_id="device-id",
        config_store_instance="https://config-store/",
        path="startup.yaml",
        commit_id="commit-id",
        updated="2026-07-20T00:00:00+00:00",
        updated_by="user",
        commit_message="render",
        template_version="version",
    )

    await client.upsert_intended_configuration(update)

    client.patch.assert_awaited_once_with(
        "plugins/nv-config-manager/intendedconfig/device-id/",
        {
            "config_store_instance": "https://config-store/",
            "path": "startup.yaml",
            "commit_id": "commit-id",
            "updated": "2026-07-20T00:00:00+00:00",
            "updated_by": "user",
            "commit_message": "render",
            "template_version": "version",
        },
    )
    client.post.assert_awaited_once_with(
        "plugins/nv-config-manager/intendedconfig/",
        {
            "device_id": "device-id",
            "config_store_instance": "https://config-store/",
            "path": "startup.yaml",
            "commit_id": "commit-id",
            "updated": "2026-07-20T00:00:00+00:00",
            "updated_by": "user",
            "commit_message": "render",
            "template_version": "version",
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "duplicate_message",
    [
        "Intended Config Settings with this Device id already exists.",
        "intended config with this device already exists.",
    ],
)
async def test_intended_configuration_retries_patch_on_concurrent_create(
    duplicate_message: str,
) -> None:
    """If another render creates the record between 404 and POST, retry PATCH once.

    The duplicate is recognized by the device_id field, not Django's verbose-name wording.
    """
    client = _client()
    client.patch = AsyncMock(
        side_effect=[
            NautobotException(
                "Nautobot API error: PATCH plugins/nv-config-manager/intendedconfig/device-id/ "
                "returned 404: {'detail': 'Not found.'}",
                status_code=404,
            ),
            {},
        ]
    )
    client.post = AsyncMock(
        side_effect=NautobotException(
            "Nautobot API error: POST plugins/nv-config-manager/intendedconfig/ returned 400: "
            f"{{'device_id': ['{duplicate_message}']}}",
            status_code=400,
        )
    )
    update = IntendedConfigurationUpdate(
        device_id="device-id",
        config_store_instance="https://config-store/",
        path="startup.yaml",
        commit_id="commit-id",
        updated="2026-07-20T00:00:00+00:00",
        updated_by="user",
        commit_message="render",
        template_version="version",
    )

    await client.upsert_intended_configuration(update)

    expected_patch = {
        "config_store_instance": "https://config-store/",
        "path": "startup.yaml",
        "commit_id": "commit-id",
        "updated": "2026-07-20T00:00:00+00:00",
        "updated_by": "user",
        "commit_message": "render",
        "template_version": "version",
    }
    assert client.patch.await_args_list == [
        call("plugins/nv-config-manager/intendedconfig/device-id/", expected_patch),
        call("plugins/nv-config-manager/intendedconfig/device-id/", expected_patch),
    ]
    client.post.assert_awaited_once_with(
        "plugins/nv-config-manager/intendedconfig/",
        {"device_id": "device-id", **expected_patch},
    )


@pytest.mark.asyncio
async def test_intended_configuration_propagates_other_post_validation_error() -> None:
    """A POST 400 that is not the duplicate-device error surfaces without a PATCH retry."""
    client = _client()
    client.patch = AsyncMock(
        side_effect=NautobotException(
            "Nautobot API error: PATCH plugins/nv-config-manager/intendedconfig/device-id/ "
            "returned 404: {'detail': 'Not found.'}",
            status_code=404,
        )
    )
    client.post = AsyncMock(
        side_effect=NautobotException(
            "Nautobot API error: POST plugins/nv-config-manager/intendedconfig/ returned 400: "
            "{'config_store_instance': ['Enter a valid URL.']}",
            status_code=400,
        )
    )
    update = IntendedConfigurationUpdate(
        device_id="device-id",
        config_store_instance="not-a-url",
        path="startup.yaml",
        commit_id="commit-id",
        updated="2026-07-20T00:00:00+00:00",
        updated_by="user",
        commit_message="render",
        template_version="version",
    )

    with pytest.raises(NautobotException, match="Enter a valid URL"):
        await client.upsert_intended_configuration(update)

    client.patch.assert_awaited_once()
    client.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_intended_configuration_propagates_non_404_patch_error() -> None:
    """Non-404 PATCH failures surface immediately without falling back to POST."""
    client = _client()
    client.patch = AsyncMock(
        side_effect=NautobotException(
            "Nautobot API error: PATCH plugins/nv-config-manager/intendedconfig/device-id/ "
            "returned 500: Internal Server Error",
            status_code=500,
        )
    )
    client.post = AsyncMock()
    update = IntendedConfigurationUpdate(
        device_id="device-id",
        config_store_instance="https://config-store/",
        path="startup.yaml",
        commit_id="commit-id",
        updated="2026-07-20T00:00:00+00:00",
        updated_by="user",
        commit_message="render",
        template_version="version",
    )

    with pytest.raises(NautobotException, match="returned 500"):
        await client.upsert_intended_configuration(update)

    client.patch.assert_awaited_once_with(
        "plugins/nv-config-manager/intendedconfig/device-id/",
        {
            "config_store_instance": "https://config-store/",
            "path": "startup.yaml",
            "commit_id": "commit-id",
            "updated": "2026-07-20T00:00:00+00:00",
            "updated_by": "user",
            "commit_message": "render",
            "template_version": "version",
        },
    )
    client.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_intended_interface_neighbors_are_provider_owned():
    """Temporal activities receive normalized neighbor records, not GraphQL access."""
    client = _client()
    client.graphql_query = AsyncMock(
        return_value={
            "data": {
                "interfaces": [
                    {
                        "name": "swp1",
                        "tags": [],
                        "connected_interface": {
                            "name": "swp2",
                            "mac_address": "00:11:22:33:44:55",
                            "device": {
                                "name": "leaf-2",
                                "serial": "serial-2",
                                "position": 10,
                                "role": {"name": "Leaf"},
                                "rack": {"name": "rack-1"},
                            },
                        },
                    }
                ]
            }
        }
    )

    interfaces = await client.get_intended_interface_neighbors("device-id")

    assert len(interfaces) == 1
    assert interfaces[0].name == "swp1"
    assert interfaces[0].connected_interface_name == "swp2"
    assert interfaces[0].connected_device and interfaces[0].connected_device.name == "leaf-2"
    assert client.graphql_query.await_args.args[1] == {"device_id": "device-id"}


@pytest.mark.asyncio
async def test_intended_interface_neighbors_resolve_parent_bay_chassis() -> None:
    """A line card installed in a chassis DeviceBay keeps its own identity and role,
    with the chassis surfaced separately as a hyper-reach port-description alias.
    """
    client = _client()
    client.graphql_query = AsyncMock(
        return_value={
            "data": {
                "interfaces": [
                    {
                        "name": "swp1",
                        "tags": [],
                        "connected_interface": {
                            "name": "C1/1/L1",
                            "mac_address": "00:11:22:33:44:55",
                            "device": {
                                "name": "chassis-01-C11U11-pcie1",
                                "serial": "linecard-serial",
                                "position": None,
                                "role": None,
                                "rack": None,
                                "parent_bay": {
                                    "device": {
                                        "name": "chassis-01-C11U11",
                                        "serial": "chassis-serial",
                                        "position": 11,
                                        "role": {"name": "GPU"},
                                        "rack": {"name": "rack-1"},
                                    }
                                },
                            },
                        },
                    }
                ]
            }
        }
    )

    interfaces = await client.get_intended_interface_neighbors("device-id")

    assert len(interfaces) == 1
    connected_device = interfaces[0].connected_device
    assert connected_device is not None
    assert connected_device.name == "chassis-01-C11U11-pcie1"
    assert connected_device.serial == "linecard-serial"
    assert connected_device.role is None
    assert connected_device.rack is None
    assert connected_device.position is None
    assert connected_device.chassis_name == "chassis-01-C11U11"


@pytest.mark.asyncio
async def test_air_hyperreach_fixture_requires_parent_chassis_for_validation() -> None:
    """The actual AIR fixture must pass through chassis resolution, never the fallback."""
    fixture = (
        Path(__file__).resolve().parents[3]
        / "development/mock_topology/context/air_superpod/devices/su02-hyperreach-host.json"
    )
    host = json.loads(fixture.read_text())["data"]["device"]
    lane = next(interface for interface in host["interfaces"] if interface["name"] == "eth1")
    advertised = host["_air"]["lldp"]["eth1"]
    client = _client()
    client.graphql_query = AsyncMock(
        return_value={
            "data": {
                "interfaces": [
                    {
                        "name": "swp2",
                        "tags": [],
                        "connected_interface": {
                            "name": lane["name"],
                            "label": lane["label"],
                            "device": host,
                        },
                    }
                ]
            }
        }
    )
    interface = (await client.get_intended_interface_neighbors("cin-leaf-id"))[0]
    device = interface.connected_device
    assert device is not None
    assert device.chassis_name == "su02-hyperreach-chassis"
    assert device.name == "su02-hyperreach-host"
    assert interface.connected_interface_mac is None
    intended = InterfaceNeighborData(
        name=interface.connected_interface_name,
        label=interface.connected_interface_label,
        device_name=device.name,
        chassis_name=device.chassis_name,
    )
    actual = DeviceNeighborData(
        neighbors={
            "swp2": InterfaceNeighborData(
                name=advertised["name"],
                device_name=host["name"],
                port_description=advertised["port_description"],
            )
        }
    )
    assert not _check_lldp_validity("swp2", intended, actual)
    assert _check_port_description_validity("swp2", intended, actual)
    assert not _check_port_description_validity(
        "swp2", intended.model_copy(update={"chassis_name": None}), actual
    )
