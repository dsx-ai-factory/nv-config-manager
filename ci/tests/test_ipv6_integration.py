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
"""Validate the default dual-stack integration deployment and fixture lifecycle."""

import ipaddress
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "ci/fixtures/dhcpv6.json").read_text())
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/kind-integration.yml").read_text())


def test_ci_fixture_is_valid_ipv6_data_with_multiple_pages() -> None:
    schemas = yaml.safe_load(
        (
            ROOT / "components/nautobot/nv_config_manager_jobs/data/config_context_schemas.yaml"
        ).read_text()
    )
    schema = next(
        s["data_schema"] for s in schemas if s["name"] == "nv-config-manager-kea-static-data"
    )
    jsonschema.validate(FIXTURE, schema)
    assert set(FIXTURE) == {"Dhcp6"}
    config = FIXTURE["Dhcp6"]
    network = ipaddress.ip_network(config["subnet6"][0]["subnet"])
    assert network.version == 6
    reservations = config["reservations"]
    assert len(reservations) > 2
    assert len({r["duid"] for r in reservations}) == len(reservations)
    for reservation in reservations:
        assert bytes.fromhex(reservation["duid"].replace(":", ""))
        assert all(
            ipaddress.ip_address(address) in network for address in reservation["ip-addresses"]
        )
    pools = config["subnet6"][0]["pools"]
    assert len(pools) > 2
    for pool in pools:
        first, last = map(ipaddress.ip_address, pool["pool"].split(" - "))
        assert first in network and last in network and first <= last


def test_ci_fixture_seed_updates_only_its_own_context(monkeypatch: pytest.MonkeyPatch) -> None:
    models = ModuleType("nautobot.extras.models")
    models.ConfigContext = MagicMock()
    models.ConfigContextSchema = MagicMock()
    monkeypatch.setitem(sys.modules, "nautobot.extras.models", models)
    module = runpy.run_path(str(ROOT / "ci/seed_dhcpv6.py"))
    context = MagicMock()
    context.name = "ci-integration-ipv6-dhcp"
    models.ConfigContext.objects.get_or_create.side_effect = [(context, True), (context, False)]
    for _ in range(2):
        module["seed_context"](FIXTURE)
    assert context.validated_save.call_count == 2
    assert context.data == FIXTURE and context.is_active and context.weight == 1000
    calls = models.ConfigContext.objects.get_or_create.call_args_list
    assert all(c.kwargs["name"] == "ci-integration-ipv6-dhcp" for c in calls)
    models.ConfigContext.objects.filter.assert_not_called()
    models.ConfigContext.objects.all.assert_not_called()
    with pytest.raises(ValueError, match="only Dhcp6"):
        module["seed_context"]({"Dhcp4": {}})
    assert models.ConfigContext.objects.get_or_create.call_count == 2


@pytest.mark.parametrize(
    "context,success", [("kind-integration-test", True), ("production", False)]
)
def test_ci_setup_guards_the_cluster_and_preserves_deploy_values(
    tmp_path: Path, context: str, success: bool
) -> None:
    steps = WORKFLOW["jobs"]["integration"]["steps"]
    setup = next(s for s in steps if s.get("name") == "Configure default IPv6 integration coverage")
    assert "if" not in setup  # Plain, observability, and security all take this path.
    names = [s.get("name") for s in steps]
    assert (
        names.index("Deploy to Kind")
        < names.index(setup["name"])
        < names.index("Run integration tests")
    )
    log = tmp_path / "calls"
    for command in ("kubectl", "helm"):
        path = tmp_path / command
        path.write_text("""#!/usr/bin/env bash
set -eu
if [ "${1:-}" = config ] && [ "${2:-}" = current-context ]; then
    echo "$TEST_CONTEXT"
    exit 0
fi
printf '%s %s\n' "${0##*/}" "$*" >> "$TEST_CALLS"
if [[ "$*" == *nbshell* ]]; then cat > "$TEST_STDIN"; fi
""")
        path.chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
        "TEST_CONTEXT": context,
        "TEST_CALLS": str(log),
        "TEST_STDIN": str(tmp_path / "stdin.json"),
        "KIND_CLUSTER_NAME": "integration-test",
        "NV_CONFIG_MANAGER_NAMESPACE": "test-ns",
        "NV_CONFIG_MANAGER_RELEASE": "test-release",
    }
    result = subprocess.run(
        ["bash", "-c", setup["run"]], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert (result.returncode == 0) is success, result.stderr
    if not success:
        assert not log.exists()
        return
    calls = log.read_text()
    assert "deploy/test-release-nautobot -c nautobot" in calls
    assert json.loads((tmp_path / "stdin.json").read_text()) == FIXTURE
    assert (
        "helm upgrade test-release deploy/helm -n test-ns --reuse-values -f deploy/helm/values-ci-ipv6.yaml --wait"
        in calls
    )
    assert calls.index("nbshell") < calls.index("helm upgrade") < calls.index("config-refresh-v6")
    assert "refresh-kea-configuration --ip-version 6" in calls


def test_ci_overlay_renders_both_families_and_ini_startup() -> None:
    result = subprocess.run(
        [
            "helm",
            "template",
            "test",
            "deploy/helm",
            "--values",
            "deploy/helm/values-ci.yaml",
            "--values",
            "deploy/helm/values-ci-ipv6.yaml",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    deployments = [d["spec"]["template"]["spec"] for d in docs if d.get("kind") == "Deployment"]
    dhcp = next(p for p in deployments if any(c["name"] == "kea" for c in p["containers"]))
    names = {c["name"] for c in dhcp["containers"]}
    assert {"config-sync-v4", "config-sync-v6"} <= names
    refresh = next(
        p for p in deployments if any(c["name"] == "config-refresh-v4" for c in p["containers"])
    )
    assert {"config-refresh-v4", "config-refresh-v6"} <= {c["name"] for c in refresh["containers"]}
    assert "dhcp6_enabled = true" in result.stdout
    assert "listen_host = ::" in result.stdout
