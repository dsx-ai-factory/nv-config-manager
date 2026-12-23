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
"""Helm rendering contracts for the init containers that run the Temporal CLI."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[2] / "deploy" / "helm"
_WORKER_DEPLOYMENT = "test-nv-config-manager-temporal-nv-config-manager-worker"
_SCHEDULER_DEPLOYMENT = "test-nv-config-manager-temporal-scheduler"
_CLI_INIT_CONTAINERS = (
    (_WORKER_DEPLOYMENT, "temporal-setup"),
    (_SCHEDULER_DEPLOYMENT, "wait-for-temporal-namespace"),
)
_DEFAULT_RESOURCES = {
    "requests": {"cpu": "50m", "memory": "256Mi"},
    "limits": {"cpu": "50m", "memory": "256Mi"},
}


def _render(*set_args: str) -> list[dict[str, Any]]:
    """Render the Temporal template with the CI values plus ``--set`` overrides."""
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    command = [
        "helm",
        "template",
        "test",
        str(_CHART_DIR),
        "--values",
        str(_CHART_DIR / "values-ci.yaml"),
        "--show-only",
        "templates/temporal.yaml",
    ]
    for set_arg in set_args:
        command += ["--set", set_arg]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _init_container(docs: list[dict[str, Any]], deployment: str, name: str) -> dict[str, Any]:
    """Return the named init container of the named Deployment."""
    for doc in docs:
        if doc.get("kind") == "Deployment" and doc["metadata"]["name"] == deployment:
            containers = doc["spec"]["template"]["spec"]["initContainers"]
            return next(container for container in containers if container["name"] == name)
    raise AssertionError(f"Deployment {deployment} was not rendered")


@pytest.mark.parametrize(("deployment", "container"), _CLI_INIT_CONTAINERS)
def test_cli_init_containers_default_to_256mi(deployment: str, container: str) -> None:
    """The Temporal CLI stalls under a 64Mi limit, so the default leaves it room."""
    docs = _render()

    assert _init_container(docs, deployment, container)["resources"] == _DEFAULT_RESOURCES


@pytest.mark.parametrize(("deployment", "container"), _CLI_INIT_CONTAINERS)
def test_cli_init_containers_default_when_bootstrap_values_are_missing(
    deployment: str, container: str
) -> None:
    """``helm upgrade --reuse-values`` from an older chart has no bootstrap map."""
    docs = _render("temporal.bootstrap=null")

    assert _init_container(docs, deployment, container)["resources"] == _DEFAULT_RESOURCES


@pytest.mark.parametrize(("deployment", "container"), _CLI_INIT_CONTAINERS)
def test_cli_init_container_resources_are_configurable(deployment: str, container: str) -> None:
    """Operators can size both CLI init containers through one value."""
    docs = _render(
        "temporal.bootstrap.resources.requests.cpu=100m",
        "temporal.bootstrap.resources.requests.memory=384Mi",
        "temporal.bootstrap.resources.limits.cpu=500m",
        "temporal.bootstrap.resources.limits.memory=512Mi",
    )

    assert _init_container(docs, deployment, container)["resources"] == {
        "requests": {"cpu": "100m", "memory": "384Mi"},
        "limits": {"cpu": "500m", "memory": "512Mi"},
    }
