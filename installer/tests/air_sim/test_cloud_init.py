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
"""Tests for DSX Air simulation cloud-init generation."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from nv_config_manager_installer.air_sim.cloud_init import generate_server_cloud_init

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("operation", ["install", "upgrade"])
@pytest.mark.parametrize("failures", [0, 1, 99])
@pytest.mark.parametrize("failure_stage", ["update", "transaction"])
def test_apt_transactions_refresh_metadata_and_retry_with_a_bound(
    tmp_path, operation, failures, failure_stage
):
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:00:00:01",
        oob_ssh_password="test-password",
        internal_ip="10.100.1.2/25",
        site_name="TRIAL01",
        oob_gateway=None,
        local_config_manager_repo=True,
    )
    files = {f["path"]: f for f in yaml.safe_load(user_data)["write_files"]}
    script = files["/opt/nvcm-setup.sh"]["content"]
    helpers = script[
        script.index("apt_update()") : script.index('echo ">>> Updating system packages..."')
    ]
    log = tmp_path / "apt.log"
    stub = """
set -eu
APT_OPTS=''
_apt_test_calls=0
wait_for_apt() { return 0; }
sleep() { return 0; }
apt-get() {
    case " $* " in
        *" update "*)
            printf 'update\\n' >> "$NVCM_TEST_APT_LOG"
            if [ "$NVCM_TEST_APT_STAGE" = update ]; then
                _apt_test_calls=$((_apt_test_calls + 1))
                [ "$_apt_test_calls" -gt "$NVCM_TEST_APT_FAILURES" ] || return 100
            fi
            return 0 ;;
    esac
    printf 'transaction\\n' >> "$NVCM_TEST_APT_LOG"
    if [ "$NVCM_TEST_APT_STAGE" = transaction ]; then
        _apt_test_calls=$((_apt_test_calls + 1))
        [ "$_apt_test_calls" -gt "$NVCM_TEST_APT_FAILURES" ] || return 100
    fi
    return 0
}
"""
    command = "apt_install demo-package" if operation == "install" else "apt_upgrade"
    result = subprocess.run(
        ["bash", "-c", stub + helpers + command],
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "NVCM_TEST_APT_LOG": str(log),
            "NVCM_TEST_APT_FAILURES": str(failures),
            "NVCM_TEST_APT_STAGE": failure_stage,
        },
    )
    assert (result.returncode == 0) is (failures < 3), result.stderr
    expected = ["update", "transaction"] * min(failures + 1, 3)
    if failure_stage == "update":
        expected = ["update"] * min(failures, 3)
        if failures < 3:
            expected += ["update", "transaction"]
    assert log.read_text().splitlines() == expected
    assert "apt_update" not in script[script.index('echo ">>> Updating system packages..."') :]


def test_generated_minimal_server_cloud_init_matches_golden_output() -> None:
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:00:00:01",
        oob_ssh_password="test-oob-password",
        internal_ip="10.100.1.2/25",
        site_name="SPO01",
        oob_gateway="10.100.1.1",
    )

    assert user_data == (FIXTURES_DIR / "minimal_server_cloud_init.yaml").read_text()


def test_git_token_is_not_persisted_in_setup_script() -> None:
    token = "ghp_private_token"
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:00:00:01",
        oob_ssh_password="test-oob-password",
        internal_ip="10.100.1.2/25",
        site_name="SPO01",
        oob_gateway="10.100.1.1",
        config_manager_repo="https://github.com/dsx-ai-factory/nv-config-manager.git",
        config_manager_ref="main",
        git_token=token,
    )

    cloud_config = yaml.safe_load(user_data.removeprefix("#cloud-config\n"))
    write_files = {entry["path"]: entry for entry in cloud_config["write_files"]}
    setup_script = write_files["/opt/nvcm-setup.sh"]
    git_token_file = write_files["/opt/nvcm-git-token"]

    assert "uv run --python 3.13" in setup_script["content"]
    assert setup_script["permissions"] == "0700"
    assert setup_script["owner"] == "root:root"
    assert token not in setup_script["content"]
    assert "credential.helper" in setup_script["content"]
    assert "https://x-access-token:" not in setup_script["content"]
    assert git_token_file["permissions"] == "0600"
    assert git_token_file["owner"] == "root:root"
    assert git_token_file["content"] == token


def test_local_repository_mode_prepares_directory_without_cloning() -> None:
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:00:00:01",
        oob_ssh_password="test-oob-password",
        internal_ip="10.100.1.2/25",
        site_name="SPO01",
        oob_gateway="10.100.1.1",
        local_config_manager_repo=True,
    )

    cloud_config = yaml.safe_load(user_data.removeprefix("#cloud-config\n"))
    write_files = {entry["path"]: entry for entry in cloud_config["write_files"]}
    setup_script = write_files["/opt/nvcm-setup.sh"]["content"]

    assert "git clone" not in setup_script
    assert "install -d -o nvcm -g nvcm /home/nvcm/nv-config-manager" in setup_script


def test_dual_stack_bootstrap_configures_kind_pool_and_host_ipv6():
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:01:00:01",
        oob_ssh_password="test-password",
        internal_ip="10.100.1.2/25",
        site_name="IPV6",
        oob_gateway=None,
        local_config_manager_repo=True,
        ipv6_enabled=True,
    )
    files = {f["path"]: f for f in yaml.safe_load(user_data)["write_files"]}
    kind = yaml.safe_load(files["/opt/kind-config.yaml"]["content"])
    assert kind["networking"]["ipFamily"] == "dual"
    script = files["/opt/nvcm-setup.sh"]["content"]
    assert 'ip -4 addr flush dev "$INT_IFACE"' in script
    assert 'ip addr flush dev "$INT_IFACE"' not in script
    assert "docker network create --driver bridge --ipv6" in script
    assert "fd00:6e76:636d:18::ff00/120" in script
    assert 'ip -6 route replace fd00:6e76:636d::/48 via "$kind_ipv6_gateway"' in script
    assert "neighbor fd00:6e76:636d:1::1 activate" in script
    assert "redistribute kernel route-map RM-EXPORT-V6" in script
    assert "match ipv6 address prefix-list PL-METALLB-V6" in script
    assert "__IPV6_" not in script
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    netplan = yaml.safe_load(files["/etc/netplan/99-air-config.yaml"]["content"])
    assert "fd00:6e76:636d:1::2/64" in netplan["network"]["ethernets"]["eth1-internal"]["addresses"]


@pytest.mark.parametrize("gateway", ["fd00:6e76:636d:18::1", "fd00:6e76:636d:18::fe", None])
@pytest.mark.skipif(shutil.which("jq") is None, reason="routing parser coverage requires jq")
def test_ipv6_return_routes_use_docker_ipam_gateway(tmp_path: Path, gateway: str | None) -> None:
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:01:00:01",
        oob_ssh_password="test-password",
        internal_ip="10.100.1.2/25",
        site_name="IPV6",
        oob_gateway=None,
        local_config_manager_repo=True,
        ipv6_enabled=True,
    )
    files = {f["path"]: f for f in yaml.safe_load(user_data)["write_files"]}
    script = files["/opt/nvcm-setup.sh"]["content"]
    start = script.index("ip -6 route replace fd00:6e76:636d:18::ff00/120")
    routing = script[start : script.index("cat > /etc/frr/frr.conf", start)]
    ipam = tmp_path / "ipam.json"
    ipam.write_text(
        json.dumps(
            [
                {
                    "IPAM": {
                        "Config": [
                            {"Subnet": "172.18.0.0/16", "Gateway": "172.18.0.1"},
                            {"Subnet": "fd00:6e76:636d:18::/64", "Gateway": gateway},
                        ]
                    }
                }
            ]
        )
    )
    log = tmp_path / "routes.txt"
    stub = """
BRIDGE_ID=test-bridge
ip() { return 0; }
kind() { printf '%s\\n' node-one node-two; }
docker() {
    if [ "$1" = network ]; then
        cat "$TEST_DOCKER_IPAM"
    else
        printf '%s\\n' "$*" >> "$TEST_ROUTE_LOG"
    fi
}
"""
    result = subprocess.run(
        ["bash", "-c", "set -eu; " + stub + routing],
        env={**os.environ, "TEST_DOCKER_IPAM": str(ipam), "TEST_ROUTE_LOG": str(log)},
        text=True,
        capture_output=True,
    )
    if gateway is None:
        assert result.returncode != 0
        assert "Cannot determine the kind network IPv6 gateway" in result.stderr
        assert not log.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert log.read_text().splitlines() == [
            f"exec {node} ip -6 route replace fd00:6e76:636d::/48 via {gateway}"
            for node in ("node-one", "node-two")
        ]


@pytest.mark.parametrize(
    "subnet,expected", [("fd00:6e76:636d:18::/64", 0), ("fc00:f853:ccd:e793::/64", 1)]
)
def test_dual_stack_rerun_checks_existing_network_subnet(subnet, expected):
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:01:00:01",
        oob_ssh_password="test-password",
        internal_ip="10.100.1.2/25",
        site_name="IPV6",
        oob_gateway=None,
        local_config_manager_repo=True,
        ipv6_enabled=True,
    )
    files = {f["path"]: f for f in yaml.safe_load(user_data)["write_files"]}
    script = files["/opt/nvcm-setup.sh"]["content"]
    start = script.index("if docker network inspect kind")
    guard = script[start : script.index("kind create cluster --name nvcm", start)]
    # Exercise the generated shell with a pre-existing IPv6 Docker network.
    stub = (
        'docker() { case "$*" in '
        "'network inspect kind') return 0 ;; "
        "*EnableIPv6*) echo true ;; "
        "*.IPAM.Config*) echo '172.18.0.0/16 " + subnet + " ' ;; "
        "*) return 99 ;; esac; }; "
    )
    result = subprocess.run(
        ["bash", "-c", "set -eu; " + stub + guard], capture_output=True, text=True
    )
    assert result.returncode == expected, result.stderr
    if expected:
        assert "incompatible IPv6 subnet" in result.stderr


@pytest.mark.parametrize("legacy_rules", [0, 1, 2])
def test_bootstrap_removes_legacy_source_masking_without_adding_snat(legacy_rules):
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:00:00:01",
        oob_ssh_password="test-password",
        internal_ip="10.100.1.2/25",
        site_name="IPV6",
        local_config_manager_repo=True,
        oob_gateway=None,
    )
    files = {f["path"]: f for f in yaml.safe_load(user_data)["write_files"]}
    script = files["/opt/nvcm-setup.sh"]["content"]
    start = script.index("while iptables -t nat -C POSTROUTING -d 172.18.0.0/16")
    cleanup = script[start : script.index("done", start) + 4]
    assert "iptables -t nat -A POSTROUTING -d 172.18.0.0/16" not in script
    # Model a retained lab containing zero, one, or duplicate legacy rules.
    stub = (
        f"rules={legacy_rules}; "
        + """
iptables() {
  case "$*" in
    '-t nat -C POSTROUTING -d 172.18.0.0/16 -j MASQUERADE') [ "$rules" -gt 0 ] ;;
    '-t nat -D POSTROUTING -d 172.18.0.0/16 -j MASQUERADE') rules=$((rules - 1)) ;;
    *) return 99 ;;
  esac
}
"""
    )
    result = subprocess.run(
        ["bash", "-c", "set -eu; " + stub + cleanup + "\n" + cleanup + '\n[ "$rules" = 0 ]'],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("ipv6", [False, True])
def test_forwarding_is_limited_to_oob_vip_pool_and_device_ports(ipv6):
    user_data = generate_server_cloud_init(
        internal_mac="44:38:39:00:00:01",
        oob_ssh_password="test-password",
        internal_ip="10.100.1.2/25",
        site_name="IPV6",
        oob_gateway=None,
        local_config_manager_repo=True,
        ipv6_enabled=ipv6,
    )
    files = {f["path"]: f for f in yaml.safe_load(user_data)["write_files"]}
    script = files["/opt/nvcm-setup.sh"]["content"]
    assert (
        subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).returncode == 0
    )
    start = script.index("allow_lb_forwarding()")
    rules = script[start : script.index('ip route add "$FRR_METALLB_PREFIX"', start)]
    stub = """
iptables() { [ "$1" != -C ] || return 1; printf '%s\n' "$*"; }
ip6tables() { [ "$1" != -C ] || return 1; printf '%s\n' "$*"; }
INT_IFACE=eth1
BRIDGE_ID=0123456789ab
METALLB_RANGE=172.18.255.200-172.18.255.220
"""
    result = subprocess.run(
        ["bash", "-c", "set -eu; " + stub + rules], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    emitted = result.stdout.splitlines()
    assert len(emitted) == (4 if ipv6 else 2)
    assert all("-i eth1 -o br-0123456789ab" in line for line in emitted)
    assert sum("--dst-range 172.18.255.200-172.18.255.220" in line for line in emitted) == 2
    assert sum("-d fd00:6e76:636d:18::ff00/120" in line for line in emitted) == (2 if ipv6 else 0)
    assert sum("--dports 80,443,2222" in line for line in emitted) == (2 if ipv6 else 1)
    assert sum("--dport 67" in line for line in emitted) == 1
    assert sum("--dport 547" in line for line in emitted) == (1 if ipv6 else 0)
