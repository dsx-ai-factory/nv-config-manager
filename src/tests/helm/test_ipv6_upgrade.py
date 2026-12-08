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
"""Render upgrades from releases whose values predate the IPv6 sections."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[3] / "deploy/helm"


@pytest.mark.parametrize("method", ["kubernetes", "eso", "vault-agent"])
def test_old_release_without_ipv6_sections_renders(method: str) -> None:
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (CHART / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")
    result = subprocess.run(
        [
            "helm",
            "template",
            "upgrade",
            str(CHART),
            "--values",
            str(CHART / "values-ci.yaml"),
            "--set",
            "networkDhcp.dhcp6=null",
            "--set",
            "networkZtp.ipv6=null",
            "--set",
            f"secrets.method={method}",
            "--set",
            "monitoring.enabled=true",
            "--set",
            "monitoring.podMonitors.enabled=true",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    deployments = [d for d in docs if d.get("kind") == "Deployment"]
    containers = [c for d in deployments for c in d["spec"]["template"]["spec"]["containers"]]
    assert not any(c["name"] in {"config-sync-v6", "config-refresh-v6"} for c in containers)
    assert "dhcp6_enabled = false" in result.stdout
