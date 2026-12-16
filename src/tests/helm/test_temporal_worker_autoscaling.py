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
"""Helm rendering contracts for KEDA autoscaling of the Temporal worker."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_WORKER = "test-nv-config-manager-temporal-nv-config-manager-worker"
_ENABLED = "temporal.configManagerWorker.autoscaling.enabled=true"
_SCALED_OBJECT_TEMPLATE = "templates/temporal-worker-scaledobject.yaml"
_EXTERNAL_TEMPORAL = (
    "temporal.server.enabled=false",
    "temporal.client.address=temporal.example.com:7233",
)


def _helm_template(*set_args: str, full: bool = False) -> subprocess.CompletedProcess[str]:
    """Run ``helm template`` with the CI values, the network policy on, and any ``--set`` overrides.

    By default only the templates under test are rendered. ``--show-only`` fails on a
    template that renders nothing, so the ScaledObject is requested only when
    autoscaling is enabled; ``full=True`` renders the whole chart instead.
    """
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
        "--set",
        "networkPolicy.enabled=true",
    ]
    if not full:
        templates = ["templates/temporal.yaml", "templates/network-policy.yaml"]
        if _ENABLED in set_args:
            templates.append(_SCALED_OBJECT_TEMPLATE)
        for template in templates:
            command += ["--show-only", template]
    for set_arg in set_args:
        command += ["--set", set_arg]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def _render(*set_args: str, full: bool = False) -> list[dict[str, Any]]:
    """Render the chart and return its resources."""
    result = _helm_template(*set_args, full=full)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    # Unrelated templates repeat a label key; this suite only inspects its own resources.
    yaml.allow_duplicate_keys = True
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _find(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    """Return the rendered resource with the given kind and name, if any."""
    for doc in docs:
        if doc.get("kind") == kind and doc["metadata"]["name"] == name:
            return doc
    return None


def _trigger(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the single trigger of the worker ScaledObject."""
    scaled_object = _find(docs, "ScaledObject", _WORKER)
    assert scaled_object is not None
    [trigger] = scaled_object["spec"]["triggers"]
    return trigger


def _keda_frontend_rules(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return namespace-isolation ingress rules admitting the KEDA namespace on the frontend port."""
    policy = _find(docs, "NetworkPolicy", "namespace-isolation")
    assert policy is not None
    return [
        rule
        for rule in policy["spec"]["ingress"]
        if any(
            peer.get("namespaceSelector", {})
            .get("matchLabels", {})
            .get("kubernetes.io/metadata.name")
            == "keda"
            for peer in rule.get("from", [])
        )
        and {"protocol": "TCP", "port": 7233} in rule.get("ports", [])
    ]


def test_disabled_by_default() -> None:
    """Without autoscaling the Deployment keeps its fixed replica count and no ScaledObject renders."""
    docs = _render(full=True)

    deployment = _find(docs, "Deployment", _WORKER)
    assert deployment is not None
    assert deployment["spec"]["replicas"] == 3
    assert _find(docs, "ScaledObject", _WORKER) is None
    assert _keda_frontend_rules(docs) == []


def test_scales_worker_on_its_task_queue_backlog() -> None:
    """The ScaledObject targets the worker and reads the queue it polls from the bundled frontend."""
    docs = _render(_ENABLED)

    deployment = _find(docs, "Deployment", _WORKER)
    assert deployment is not None
    assert "replicas" not in deployment["spec"]

    scaled_object = _find(docs, "ScaledObject", _WORKER)
    assert scaled_object is not None
    assert scaled_object["spec"]["scaleTargetRef"] == {"name": _WORKER}
    assert scaled_object["spec"]["minReplicaCount"] == 3
    assert scaled_object["spec"]["maxReplicaCount"] == 12
    assert "pollingInterval" not in scaled_object["spec"]
    assert "cooldownPeriod" not in scaled_object["spec"]

    trigger = _trigger(docs)
    assert trigger["type"] == "temporal"
    assert "authenticationRef" not in trigger
    assert trigger["metadata"] == {
        "endpoint": "test-nv-config-manager-temporal-frontend-service.nv-config-manager-ci.svc.cluster.local:7233",
        "namespace": "default",
        "taskQueue": "default-task-queue",
        "queueTypes": "workflow,activity",
        "targetQueueSize": "10",
    }
    [rule] = _keda_frontend_rules(docs)
    [peer] = rule["from"]
    assert peer["podSelector"] == {"matchLabels": {"app.kubernetes.io/name": "keda-operator"}}


@pytest.mark.parametrize("min_replicas", [0, -1])
def test_rejects_scale_to_zero(min_replicas: int) -> None:
    """The backlog ignores running activities, so a floor below one replica fails the render."""
    result = _helm_template(
        _ENABLED, f"temporal.configManagerWorker.autoscaling.minReplicas={min_replicas}"
    )

    assert result.returncode != 0
    assert "minReplicas must be at least 1" in result.stderr


def test_queue_types_are_emitted_as_validated() -> None:
    """Whitespace around queue types is trimmed before the value reaches KEDA."""
    docs = _render(
        _ENABLED, "temporal.configManagerWorker.autoscaling.queueTypes=workflow\\, activity"
    )

    assert _trigger(docs)["metadata"]["queueTypes"] == "workflow,activity"


def test_values_without_the_autoscaling_block_still_render() -> None:
    """Values reused from an older chart (no autoscaling block) keep the fixed replica count."""
    docs = _render("temporal.configManagerWorker.autoscaling=null")

    deployment = _find(docs, "Deployment", _WORKER)
    assert deployment is not None
    assert deployment["spec"]["replicas"] == 3
    assert _keda_frontend_rules(docs) == []


def test_enabling_on_reused_values_falls_back_to_defaults() -> None:
    """Turning autoscaling on over values without the other keys renders the template defaults."""
    docs = _render(
        _ENABLED,
        *(
            f"temporal.configManagerWorker.autoscaling.{key}=null"
            for key in ("minReplicas", "maxReplicas", "targetQueueSize", "queueTypes", "behavior")
        ),
    )

    scaled_object = _find(docs, "ScaledObject", _WORKER)
    assert scaled_object is not None
    assert scaled_object["spec"]["minReplicaCount"] == 1
    assert scaled_object["spec"]["maxReplicaCount"] == 12
    assert _trigger(docs)["metadata"]["queueTypes"] == "workflow,activity"
    behavior = scaled_object["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["behavior"]
    assert behavior["scaleDown"] == _ONE_WORKER_AT_A_TIME


_ONE_WORKER_AT_A_TIME = {
    "stabilizationWindowSeconds": 600,
    "policies": [
        {"type": "Percent", "value": 50, "periodSeconds": 120},
        {"type": "Pods", "value": 1, "periodSeconds": 120},
    ],
    "selectPolicy": "Min",
}


def test_scale_down_removes_one_worker_at_a_time() -> None:
    """Scale-down waits out a quiet backlog, then drains workers one by one."""
    docs = _render(_ENABLED)

    scaled_object = _find(docs, "ScaledObject", _WORKER)
    assert scaled_object is not None
    behavior = scaled_object["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["behavior"]
    assert behavior["scaleDown"] == _ONE_WORKER_AT_A_TIME


@pytest.mark.parametrize(
    ("set_args", "drain"),
    [((), 750), (("temporal.configManagerWorker.gracefulShutdownSeconds=900",), 900)],
)
def test_pod_grace_period_outlasts_the_worker_drain(set_args: tuple[str, ...], drain: int) -> None:
    """The kubelet must not kill a worker while it is still draining activities."""
    deployment = _find(_render(*set_args), "Deployment", _WORKER)

    assert deployment is not None
    assert deployment["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] == drain + 15


def test_reused_values_keep_the_built_in_drain() -> None:
    """Values from before gracefulShutdownSeconds existed keep the worker's 25s drain."""
    deployment = _find(
        _render("temporal.configManagerWorker.gracefulShutdownSeconds=null"), "Deployment", _WORKER
    )

    assert deployment is not None
    assert deployment["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] == 40


def test_spiffe_helper_outlives_the_worker_drain() -> None:
    """The JWT helper runs as a native sidecar, so the kubelet stops it after the worker."""
    deployment = _find(_render("spiffe.enabled=true"), "Deployment", _WORKER)

    assert deployment is not None
    pod = deployment["spec"]["template"]["spec"]
    [helper] = [c for c in pod["initContainers"] if c["name"] == "spiffe-helper"]
    assert helper["restartPolicy"] == "Always"
    assert "spiffe-helper" not in [c["name"] for c in pod["containers"]]


@pytest.mark.parametrize("seconds", ["0", "-5", "1.5", "86401", "soon"])
def test_rejects_invalid_drain(seconds: str) -> None:
    """A drain the worker would reject fails the render instead of the pod start."""
    result = _helm_template(f"temporal.configManagerWorker.gracefulShutdownSeconds={seconds}")

    assert result.returncode != 0
    assert "gracefulShutdownSeconds must be a whole number of seconds" in result.stderr


def test_operator_pod_labels_are_configurable() -> None:
    """Custom operator labels replace the default selector instead of merging with it."""
    docs = _render(_ENABLED, "networkPolicy.kedaOperatorPodLabels.app=custom-keda-operator")

    [rule] = _keda_frontend_rules(docs)
    assert rule["from"][0]["podSelector"] == {"matchLabels": {"app": "custom-keda-operator"}}


@pytest.mark.parametrize("direction", ["scaleUp", "scaleDown"])
def test_zero_stabilization_window_is_preserved(direction: str) -> None:
    """An explicit zero disables stabilization rather than falling back to the default window."""
    docs = _render(
        _ENABLED,
        f"temporal.configManagerWorker.autoscaling.behavior.{direction}.stabilizationWindowSeconds=0",
    )

    scaled_object = _find(docs, "ScaledObject", _WORKER)
    assert scaled_object is not None
    behavior = scaled_object["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["behavior"]
    assert behavior[direction]["stabilizationWindowSeconds"] == 0


@pytest.mark.parametrize("window", ["300s", "-1", "1.5"])
def test_rejects_non_integer_stabilization_window(window: str) -> None:
    """A malformed window fails the render instead of silently disabling stabilization."""
    result = _helm_template(
        _ENABLED,
        f"temporal.configManagerWorker.autoscaling.behavior.scaleDown.stabilizationWindowSeconds={window}",
    )

    assert result.returncode != 0
    assert "stabilizationWindowSeconds must be a whole number of seconds" in result.stderr


def test_external_temporal_uses_client_address_without_network_rule() -> None:
    """A user-managed server is dialed at its client address; nothing in this namespace needs opening."""
    docs = _render(_ENABLED, *_EXTERNAL_TEMPORAL)

    assert _trigger(docs)["metadata"]["endpoint"] == "temporal.example.com:7233"
    assert _keda_frontend_rules(docs) == []


def test_client_tls_is_reused_for_the_scaler() -> None:
    """With client mTLS on, the scaler authenticates with the same Secret as the SDK clients."""
    docs = _render(
        _ENABLED,
        *_EXTERNAL_TEMPORAL,
        "temporal.client.tls.enabled=true",
        "temporal.client.tls.secretName=temporal-client-tls",
        "temporal.client.tls.serverName=temporal.example.com",
    )

    trigger = _trigger(docs)
    assert trigger["authenticationRef"] == {"name": f"{_WORKER}-temporal-auth"}
    assert trigger["metadata"]["tlsServerName"] == "temporal.example.com"

    auth = _find(docs, "TriggerAuthentication", f"{_WORKER}-temporal-auth")
    assert auth is not None
    assert auth["spec"]["secretTargetRef"] == [
        {"parameter": "ca", "name": "temporal-client-tls", "key": "ca.crt"},
        {"parameter": "cert", "name": "temporal-client-tls", "key": "tls.crt"},
        {"parameter": "key", "name": "temporal-client-tls", "key": "tls.key"},
    ]


_SLOTS = "temporal.configManagerWorker.autoscaling.slotUtilization"
_SLOTS_ENABLED = f"{_SLOTS}.enabled=true"
_EXTERNAL_PROMETHEUS = f"{_SLOTS}.prometheus.serverAddress=https://prometheus.example.com"
_SLOT_QUERY = (
    'sum(temporal_worker_task_slots_used{worker_type="ActivityWorker",'
    ' task_queue="default-task-queue", namespace="nv-config-manager-ci",'
    f' pod=~"{_WORKER}-[a-z0-9]+-[a-z0-9]+"'
)


def _slot_trigger(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the slot-utilization trigger, which follows the backlog trigger."""
    scaled_object = _find(docs, "ScaledObject", _WORKER)
    assert scaled_object is not None
    backlog, slots = scaled_object["spec"]["triggers"]
    assert backlog["type"] == "temporal"
    return slots


def _keda_prometheus_rules(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return namespace-isolation ingress rules admitting the KEDA namespace on the Prometheus port."""
    policy = _find(docs, "NetworkPolicy", "namespace-isolation")
    assert policy is not None
    return [
        rule
        for rule in policy["spec"]["ingress"]
        if any(
            peer.get("namespaceSelector", {})
            .get("matchLabels", {})
            .get("kubernetes.io/metadata.name")
            == "keda"
            for peer in rule.get("from", [])
        )
        and {"protocol": "TCP", "port": 9090} in rule.get("ports", [])
    ]


def test_slot_trigger_queries_the_bundled_prometheus() -> None:
    """With no serverAddress the trigger reads the release's Prometheus, which KEDA is admitted to."""
    docs = _render(
        _ENABLED,
        _SLOTS_ENABLED,
        "prometheus.enabled=true",
        "renderService.autoscaling.enabled=false",
    )

    trigger = _slot_trigger(docs)
    assert trigger["type"] == "prometheus"
    assert "authenticationRef" not in trigger
    metadata = trigger["metadata"]
    assert metadata["serverAddress"].startswith("http://test-prometheus-server.")
    assert metadata["serverAddress"].endswith(".svc.cluster.local:9090")
    assert metadata["query"].strip() == _SLOT_QUERY + "})"
    assert metadata["threshold"] == "70"
    assert len(_keda_prometheus_rules(docs)) == 1


def test_slot_trigger_on_external_prometheus_opens_nothing() -> None:
    """An external Prometheus gets the extra label matchers and no NetworkPolicy rule."""
    docs = _render(
        _ENABLED,
        _SLOTS_ENABLED,
        _EXTERNAL_PROMETHEUS,
        f"{_SLOTS}.prometheus.metricsLabels.cluster=example-cluster",
        f"{_SLOTS}.targetSlotsPerReplica=50",
    )

    metadata = _slot_trigger(docs)["metadata"]
    assert metadata["serverAddress"] == "https://prometheus.example.com"
    assert metadata["query"].strip() == _SLOT_QUERY + ', cluster="example-cluster"})'
    assert metadata["threshold"] == "50"
    assert _keda_prometheus_rules(docs) == []


def test_slot_trigger_tls_reuses_the_keda_prometheus_secret() -> None:
    """With mTLS on, the trigger authenticates with the render autoscaling certificate Secret."""
    docs = _render(
        _ENABLED, _SLOTS_ENABLED, _EXTERNAL_PROMETHEUS, f"{_SLOTS}.prometheus.tls.enabled=true"
    )

    trigger = _slot_trigger(docs)
    assert trigger["authenticationRef"] == {"name": f"{_WORKER}-prometheus-auth"}
    assert trigger["metadata"]["authModes"] == "tls"
    auth = _find(docs, "TriggerAuthentication", f"{_WORKER}-prometheus-auth")
    assert auth is not None
    assert auth["spec"]["secretTargetRef"] == [
        {"parameter": "ca", "name": "keda-prometheus-certs", "key": "ca.crt"},
        {"parameter": "cert", "name": "keda-prometheus-certs", "key": "tls.crt"},
        {"parameter": "key", "name": "keda-prometheus-certs", "key": "tls.key"},
    ]


def test_slot_trigger_needs_worker_metrics() -> None:
    """Without the worker PodMonitor there is no slot metric to query, so the render fails."""
    result = _helm_template(
        _ENABLED, _SLOTS_ENABLED, _EXTERNAL_PROMETHEUS, "monitoring.podMonitors.enabled=false"
    )

    assert result.returncode != 0
    assert "slotUtilization needs the worker's SDK metrics" in result.stderr


def test_slot_trigger_needs_a_prometheus() -> None:
    """Enabling the trigger with no Prometheus to query fails instead of never scaling."""
    result = _helm_template(_ENABLED, _SLOTS_ENABLED)

    assert result.returncode != 0
    assert "no Prometheus endpoint is available" in result.stderr


@pytest.mark.parametrize("target", ["0", "101", "1.5", "70%"])
def test_rejects_invalid_slot_target(target: str) -> None:
    """A target outside a worker's 100 activity slots fails the render."""
    result = _helm_template(
        _ENABLED, _SLOTS_ENABLED, _EXTERNAL_PROMETHEUS, f"{_SLOTS}.targetSlotsPerReplica={target}"
    )

    assert result.returncode != 0
    assert "targetSlotsPerReplica must be a whole number from 1 to 100" in result.stderr


def test_rejects_reserved_slot_metric_label() -> None:
    """Extra matchers cannot replace the labels that scope the query to this worker."""
    result = _helm_template(
        _ENABLED, _SLOTS_ENABLED, _EXTERNAL_PROMETHEUS, f"{_SLOTS}.prometheus.metricsLabels.pod=x"
    )

    assert result.returncode != 0
    assert 'cannot override reserved label "pod"' in result.stderr


def test_rejects_unknown_queue_types() -> None:
    """A typo in queueTypes fails the render instead of producing a trigger KEDA rejects."""
    result = _helm_template(
        _ENABLED, "temporal.configManagerWorker.autoscaling.queueTypes=workflow\\,nexus"
    )

    assert result.returncode != 0
    assert "queueTypes may contain only workflow and activity" in result.stderr
