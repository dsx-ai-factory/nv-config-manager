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

"""Resource opt-ins must not introduce hidden Kubernetes request/limit conflicts."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm"
BUDGETS = ("initContainerResources", "migrationResources", "healthCheckResources")
INIT_CONTAINERS = {
    "wait-for-postgres",
    "wait-for-frontend",
    "wait-postgres",
    "wait-redis",
    "render-config",
    "schema-setup",
    "assembler",
    "copy-template-plugin-fixture",
    "install-template-plugins",
    "copy-dcim-provider-fixture",
    "install-dcim-provider-packages",
}
LEGACY_HEALTH_BUDGET = {
    "requests": {"cpu": "10m", "memory": "16Mi"},
    "limits": {"cpu": "50m", "memory": "32Mi"},
}


def _render(tmp_path: Path, global_values: dict, method: str = "kubernetes") -> dict:
    if shutil.which("helm") is None or not (CHART / "charts").is_dir():
        pytest.skip("helm and vendored chart dependencies are required")
    overlay = tmp_path / "values.yaml"
    overlay.write_text(
        yaml.safe_dump(
            {
                "global": global_values,
                "secrets": {"method": method},
                "renderService": {
                    "templatePlugins": {
                        "enabled": True,
                        "images": [{"name": "fixture", "image": "example.invalid/plugin:test"}],
                    }
                },
                "dcim": {
                    "providerPackages": {
                        "enabled": True,
                        "images": [{"name": "fixture", "image": "example.invalid/provider:test"}],
                    }
                },
            }
        )
    )
    rendered = subprocess.run(
        [
            "helm",
            "template",
            "test",
            str(CHART),
            "-f",
            str(CHART / "values-ci.yaml"),
            "-f",
            str(overlay),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    containers = {}
    for doc in yaml.safe_load_all(rendered.stdout):
        if not doc or doc.get("kind") not in {"Deployment", "Job"}:
            continue
        pod = doc["spec"]["template"]["spec"]
        for container in pod.get("initContainers", []) + pod.get("containers", []):
            name = container["name"]
            if name in INIT_CONTAINERS | {"migrate", "health-check"}:
                containers[(doc["metadata"]["name"], name)] = container.get("resources", {})
    expected = INIT_CONTAINERS | {"migrate", "health-check"}
    if method != "kubernetes":
        expected -= {"assembler"}
    assert {name for _, name in containers} == expected
    return containers


@pytest.mark.parametrize("runtime", ["", "kata-qemu-runtime-rs"])
@pytest.mark.parametrize("method", ["kubernetes", "vault-agent"])
def test_defaults_do_not_add_init_or_migration_budgets(
    tmp_path: Path, runtime: str, method: str
) -> None:
    containers = _render(tmp_path, {"runtimeClassName": runtime}, method)
    for (_, name), resources in containers.items():
        assert resources == (LEGACY_HEALTH_BUDGET if name == "health-check" else {})


@pytest.mark.parametrize("runtime", ["", "kata-qemu-runtime-rs"])
@pytest.mark.parametrize(
    "resources",
    [
        {},
        {"requests": {"memory": "1Gi"}},
        {"requests": {"cpu": "2"}},
        {"limits": {"memory": "8Mi", "cpu": "1m"}},
        {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"cpu": "1", "memory": "512Mi"}},
    ],
    ids=[
        "clear",
        "request-above-old-memory-limit",
        "request-above-old-cpu-limit",
        "limits-only",
        "kata-budget",
    ],
)
def test_explicit_budgets_inherit_no_hidden_bounds(
    tmp_path: Path, runtime: str, resources: dict
) -> None:
    containers = _render(
        tmp_path,
        {"runtimeClassName": runtime, **dict.fromkeys(BUDGETS, resources)},
    )
    for container, rendered in containers.items():
        assert rendered == resources, container


def test_setting_one_budget_does_not_change_other_container_budgets(tmp_path: Path) -> None:
    containers = _render(tmp_path, {"initContainerResources": {"requests": {"memory": "1Gi"}}})
    for (_, name), resources in containers.items():
        if name == "health-check":
            assert resources == LEGACY_HEALTH_BUDGET
        elif name == "migrate":
            assert resources == {}
        else:
            assert resources == {"requests": {"memory": "1Gi"}}
