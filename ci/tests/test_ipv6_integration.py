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

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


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
