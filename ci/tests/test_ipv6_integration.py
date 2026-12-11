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
"""Default IPv6 CI coverage uses the regular installer and demo data paths."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("target", ["kind-up", "kind-up-secure"])
@pytest.mark.parametrize(
    "cidrs,query_code,accepted",
    [
        # Each line mirrors kubectl's output: node name, then its pod CIDRs.
        ("n1 10.244.0.0/24 fd00:10::/64 ", 0, True),
        ("n1 10.244.0.0/24 fd00:10::/64 \nn2 10.244.1.0/24 fd00:11::/64 ", 0, True),
        ("n1 fd00:10::/64 ", 0, False),
        ("n1 10.244.0.0/24 ", 0, False),
        ("n1 10.244.0.0/24 fd00:10::/64 \nn2 10.244.1.0/24 ", 0, False),
        # A trailing node with no CIDRs must not vanish when command
        # substitution strips the final newline.
        ("n1 10.244.0.0/24 fd00:10::/64 \nn2 ", 0, False),
        ("n1 ", 0, False),
        # A node name that looks like an address must not satisfy a family.
        ("10.0.0.5 fd00:10::/64 ", 0, False),
        ("", 0, False),
        ("n1 10.244.0.0/24 fd00:10::/64 ", 1, False),
    ],
)
def test_kind_guard_requires_both_families_on_every_node(
    tmp_path: Path, target: str, cidrs: str, query_code: int, accepted: bool
) -> None:
    recipe = (ROOT / "Makefile").read_text().split(f"\n{target}:\n", 1)[1]
    guard = recipe[recipe.index("\t@cidrs=") :].split("\n\tfi", 1)[0] + "\n\tfi"
    guard = guard.replace("\t@", "").replace("\t", "").replace("$$", "$")
    guard = guard.replace("$(KIND_CLUSTER_NAME)", "lab")
    kubectl = tmp_path / "kubectl"
    kubectl.write_text('#!/bin/sh\nprintf "%s\\n" "$TEST_CIDRS"\nexit "$TEST_QUERY_CODE"\n')
    kubectl.chmod(0o755)
    result = subprocess.run(
        ["sh", "-c", guard],
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "TEST_CIDRS": cidrs,
            "TEST_QUERY_CODE": str(query_code),
        },
    )
    assert (result.returncode == 0) == accepted, result.stdout + result.stderr
    if not accepted and query_code == 0:
        assert "kind-down KIND_CLUSTER_NAME=lab" in result.stdout
        # The observed CIDRs are printed so a failure can be diagnosed from the log.
        assert "Observed pod CIDRs" in result.stdout
        for line in cidrs.splitlines():
            assert f"  {line}" in result.stdout
    else:
        assert "Observed pod CIDRs" not in result.stdout


@pytest.mark.parametrize("target", ["kind-up", "kind-up-secure"])
def test_kind_guard_jsonpath_prints_each_cidr(target: str) -> None:
    # In kubectl JSONPath, ``{.}`` inside a range over a string list looks up a
    # field with an empty name and prints nothing, so the guard saw only
    # separators and rejected every cluster. ``{@}`` prints the current item.
    # The guard test above stubs kubectl, so it cannot catch this.
    recipe = (ROOT / "Makefile").read_text().split(f"\n{target}:\n", 1)[1]
    query = recipe[recipe.index("\t@cidrs=") :].split("\n", 1)[0]
    assert "{range .spec.podCIDRs[*]}{@}" in query
    assert "{.}" not in query
    # The node name keeps every record nonempty, so a trailing node without
    # CIDRs is not dropped by command substitution.
    assert "{range .items[*]}{.metadata.name}" in query


def test_ci_profiles_enable_both_families_before_topology_creation() -> None:
    for name in ("ci-integration-test.yaml", "local-sec.yaml"):
        config = yaml.safe_load((ROOT / "deploy/configs" / name).read_text())
        assert config["services"]["dhcp"] and config["services"]["dhcp6"]
        assert config["services"]["ztp"] and config["services"]["ztp_ipv6"]
        assert any(
            "MockTopologyDesign" in job["job"] for job in config["content"]["run_after_deploy"]
        )


def test_ci_has_no_adhoc_seed_or_ipv6_opt_in() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/kind-integration.yml").read_text())
    steps = workflow["jobs"]["integration"]["steps"]
    publish = next(s for s in steps if s.get("name") == "Publish default DHCPv6 topology data")
    assert "if" not in publish
    assert "refresh-kea-configuration --ip-version 6" in publish["run"]
    assert '-dhcp-v6-refresh" -c config-refresh-v6' in publish["run"]
    assert "nbshell" not in publish["run"] and "helm upgrade" not in publish["run"]
    conftest = (ROOT / "src/tests/integration/conftest.py").read_text()
    assert '"--ipv6"' not in conftest
    assert not (ROOT / "development/air_sim/ipv6").exists()
    assert not (ROOT / "ci/seed_dhcpv6.py").exists()
