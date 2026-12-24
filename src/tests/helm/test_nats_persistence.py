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
"""Helm rendering contracts for the bundled-NATS StatefulSet migration and the
opt-in `nautobotNats.persistence` volumeClaimTemplate. See issue #676.
"""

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
_NATS_STATEFULSET = f"{_RELEASE}-nv-config-manager-nats"
_NATS_HEADLESS_SERVICE = f"{_NATS_STATEFULSET}-headless"
_NATS_CLIENT_SERVICE = _NATS_STATEFULSET

_NATS_BASE = (
    "nautobotNats.enabled=true",
    "externalServices.nats.authMethod=password",
    # Nautobot off keeps the rendered manifest set minimal; the Nautobot
    # workload is exercised by sibling tests.
    "nautobot.enabled=false",
)


def _render(*set_args: str, release: str = _RELEASE) -> list[dict[str, Any]]:
    """Render `templates/nautobot.yaml` and parse it in strict mode."""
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
        "--show-only",
        "templates/nautobot.yaml",
    ]
    for set_arg in set_args:
        command += ["--set", set_arg]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _find(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    for doc in docs:
        if doc.get("kind") == kind and doc["metadata"]["name"] == name:
            return doc
    return None


def _volume(workload: dict[str, Any], name: str) -> dict[str, Any] | None:
    for volume in workload["spec"]["template"]["spec"].get("volumes") or []:
        if volume["name"] == name:
            return volume
    return None


def test_nats_workload_is_a_statefulset_bound_to_the_headless_service() -> None:
    """The NATS workload renders as a StatefulSet whose `serviceName` names the
    accompanying headless Service — required by Kubernetes for StatefulSet
    plumbing."""
    docs = _render(*_NATS_BASE)

    statefulset = _find(docs, "StatefulSet", _NATS_STATEFULSET)
    assert statefulset is not None
    assert statefulset["spec"]["serviceName"] == _NATS_HEADLESS_SERVICE
    assert _find(docs, "Deployment", _NATS_STATEFULSET) is None


def test_headless_and_client_services_select_the_same_pods() -> None:
    """The chart emits a headless Service for StatefulSet DNS and a ClusterIP
    Service for client traffic. Both select on the same `{name, instance}` pair
    so NATS clients and the StatefulSet see the same pod set."""
    docs = _render(*_NATS_BASE)

    headless = _find(docs, "Service", _NATS_HEADLESS_SERVICE)
    client = _find(docs, "Service", _NATS_CLIENT_SERVICE)
    assert headless is not None and client is not None

    assert headless["spec"]["clusterIP"] == "None"
    assert headless["spec"]["publishNotReadyAddresses"] is True
    assert headless["spec"]["selector"] == client["spec"]["selector"]


def test_default_mounts_data_from_emptydir_and_emits_no_volumeclaimtemplate() -> None:
    """With `persistence.enabled=false` (the default) the StatefulSet mounts
    `data` from an `emptyDir` and emits no `volumeClaimTemplates` block —
    keeping the lightweight-eval install path free of PVC provisioning."""
    docs = _render(*_NATS_BASE)
    statefulset = _find(docs, "StatefulSet", _NATS_STATEFULSET)
    assert statefulset is not None

    data_volume = _volume(statefulset, "data")
    assert data_volume == {"name": "data", "emptyDir": {}}
    assert statefulset["spec"].get("volumeClaimTemplates") in (None, [])


def test_opt_in_moves_data_to_volumeclaimtemplate_with_configured_knobs() -> None:
    """With `persistence.enabled=true` the StatefulSet replaces the `data`
    emptyDir with a per-pod volumeClaimTemplate carrying the configured access
    mode, storage class, and size. The controller provisions one PVC per
    ordinal, surviving pod replaces without the operator managing PVCs."""
    docs = _render(
        *_NATS_BASE,
        "nautobotNats.persistence.enabled=true",
        "nautobotNats.persistence.storageClass=gp3",
        "nautobotNats.persistence.size=20Gi",
    )
    statefulset = _find(docs, "StatefulSet", _NATS_STATEFULSET)
    assert statefulset is not None

    assert _volume(statefulset, "data") is None
    templates = statefulset["spec"]["volumeClaimTemplates"]
    assert len(templates) == 1
    data_template = templates[0]
    assert data_template["metadata"]["name"] == "data"
    assert data_template["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert data_template["spec"]["storageClassName"] == "gp3"
    assert data_template["spec"]["resources"]["requests"]["storage"] == "20Gi"


def test_opt_in_without_storage_class_leaves_cluster_default() -> None:
    """An unset `storageClass` omits `spec.storageClassName` from the
    volumeClaimTemplate, letting the cluster's default StorageClass bind."""
    docs = _render(*_NATS_BASE, "nautobotNats.persistence.enabled=true")
    statefulset = _find(docs, "StatefulSet", _NATS_STATEFULSET)
    assert statefulset is not None
    data_template = statefulset["spec"]["volumeClaimTemplates"][0]
    assert "storageClassName" not in data_template["spec"]
    # Default size is 20Gi — above jetstream.maxFile (10G) for WAL headroom.
    assert data_template["spec"]["resources"]["requests"]["storage"] == "20Gi"


def test_volumeclaimtemplate_labels_exclude_chart_version() -> None:
    """The volumeClaimTemplate's labels must stay stable across chart versions
    — Kubernetes rejects any mutation to `spec.volumeClaimTemplates` on an
    existing StatefulSet, so chart-version labels (`helm.sh/chart`,
    `app.kubernetes.io/version`) would fail every upgrade across a bump."""
    docs = _render(*_NATS_BASE, "nautobotNats.persistence.enabled=true")
    statefulset = _find(docs, "StatefulSet", _NATS_STATEFULSET)
    assert statefulset is not None
    labels = statefulset["spec"]["volumeClaimTemplates"][0]["metadata"]["labels"]
    assert "helm.sh/chart" not in labels
    assert "app.kubernetes.io/version" not in labels
    assert "app.kubernetes.io/managed-by" not in labels
    assert "app.kubernetes.io/part-of" not in labels
    assert set(labels) == {
        "app.kubernetes.io/name",
        "app.kubernetes.io/instance",
        "app.kubernetes.io/component",
    }
    assert labels["app.kubernetes.io/component"] == "nats"


def test_statefulset_name_capped_at_52_chars_and_keeps_nats_suffix() -> None:
    """The StatefulSet controller's `controller-revision-hash` label is
    `<sts-name>-<10-char-hash>`; label values cap at 63 chars, so the
    StatefulSet name must stay at 52 or fewer. A longer name silently
    prevents the controller from creating pods at all. The cap must shorten
    the fullname front and keep the `-nats` suffix — a naive `trunc 52` on
    `<fullname>-nats` chops off `-nats` on long release names, leaving the
    workload with no NATS-specific marker and the PVC named
    `data-<fullname>-0` instead of `data-<fullname>-nats-0`. Exercise with
    a 34-char release so the composite is 57 chars untruncated."""
    long_release = "longreleaseforwhichtruncationkicks"  # 34 chars
    docs = _render(*_NATS_BASE, release=long_release)
    stsets = [doc for doc in docs if doc.get("kind") == "StatefulSet"]
    assert len(stsets) == 1
    sts_name = stsets[0]["metadata"]["name"]
    assert len(sts_name) <= 52, f"StatefulSet name {sts_name!r} is {len(sts_name)} chars"
    assert sts_name.endswith("-nats"), f"StatefulSet name {sts_name!r} lost the -nats suffix"


def test_headless_service_name_matches_statefulset_servicename() -> None:
    """The headless Service name and the StatefulSet's `serviceName` field must
    match exactly — the StatefulSet controller uses `serviceName` to resolve
    the governing Service, and a mismatch (from independent truncation of
    `<fullname>-nats-headless` past the 63-char DNS label limit) would
    silently leave pods without stable DNS."""
    long_release = "longreleaseforwhichtruncationkicks"
    docs = _render(*_NATS_BASE, release=long_release)
    stsets = [doc for doc in docs if doc.get("kind") == "StatefulSet"]
    assert len(stsets) == 1
    statefulset = stsets[0]
    service_name = statefulset["spec"]["serviceName"]
    assert len(service_name) <= 63
    assert _find(docs, "Service", service_name) is not None


def test_headless_service_name_distinct_from_client_service_name() -> None:
    """A 40-char release pushes `$natsName` to 63 chars (the default fullname
    cap). Appending `-headless` and `trunc 63` on that `$natsName` would strip
    the suffix back to `$natsName` and collapse the headless and client
    Services onto one name — the chart would then emit two Services with the
    same name, failing the install."""
    long_release = "a" * 40
    docs = _render(*_NATS_BASE, release=long_release)
    services = [doc["metadata"]["name"] for doc in docs if doc.get("kind") == "Service"]
    assert len(services) == len(set(services)), f"duplicate Service names: {services}"
    stsets = [doc for doc in docs if doc.get("kind") == "StatefulSet"]
    assert len(stsets) == 1
    headless_name = stsets[0]["spec"]["serviceName"]
    assert headless_name.endswith("-headless"), (
        f"headless Service name {headless_name!r} lost the -headless suffix"
    )


def test_storage_class_name_is_quoted() -> None:
    """A `storageClass` value that YAML would read as another type (e.g. the
    string `"true"`) must render as a quoted string, or the PVC API rejects
    the claim template."""
    docs = _render(
        *_NATS_BASE,
        "nautobotNats.persistence.enabled=true",
        "nautobotNats.persistence.storageClass=true",
    )
    statefulset = _find(docs, "StatefulSet", _NATS_STATEFULSET)
    assert statefulset is not None
    class_name = statefulset["spec"]["volumeClaimTemplates"][0]["spec"]["storageClassName"]
    assert class_name == "true"
    assert isinstance(class_name, str)
