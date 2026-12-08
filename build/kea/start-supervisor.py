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
"""Configure Kea process startup and control sockets from the mounted INI."""

import argparse
import json
import os
from configparser import ConfigParser
from pathlib import Path


def prepare_runtime(
    ini: ConfigParser,
    supervisor_path: Path,
    control_path: Path,
    ip_version: int | None = None,
    dhcp4_supervisor_path: Path | None = None,
) -> None:
    """Use one INI setting for both the Kea6 process and its control endpoint."""
    enabled = ini.getboolean("dhcp.kea", "dhcp6_enabled", fallback=False) and ip_version != 4
    if ip_version == 6 and not enabled:
        raise ValueError("The IPv6 serving role requires dhcp6_enabled in the INI")
    enabled4 = ip_version != 6
    supervisor = ConfigParser(interpolation=None)
    with supervisor_path.open() as stream:
        supervisor.read_file(stream)
    supervisor.set("program:kea-dhcp6", "autostart", str(enabled).lower())
    with supervisor_path.open("w") as stream:
        supervisor.write(stream)
    config = json.loads(control_path.read_text())
    sockets = config["Control-agent"]["control-sockets"]
    if enabled4:
        sockets["dhcp4"] = {"socket-type": "unix", "socket-name": "/var/run/kea/control_socket_4"}
    else:
        sockets.pop("dhcp4", None)
    if dhcp4_supervisor_path is not None:
        supervisor4 = ConfigParser(interpolation=None)
        supervisor4.read(dhcp4_supervisor_path)
        supervisor4.set("program:kea-dhcp4", "autostart", str(enabled4).lower())
        with dhcp4_supervisor_path.open("w") as stream:
            supervisor4.write(stream)
    if enabled:
        sockets["dhcp6"] = {"socket-type": "unix", "socket-name": "/var/run/kea/control_socket_6"}
    else:
        sockets.pop("dhcp6", None)
    control_path.write_text(json.dumps(config))


def prepare_interface(ini: ConfigParser, config_path: Path) -> None:
    """Keep the IPv4 bootstrap listener aligned with the generated INI config."""
    config = json.loads(config_path.read_text())
    config["Dhcp4"]["interfaces-config"]["interfaces"] = [
        ini.get("dhcp.kea", "interface", fallback="eth0")
    ]
    config_path.write_text(json.dumps(config))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--ip-version",
        type=int,
        choices=(4, 6),
        default=None,
        help="Run one serving family; omitted preserves legacy startup",
    )
    args = parser.parse_args()
    ini = ConfigParser(interpolation=None, delimiters=("=",))
    path = Path(os.environ.get("NV_CONFIG_MANAGER_INI", "/etc/vault/nv-config-manager.ini"))
    if "NV_CONFIG_MANAGER_INI" in os.environ or path.exists():
        with path.open() as stream:
            ini.read_file(stream)
    prepare_runtime(
        ini,
        Path("/etc/supervisor/conf.d/kea-dhcp6.conf"),
        Path("/etc/kea/kea-ctrl-agent.conf"),
        args.ip_version,
        Path("/etc/supervisor/conf.d/kea-dhcp4.conf"),
    )
    if args.ip_version != 6:
        prepare_interface(ini, Path("/etc/kea/kea-dhcp4.conf"))
    os.execv("/usr/bin/supervisord", ["supervisord", "-c", "/etc/supervisor/supervisord.conf"])


if __name__ == "__main__":
    main()
