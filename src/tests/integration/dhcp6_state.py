# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
"""Read target DHCPv6 intent without returning credentials or DHCP options."""

from __future__ import annotations

import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

PREFIX = "NVCM_DHCP6_STATE:"
SERVICE_ACCOUNT_NAMESPACE = Path("/var/run/secrets/kubernetes.io/serviceaccount/namespace")
PROBE = """
import asyncio
import json
from nv_config_manager.common.config.loader import load_config
from nv_config_manager.dcim.registry import dcim_client_session
from nv_config_manager.dhcp.kea_dhcp_confgen import generate_config
from tests.integration.dhcp6_state import PREFIX, contract_config

async def inspect() -> dict[str, object]:
    enabled = load_config().getboolean('dhcp.kea', 'dhcp6_enabled')
    if not enabled:
        return {'enabled': False, 'desired': None}
    async with dcim_client_session() as client:
        desired = await generate_config(client, version=6)
    return {'enabled': True, 'desired': contract_config(desired['Dhcp6'])}

print(PREFIX + json.dumps(asyncio.run(inspect())))
"""


def _reservations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records = []
    for item in items:
        record: dict[str, Any] = {
            key: str(item[key]).lower()
            for key in ("duid", "hw-address", "client-id", "circuit-id", "flex-id")
            if key in item
        }
        record["ip-addresses"] = sorted(
            str(ipaddress.IPv6Address(value)) for value in item.get("ip-addresses", [])
        )
        record["prefixes"] = sorted(
            str(ipaddress.IPv6Network(value)) for value in item.get("prefixes", [])
        )
        records.append(record)
    return sorted(records, key=lambda record: json.dumps(record, sort_keys=True))


def _pool(value: str) -> str:
    value = value.replace(" ", "")
    if "-" in value:
        return "-".join(str(ipaddress.IPv6Address(part)) for part in value.split("-"))
    network = ipaddress.IPv6Network(value)
    return f"{network.network_address}-{network.broadcast_address}"


def contract_config(config: dict[str, Any]) -> dict[str, Any]:
    """Compare address intent while ignoring assigned IDs and server defaults."""
    subnets = [
        {
            "subnet": str(ipaddress.IPv6Network(subnet["subnet"])),
            "pools": sorted(_pool(pool["pool"]) for pool in subnet.get("pools", [])),
            "reservations": _reservations(subnet.get("reservations", [])),
        }
        for subnet in config.get("subnet6", [])
    ]
    return {
        "subnet6": sorted(subnets, key=lambda subnet: subnet["subnet"]),
        "reservations": _reservations(config.get("reservations", [])),
    }


def _run(command: list[str], *, env: dict[str, str] | None = None, timeout: int = 90) -> str:
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Could not inspect the target DHCPv6 configuration") from None
    if result.returncode:
        raise RuntimeError("Could not inspect the target DHCPv6 configuration")
    return result.stdout


def read_state(namespace: str) -> dict[str, Any]:
    """Inspect the mounted target INI/DCIM, locally in a pod or through exec."""
    env = os.environ.copy()
    ini = env.get("NV_CONFIG_MANAGER_INI")
    if env.get("KUBERNETES_SERVICE_HOST") and ini and Path(ini).is_file():
        if (
            SERVICE_ACCOUNT_NAMESPACE.is_file()
            and SERVICE_ACCOUNT_NAMESPACE.read_text().strip() != namespace
        ):
            raise RuntimeError("The local pod does not belong to the requested namespace")
        env["PYTHONPATH"] = (
            str(Path(__file__).resolve().parents[2]) + os.pathsep + env.get("PYTHONPATH", "")
        )
        command = [sys.executable, "-c", PROBE]
    else:
        lookup = _run(
            [
                "kubectl",
                "get",
                "deployments",
                "-n",
                namespace,
                "-l",
                "app.kubernetes.io/name=nv-config-manager,app.kubernetes.io/component=network-ztp",
                "-o",
                "json",
            ],
            timeout=30,
        )
        try:
            deployments = json.loads(lookup)["items"]
        except (ValueError, KeyError, TypeError):
            raise RuntimeError("Invalid target ZTP deployment response") from None
        if len(deployments) != 1:
            raise RuntimeError("Expected one target ZTP deployment in the namespace")
        name = deployments[0]["metadata"]["name"]
        command = [
            "kubectl",
            "exec",
            "-n",
            namespace,
            f"deployment/{name}",
            "-c",
            "sftp",
            "--",
            "python",
            "-c",
            "import sys\nsys.path.insert(0, '/code/nv-config-manager/src')\n" + PROBE,
        ]
    # Captured diagnostic output may include provider errors. Never echo it.
    output = _run(command, env=env)
    lines = [line[len(PREFIX) :] for line in output.splitlines() if line.startswith(PREFIX)]
    if len(lines) != 1:
        raise RuntimeError("Target DHCPv6 state response is missing or ambiguous")
    try:
        state = json.loads(lines[0])
    except ValueError:
        raise RuntimeError("Invalid target DHCPv6 state JSON") from None
    if (
        not isinstance(state, dict)
        or type(state.get("enabled")) is not bool
        or (state["enabled"] and not isinstance(state.get("desired"), dict))
        or (not state["enabled"] and state.get("desired") is not None)
    ):
        raise RuntimeError("Target DHCPv6 state response is invalid")
    return state
