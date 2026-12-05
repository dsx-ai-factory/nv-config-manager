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
from pathlib import Path

pod_ips = os.environ.get("NV_CONFIG_MANAGER_POD_IPS", "")
if pod_ips:
    addresses = [ipaddress.ip_address(value.strip()) for value in pod_ips.split(",")]
    ipv6 = next((address for address in addresses if address.version == 6), None)
    if ipv6 is None:
        raise RuntimeError("Kea DHCPv6 requires an IPv6 pod address")
    path = Path("/etc/kea/kea-dhcp6.conf")
    config = json.loads(path.read_text())
    config["Dhcp6"]["interfaces-config"]["interfaces"] = [f"eth0/{ipv6}"]
    path.write_text(json.dumps(config))
os.execv("/usr/sbin/kea-dhcp6", ["kea-dhcp6", "-c", "/etc/kea/kea-dhcp6.conf"])
