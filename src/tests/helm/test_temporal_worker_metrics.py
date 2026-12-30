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
"""Helm rendering contracts for the Temporal worker's Prometheus SDK metrics."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_WORKER_DEPLOYMENT = "test-nv-config-manager-temporal-nv-config-manager-worker"
_WORKER_POD_MONITOR = _WORKER_DEPLOYMENT
_SERVER_WORKER_POD_MONITOR = "test-nv-config-manager-temporal-worker"
_METRICS_ENV = "TEMPORAL_METRICS_PROMETHEUS_ADDRESS"


def _render(*set_args: str, include_workloads: bool = False) -> list[dict[str, Any]]:
    """Render the chart with the CI values plus any ``--set`` overrides."""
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
    ]
    templates = ["temporal", "monitoring"]
    if include_workloads:
        templates += ["render-service", "config-store", "ztp", "dhcp", "mcp"]
    for template in templates:
        command += ["--show-only", f"templates/{template}.yaml"]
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


def _worker_container(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the ``worker`` container of the Config Manager worker Deployment."""
    deployment = _find(docs, "Deployment", _WORKER_DEPLOYMENT)
    assert deployment is not None
    containers = deployment["spec"]["template"]["spec"]["containers"]
    return next(container for container in containers if container["name"] == "worker")


def _selects(selector: dict[str, str], labels: dict[str, str]) -> bool:
    """Return whether a ``matchLabels`` selector matches the given pod labels."""
    return all(labels.get(key) == value for key, value in selector.items())


def test_worker_serves_metrics_and_is_scraped_by_default() -> None:
    """With pod monitors on, the worker exposes SDK metrics and a PodMonitor targets it."""
    docs = _render()

    container = _worker_container(docs)
    env = {item["name"]: item.get("value") for item in container["env"]}
    assert env[_METRICS_ENV] == "0.0.0.0:8000"
    assert {"name": "metrics", "containerPort": 8000} in container["ports"]

    pod_monitor = _find(docs, "PodMonitor", _WORKER_POD_MONITOR)
    assert pod_monitor is not None
    assert [e["port"] for e in pod_monitor["spec"]["podMetricsEndpoints"]] == ["metrics"]
    assert "honorLabels" not in pod_monitor["spec"]["podMetricsEndpoints"][0]


def test_pod_monitor_selects_only_the_config_manager_worker() -> None:
    """The new PodMonitor matches the worker pod and not the Temporal server worker."""
    docs = _render()
    deployment = _find(docs, "Deployment", _WORKER_DEPLOYMENT)
    assert deployment is not None
    pod_labels = deployment["spec"]["template"]["metadata"]["labels"]

    pod_monitor = _find(docs, "PodMonitor", _WORKER_POD_MONITOR)
    assert pod_monitor is not None
    assert _selects(pod_monitor["spec"]["selector"]["matchLabels"], pod_labels)

    server_monitor = _find(docs, "PodMonitor", _SERVER_WORKER_POD_MONITOR)
    assert server_monitor is not None
    assert not _selects(server_monitor["spec"]["selector"]["matchLabels"], pod_labels)


def test_workload_labels_and_selectors_isolate_pods() -> None:
    """Verify each workload's labels, Services, and monitors target its own pods."""
    docs = _render(include_workloads=True)
    deployments = {
        doc["metadata"]["name"]: doc["spec"] for doc in docs if doc.get("kind") == "Deployment"
    }
    labels_by_name = {
        name: spec["template"]["metadata"]["labels"] for name, spec in deployments.items()
    }
    prefix = "test-nv-config-manager-"

    def selected_by(selector: dict[str, str]) -> set[str]:
        return {name for name, labels in labels_by_name.items() if _selects(selector, labels)}

    for suffix, component in {
        "temporal-worker": "temporal-worker",
        "temporal-nv-config-manager-worker": "nv-config-manager-worker",
        "temporal-api": "temporal-api",
        "config-store-api": "config-store-api",
        "render-api": "render-api",
        "temporal-web": "temporal-web",
        "ztp": "network-ztp",
        "dhcp": "network-dhcp",
        "dhcp-refresh": "network-dhcp-refresh",
    }.items():
        name = prefix + suffix
        assert selected_by({"app.kubernetes.io/component": component}) == {name}

    for suffix, app, legacy_component in [
        ("config-store-api", "config-store", "api"),
        ("render-api", "render", "api"),
        ("temporal-api", "temporal", "api"),
        ("temporal-nv-config-manager-worker", "temporal", "worker"),
    ]:
        # Upgrades must continue to match the existing immutable selectors.
        name = prefix + suffix
        selector = deployments[name]["selector"]["matchLabels"]
        assert selector == {"app": prefix + app, "component": legacy_component}
        assert name in selected_by(selector)
        if legacy_component == "api":
            service = _find(docs, "Service", name)
            assert service is not None
            assert selected_by(service["spec"]["selector"]) == {name}

    for suffix, deployment in {
        "temporal-worker": "temporal-worker",
        "temporal-nv-config-manager-worker": "temporal-nv-config-manager-worker",
        "temporal-api": "temporal-api",
        "config-store": "config-store-api",
    }.items():
        monitor = _find(docs, "PodMonitor", prefix + suffix)
        assert monitor is not None
        assert selected_by(monitor["spec"]["selector"]["matchLabels"]) == {prefix + deployment}


def test_opt_in_selector_isolates_config_manager_worker_deployment() -> None:
    """Check that the opt-in selectors match only their respective workers."""
    docs = _render("temporal.configManagerWorker.isolatedSelector=true")
    worker = _find(docs, "Deployment", _WORKER_DEPLOYMENT)
    server = _find(docs, "Deployment", _SERVER_WORKER_POD_MONITOR)
    monitor = _find(docs, "PodMonitor", _WORKER_POD_MONITOR)
    assert worker is not None and server is not None and monitor is not None
    worker_selector = worker["spec"]["selector"]["matchLabels"]
    server_selector = server["spec"]["selector"]["matchLabels"]
    worker_labels = worker["spec"]["template"]["metadata"]["labels"]
    server_labels = server["spec"]["template"]["metadata"]["labels"]
    assert worker_selector["component"] == "config-manager-worker"
    assert _selects(worker_selector, worker_labels)
    assert not _selects(worker_selector, server_labels)
    assert _selects(server_selector, server_labels)
    assert not _selects(server_selector, worker_labels)
    assert _selects(monitor["spec"]["selector"]["matchLabels"], worker_labels)


@pytest.mark.parametrize(
    "override",
    ["monitoring.podMonitors.enabled=false", "monitoring.enabled=false"],
)
def test_worker_metrics_follow_pod_monitor_settings(override: str) -> None:
    """Without a PodMonitor there is nothing to scrape, so no port or env var is added."""
    docs = _render(override)

    container = _worker_container(docs)
    assert _METRICS_ENV not in {item["name"] for item in container["env"]}
    assert "ports" not in container
    assert _find(docs, "PodMonitor", _WORKER_POD_MONITOR) is None
