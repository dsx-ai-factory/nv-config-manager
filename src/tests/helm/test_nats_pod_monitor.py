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
"""Helm rendering contracts for the bundled NATS component label and PodMonitor."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_RELEASE = "test"
_NATS_DEPLOYMENT = f"{_RELEASE}-nv-config-manager-nats"
_NATS_BOX_DEPLOYMENT = f"{_NATS_DEPLOYMENT}-box"
_NATS_POD_MONITOR = _NATS_DEPLOYMENT
_NATS_SERVER_COMPONENT = "nats-server"

_NATS_ON = (
    "nautobotNats.enabled=true",
    "nautobotNats.metrics.enabled=true",
    "externalServices.nats.authMethod=password",
    # Nautobot stays off to keep the rendered manifest set minimal and to
    # skip Deployments whose rendered labels trip ruamel.yaml's strict
    # duplicate-key check (celery / celery-beat emit
    # app.kubernetes.io/component twice; tracked in #668).
    "nautobot.enabled=false",
)


def _render(*set_args: str) -> list[dict[str, Any]]:
    """Render the chart with the CI values plus any ``--set`` overrides."""
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    command = [
        "helm",
        "template",
        _RELEASE,
        str(_CHART_DIR),
        "--values",
        str(_CHART_DIR / "values-ci.yaml"),
        "--show-only",
        "templates/nautobot.yaml",
        "--show-only",
        "templates/monitoring.yaml",
    ]
    for set_arg in set_args:
        command += ["--set", set_arg]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _find(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    """Return the rendered resource with the given kind and name, if any."""
    for doc in docs:
        if doc.get("kind") == kind and doc["metadata"]["name"] == name:
            return doc
    return None


def _selects(selector: dict[str, str], labels: dict[str, str]) -> bool:
    """Return whether a ``matchLabels`` selector matches the given pod labels."""
    return all(labels.get(key) == value for key, value in selector.items())


def test_nats_server_pod_template_carries_component_label() -> None:
    """The NATS server pod template gains the component label, and the Deployment's
    immutable `spec.selector.matchLabels` stays `{name, instance}` so the chart
    upgrade does not force a Deployment replace on existing installs."""
    docs = _render(*_NATS_ON)

    deployment = _find(docs, "Deployment", _NATS_DEPLOYMENT)
    assert deployment is not None
    pod_labels = deployment["spec"]["template"]["metadata"]["labels"]
    assert pod_labels.get("app.kubernetes.io/component") == _NATS_SERVER_COMPONENT
    assert deployment["spec"]["selector"] == {
        "matchLabels": {
            "app.kubernetes.io/name": _NATS_DEPLOYMENT,
            "app.kubernetes.io/instance": _RELEASE,
        }
    }


def test_nats_pod_monitor_selects_server_and_excludes_nats_box() -> None:
    """The NATS PodMonitor matches the server pod and not the nats-box utility pod."""
    docs = _render(*_NATS_ON)

    pod_monitor = _find(docs, "PodMonitor", _NATS_POD_MONITOR)
    assert pod_monitor is not None
    selector = pod_monitor["spec"]["selector"]
    match_labels = selector["matchLabels"]
    assert match_labels.get("app.kubernetes.io/component") == _NATS_SERVER_COMPONENT
    assert "matchExpressions" not in selector

    server = _find(docs, "Deployment", _NATS_DEPLOYMENT)
    assert server is not None
    server_labels = server["spec"]["template"]["metadata"]["labels"]
    assert _selects(match_labels, server_labels)

    nats_box = _find(docs, "Deployment", _NATS_BOX_DEPLOYMENT)
    assert nats_box is not None
    nats_box_labels = nats_box["spec"]["template"]["metadata"]["labels"]
    assert not _selects(match_labels, nats_box_labels)
