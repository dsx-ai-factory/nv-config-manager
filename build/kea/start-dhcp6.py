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
"""Bind the Kea6 bootstrap listener to this pod's IPv6 address before starting."""

import ipaddress
import json
import os
from configparser import ConfigParser
from pathlib import Path


def prepare_listener(
    path: Path,
    ini: ConfigParser,
    pod_ips: str,
    address_file: Path = Path("/proc/net/if_inet6"),
) -> None:
    """Use the configured interface for bootstrap and optional pod unicast."""
    config = json.loads(path.read_text())
    interface = ini.get("dhcp.kea", "interface", fallback="eth0")
    if pod_ips:
        addresses = [ipaddress.ip_address(value.strip()) for value in pod_ips.split(",")]
        ipv6 = next((address for address in addresses if address.version == 6), None)
        if ipv6 is None:
            raise RuntimeError("Kea DHCPv6 requires an IPv6 pod address")
        # Downward API podIPs has no interface mapping. Never assume a pod
        # address belongs to an operator-selected secondary interface.
        try:
            owned = any(
                fields[-1] == interface and ipaddress.IPv6Address(int(fields[0], 16)) == ipv6
                for line in address_file.read_text().splitlines()
                if len(fields := line.split()) == 6
            )
        except OSError as exc:
            raise RuntimeError(
                "Cannot verify DHCPv6 interface ownership from /proc/net/if_inet6"
            ) from exc
        if not owned:
            raise RuntimeError(
                f"DHCPv6 pod address {ipv6} is not assigned to configured interface {interface}"
            )
        interface = f"{interface}/{ipv6}"
    config["Dhcp6"]["interfaces-config"]["interfaces"] = [interface]
    path.write_text(json.dumps(config))


def main() -> None:
    ini = ConfigParser(interpolation=None, delimiters=("=",))
    ini.read(os.environ.get("NV_CONFIG_MANAGER_INI", "/etc/vault/nv-config-manager.ini"))
    prepare_listener(
        Path("/etc/kea/kea-dhcp6.conf"), ini, os.environ.get("NV_CONFIG_MANAGER_POD_IPS", "")
    )
    os.execv("/usr/sbin/kea-dhcp6", ["kea-dhcp6", "-c", "/etc/kea/kea-dhcp6.conf"])


if __name__ == "__main__":
    main()
