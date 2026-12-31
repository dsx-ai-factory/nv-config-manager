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
"""Helm rendering contracts for KEDA autoscaling of the render-service consumers."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_TEMPLATE = "templates/render-service-scaledobject.yaml"
_DEVICE = "renderService.autoscaling.consumers.device"
# 3000000000 overflows the HPA's int32 fields; 2**63 overflows `int`, which returns 0.
_OVERSIZED = ["3000000000", "9223372036854775808"]
_DNS_SUBDOMAIN = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*")


def _helm_template(*set_args: str, release: str = "test") -> subprocess.CompletedProcess[str]:
    """Render the ScaledObjects with the CI and observability values and any ``--set`` overrides.

    The observability values turn render-service autoscaling on against the in-cluster
    Prometheus, as an observability-enabled install does.
    """
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    command = [
        "helm",
        "template",
        release,
        str(_CHART_DIR),
        "--values",
        str(_CHART_DIR / "values-ci.yaml"),
        "--values",
        str(_CHART_DIR / "values-observability.yaml"),
        "--show-only",
        _TEMPLATE,
    ]
    for set_arg in set_args:
        command += ["--set", set_arg]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def _scaled_objects(*set_args: str, release: str = "test") -> dict[str, dict[str, Any]]:
    """Render the chart and return its ScaledObjects keyed by consumer type."""
    result = _helm_template(*set_args, release=release)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    docs = [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]
    return {
        doc["metadata"]["name"].rsplit("-consumer-", 1)[1]: doc
        for doc in docs
        if doc.get("kind") == "ScaledObject"
    }


def _device(*set_args: str, release: str = "test") -> dict[str, Any]:
    """Return the device consumer's ScaledObject."""
    return _scaled_objects(*set_args, release=release)["device"]


def _behavior(scaled_object: dict[str, Any]) -> dict[str, Any]:
    return scaled_object["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["behavior"]


def _rejected(message: str, *set_args: str) -> None:
    """Assert the render fails with ``message`` on stderr."""
    result = _helm_template(*set_args)
    assert result.returncode != 0
    assert message in result.stderr, result.stderr


def test_values_render_as_configured() -> None:
    """The configured consumers render with their replica bounds, threshold and HPA behavior."""
    scaled_objects = _scaled_objects()

    assert set(scaled_objects) == {"device", "nautobot"}
    device = scaled_objects["device"]
    assert device["spec"]["minReplicaCount"] == 1
    assert device["spec"]["maxReplicaCount"] == 2
    [trigger] = device["spec"]["triggers"]
    assert trigger["metadata"]["threshold"] == "10"
    assert "name" not in device["spec"]["advanced"]["horizontalPodAutoscalerConfig"]
    assert _behavior(device)["scaleDown"] == {
        "stabilizationWindowSeconds": 300,
        "policies": [
            {"type": "Percent", "value": 50, "periodSeconds": 60},
            {"type": "Pods", "value": 5, "periodSeconds": 60},
        ],
        "selectPolicy": "Min",
    }


@pytest.mark.parametrize("direction", ["scaleUp", "scaleDown"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("percent", "0"),
        ("percent", "-10"),
        ("pods", "0"),
        ("pods", "-1"),
        ("pods", "1.5"),
        ("periodSeconds", "0"),
        ("periodSeconds", "1801"),
        ("periodSeconds", "3600"),
        ("periodSeconds", "2m"),
        *((field, value) for field in ("percent", "pods", "periodSeconds") for value in _OVERSIZED),
    ],
)
def test_rejects_invalid_scaling_policy(direction: str, field: str, value: str) -> None:
    """A policy Kubernetes would reject fails the render, or KEDA never creates the HPA."""
    _rejected(
        f"behavior.{direction}.policies.{field} must be a positive whole number",
        f"{_DEVICE}.behavior.{direction}.policies.{field}={value}",
    )


def test_scaling_policies_are_emitted_as_set() -> None:
    """Valid policy values, including the 1800-second period limit, reach the HPA unchanged."""
    prefix = f"{_DEVICE}.behavior.scaleUp.policies"
    device = _device(f"{prefix}.percent=25", f"{prefix}.pods=2", f"{prefix}.periodSeconds=1800")

    assert _behavior(device)["scaleUp"]["policies"] == [
        {"type": "Percent", "value": 25, "periodSeconds": 1800},
        {"type": "Pods", "value": 2, "periodSeconds": 1800},
    ]


@pytest.mark.parametrize("direction", ["scaleUp", "scaleDown"])
@pytest.mark.parametrize("value", ["-1", "3601", "1.5", "5m", "99999999999999999999"])
def test_rejects_invalid_stabilization_window(direction: str, value: str) -> None:
    """A window outside 0 to 3600 whole seconds fails the render."""
    _rejected(
        f"behavior.{direction}.stabilizationWindowSeconds must be a whole number of seconds",
        f"{_DEVICE}.behavior.{direction}.stabilizationWindowSeconds={value}",
    )


def test_zero_stabilization_window_is_kept() -> None:
    """An explicit 0 means scale down at once; it must not fall back to the 300-second default."""
    device = _device(f"{_DEVICE}.behavior.scaleDown.stabilizationWindowSeconds=0")

    assert _behavior(device)["scaleDown"]["stabilizationWindowSeconds"] == 0


@pytest.mark.parametrize("value", ["-1", "1.5", "two", *_OVERSIZED])
def test_rejects_invalid_min_replicas(value: str) -> None:
    _rejected("minReplicas must be a whole number of 0 or more", f"{_DEVICE}.minReplicas={value}")


def test_scale_to_zero_is_allowed() -> None:
    """minReplicas 0 stays 0, and the scale-from-zero settings render with it."""
    device = _device(f"{_DEVICE}.minReplicas=0")

    assert device["spec"]["minReplicaCount"] == 0
    assert device["spec"]["pollingInterval"] == 30
    assert device["spec"]["cooldownPeriod"] == 300


@pytest.mark.parametrize("value", ["0", "-1", "2.5", *_OVERSIZED])
def test_rejects_invalid_max_replicas(value: str) -> None:
    _rejected("maxReplicas must be a positive whole number", f"{_DEVICE}.maxReplicas={value}")


def test_rejects_max_replicas_below_min_replicas() -> None:
    _rejected(
        "maxReplicas (2) must be at least minReplicas (3)",
        f"{_DEVICE}.minReplicas=3",
        f"{_DEVICE}.maxReplicas=2",
    )


@pytest.mark.parametrize("value", ["0", "0.0", "-5", "ten"])
def test_rejects_invalid_target_pending_per_pod(value: str) -> None:
    _rejected(
        "targetPendingPerPod must be a positive number", f"{_DEVICE}.targetPendingPerPod={value}"
    )


@pytest.mark.parametrize(("value", "threshold"), [("25", "25"), ("2.5", "2.5")])
def test_target_pending_per_pod_is_emitted_as_set(value: str, threshold: str) -> None:
    """The Prometheus scaler's threshold is a decimal, so fractions pass through too."""
    [trigger] = _device(f"{_DEVICE}.targetPendingPerPod={value}")["spec"]["triggers"]

    assert trigger["metadata"]["threshold"] == threshold


def test_consumer_without_behavior_renders_defaults() -> None:
    """A consumer enabled without behavior settings gets the template's defaults, not an error."""
    template = _scaled_objects("renderService.autoscaling.consumers.template.enabled=true")[
        "template"
    ]

    assert template["spec"]["minReplicaCount"] == 1
    assert template["spec"]["maxReplicaCount"] == 10
    assert _behavior(template)["scaleUp"]["policies"] == [
        {"type": "Percent", "value": 100, "periodSeconds": 15},
        {"type": "Pods", "value": 10, "periodSeconds": 15},
    ]


@pytest.mark.parametrize("release", ["kiwi-platform-a-much-longer-release-name", "x" * 40])
def test_hpa_name_fits_kedas_limit_for_long_release_names(release: str) -> None:
    """KEDA's webhook rejects HPA names over 63 characters, which keda-hpa-<name> exceeds here."""
    for consumer, scaled_object in _scaled_objects(release=release).items():
        name = scaled_object["metadata"]["name"]
        hpa = scaled_object["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["name"]
        assert len(f"keda-hpa-{name}") > 63, consumer
        assert len(hpa) <= 63
        assert hpa.startswith("keda-hpa-")
        assert _DNS_SUBDOMAIN.fullmatch(hpa), hpa


def test_shortened_hpa_names_stay_unique() -> None:
    """Two releases whose consumer names share the kept prefix still get different HPAs."""

    def hpa(release: str) -> str:
        device = _device(release=release)
        return device["spec"]["advanced"]["horizontalPodAutoscalerConfig"]["name"]

    assert hpa("kiwi-platform-shared-prefix-for-both-releases-a") != hpa(
        "kiwi-platform-shared-prefix-for-both-releases-b"
    )
