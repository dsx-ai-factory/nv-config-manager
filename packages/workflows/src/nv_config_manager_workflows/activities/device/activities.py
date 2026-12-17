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
"""Provider-neutral network device activities."""

from contextlib import closing

import netaddr
from nv_config_manager_dcim.errors import DCIMError
from temporalio import activity
from temporalio.exceptions import ApplicationError

from nv_config_manager_workflows.activities.device.helpers import _has_neighbor_data
from nv_config_manager_workflows.activities.device.models import (
    DeviceArpTable,
    DeviceMacTable,
    DeviceNeighborData,
    InterfaceNeighborData,
    NetworkDeviceData,
    SwitchPortNeighborActivityInput,
    ValidateHostnameActivityOutput,
)
from nv_config_manager_workflows.activity_outcomes import ActivityDependency, activity_dependency
from nv_config_manager_workflows.runtime import get_dcim_client, get_device_connection


@activity.defn
@activity_dependency(ActivityDependency.DCIM)
async def get_device_intended_neighbors(
    activity_input: NetworkDeviceData,
) -> DeviceNeighborData:
    """Get intended interface connections through the selected DCIM provider."""
    try:
        client = get_dcim_client()
        async with client:
            interfaces = await client.get_intended_interface_neighbors(activity_input.id)
    except DCIMError as error:
        raise ApplicationError(str(error), non_retryable=True) from error

    return DeviceNeighborData(
        neighbors={
            interface.name: InterfaceNeighborData(
                name=interface.connected_interface_name,
                label=interface.connected_interface_label,
                macs=(
                    [str(netaddr.EUI(interface.connected_interface_mac))]
                    if interface.connected_interface_mac
                    else []
                ),
                device_name=device.name,
                device_serial=device.serial,
                device_role=(device.role.lower().replace(" ", "-") if device.role else None),
                device_rack=device.rack,
                device_position=device.position,
                chassis_name=device.chassis_name,
            )
            for interface in interfaces
            if (device := interface.connected_device)
        },
        ignore=[
            interface.name
            for interface in interfaces
            if "cable-validation-ignore" in interface.tags
        ],
        link_state_only=[
            interface.name
            for interface in interfaces
            if "cable-validation-link-state-only" in interface.tags
        ],
    )


@activity.defn
@activity_dependency(ActivityDependency.DEVICE)
def get_device_actual_neighbors(
    device_data: NetworkDeviceData,
) -> DeviceNeighborData:
    """Get current connections from a device, excluding empty neighbor entries."""
    with closing(get_device_connection(device_data)) as connection:
        result = connection.get_interface_connections()
    neighbors = {
        name: value for name, value in result.neighbors.items() if _has_neighbor_data(value)
    }
    return DeviceNeighborData(
        neighbors=neighbors,
        link_states=result.link_states,
        ts_info=result.ts_info,
        ignore=result.ignore,
        link_state_only=result.link_state_only,
    )


@activity.defn
@activity_dependency(ActivityDependency.DEVICE)
def get_device_mac_table(device_data: NetworkDeviceData) -> DeviceMacTable:
    """Get the MAC entries from a device FDB."""
    with closing(get_device_connection(device_data)) as connection:
        return connection.get_mac_table()


@activity.defn
@activity_dependency(ActivityDependency.DEVICE)
def get_device_arp_table(device_data: NetworkDeviceData) -> DeviceArpTable:
    """Get the ARP entries from a device."""
    with closing(get_device_connection(device_data)) as connection:
        return connection.get_arp_table()


@activity.defn
@activity_dependency(ActivityDependency.DEVICE)
def validate_hostname(device_data: NetworkDeviceData) -> ValidateHostnameActivityOutput:
    """Get the hostname from a device and verify it against the DCIM record."""
    with closing(get_device_connection(device_data)) as connection:
        hostname = connection.get_hostname()
    if hostname.lower() != device_data.name.lower():
        raise ApplicationError(
            f"Hostname on {device_data.primary_ip4 or device_data.primary_ip6} "
            f"({hostname}) does not match the DCIM record ({device_data.name}).",
            non_retryable=True,
        )
    return ValidateHostnameActivityOutput(hostname=hostname)


@activity.defn
@activity_dependency(ActivityDependency.DEVICE)
def load_neighbor_data_by_switch_port(
    activity_input: SwitchPortNeighborActivityInput,
) -> InterfaceNeighborData | None:
    """Load neighbor data by switch port."""
    with closing(get_device_connection(activity_input.device_data)) as connection:
        return connection.get_lldp_data(activity_input.interface)
