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
"""Exercise INI-driven Kea process startup without starting daemons."""

import json
import runpy
from configparser import ConfigParser
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("enabled", [False, True])
def test_supervisor_and_control_agent_use_same_ini_switch(tmp_path: Path, enabled: bool) -> None:
    module = runpy.run_path(str(ROOT / "build/kea/start-supervisor.py"))
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"dhcp6_enabled": str(enabled)}})
    supervisor = tmp_path / "dhcp6.conf"
    supervisor.write_text("[program:kea-dhcp6]\nautostart=false\ncommand=kea-dhcp6\n")
    control = tmp_path / "control.json"
    control.write_text(json.dumps({"Control-agent": {"control-sockets": {"dhcp4": {}}}}))
    module["prepare_runtime"](ini, supervisor, control)
    parsed = ConfigParser()
    parsed.read(supervisor)
    assert parsed.getboolean("program:kea-dhcp6", "autostart") is enabled
    assert (
        "dhcp6" in json.loads(control.read_text())["Control-agent"]["control-sockets"]
    ) is enabled
    # Repeat in the opposite direction to catch stale rendered startup state.
    ini.set("dhcp.kea", "dhcp6_enabled", str(not enabled))
    module["prepare_runtime"](ini, supervisor, control)
    assert (
        "dhcp6" in json.loads(control.read_text())["Control-agent"]["control-sockets"]
    ) is not enabled


def test_explicit_missing_ini_cannot_silently_disable_dhcp6(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NV_CONFIG_MANAGER_INI", str(tmp_path / "missing.ini"))
    monkeypatch.setattr("sys.argv", ["start-supervisor.py"])
    execv = Mock()
    monkeypatch.setattr("os.execv", execv)
    with pytest.raises(FileNotFoundError):
        runpy.run_path(str(ROOT / "build/kea/start-supervisor.py"), run_name="__main__")
    execv.assert_not_called()


def test_ini_enablement_rejects_invalid_boolean(tmp_path: Path) -> None:
    module = runpy.run_path(str(ROOT / "build/kea/start-supervisor.py"))
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"dhcp6_enabled": "not-a-boolean"}})
    with pytest.raises(ValueError, match="Not a boolean"):
        module["prepare_runtime"](ini, tmp_path / "supervisor.conf", tmp_path / "control.json")


@pytest.mark.parametrize("family", [4, 6])
def test_family_role_starts_only_its_kea_server_and_control_socket(
    tmp_path: Path, family: int
) -> None:
    module = runpy.run_path(str(ROOT / "build/kea/start-supervisor.py"))
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"dhcp6_enabled": "true"}})
    paths = {v: tmp_path / f"dhcp{v}.conf" for v in (4, 6)}
    for v, path in paths.items():
        path.write_text(f"[program:kea-dhcp{v}]\nautostart=true\ncommand=kea-dhcp{v}\n")
    control = tmp_path / "control.json"
    control.write_text(
        json.dumps({"Control-agent": {"control-sockets": {"dhcp4": {}, "dhcp6": {}}}})
    )
    module["prepare_runtime"](ini, paths[6], control, family, paths[4])
    for v, path in paths.items():
        parsed = ConfigParser()
        parsed.read(path)
        assert parsed.getboolean(f"program:kea-dhcp{v}", "autostart") is (v == family)
    assert set(json.loads(control.read_text())["Control-agent"]["control-sockets"]) == {
        f"dhcp{family}"
    }


@pytest.mark.parametrize("interface", ["eth0", "net1"])
@pytest.mark.parametrize("pod_ips", ["", "10.244.0.2,fd00::2"])
def test_dhcp6_bootstrap_listener_uses_ini_interface(
    tmp_path: Path, interface: str, pod_ips: str
) -> None:
    module = runpy.run_path(str(ROOT / "build/kea/start-dhcp6.py"))
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"interface": interface}})
    config_path = tmp_path / "kea6.json"
    config_path.write_text(json.dumps({"Dhcp6": {"interfaces-config": {"interfaces": ["eth0"]}}}))
    addresses = tmp_path / "if_inet6"
    addresses.write_text(f"fd000000000000000000000000000002 02 40 00 80 {interface}\n")
    module["prepare_listener"](config_path, ini, pod_ips, addresses)
    expected = f"{interface}/fd00::2" if pod_ips else interface
    assert json.loads(config_path.read_text())["Dhcp6"]["interfaces-config"]["interfaces"] == [
        expected
    ]


@pytest.mark.parametrize("contents", ["", "fd000000000000000000000000000002 02 40 00 80 eth0\n"])
def test_dhcp6_rejects_pod_address_not_owned_by_interface(tmp_path: Path, contents: str) -> None:
    module = runpy.run_path(str(ROOT / "build/kea/start-dhcp6.py"))
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"interface": "net1"}})
    config_path = tmp_path / "kea6.json"
    original = json.dumps({"Dhcp6": {"interfaces-config": {"interfaces": ["eth0"]}}})
    config_path.write_text(original)
    addresses = tmp_path / "if_inet6"
    addresses.write_text(contents)
    with pytest.raises(RuntimeError, match="not assigned to configured interface net1"):
        module["prepare_listener"](config_path, ini, "fd00::2", addresses)
    assert config_path.read_text() == original


def test_dhcp4_bootstrap_listener_uses_ini_interface(tmp_path: Path) -> None:
    module = runpy.run_path(str(ROOT / "build/kea/start-supervisor.py"))
    ini = ConfigParser()
    ini.read_dict({"dhcp.kea": {"interface": "net1"}})
    config_path = tmp_path / "kea4.json"
    config_path.write_text(json.dumps({"Dhcp4": {"interfaces-config": {"interfaces": ["eth0"]}}}))
    module["prepare_interface"](ini, config_path)
    assert json.loads(config_path.read_text())["Dhcp4"]["interfaces-config"]["interfaces"] == [
        "net1"
    ]
