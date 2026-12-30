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
"""Helm rendering contracts for the opt-in bundled-NATS JetStream persistence
(`nautobotNats.persistence`). See issue #676.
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
_NATS_DEPLOYMENT = f"{_RELEASE}-nv-config-manager-nats"
_NATS_PVC = f"{_NATS_DEPLOYMENT}-data"

_NATS_BASE = (
    "nautobotNats.enabled=true",
    "externalServices.nats.authMethod=password",
    # Nautobot off keeps the rendered manifest set minimal; the Nautobot
    # workload is exercised by the sibling test.
    "nautobot.enabled=false",
)


def _skip_if_helm_unavailable() -> None:
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")


def _render(*set_args: str) -> list[dict[str, Any]]:
    """Render `templates/nautobot.yaml` and parse it in strict mode."""
    _skip_if_helm_unavailable()

    command = [
        "helm",
        "template",
        _RELEASE,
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


def _nats_data_volume(deployment: dict[str, Any]) -> dict[str, Any]:
    for volume in deployment["spec"]["template"]["spec"]["volumes"]:
        if volume["name"] == "data":
            return volume
    pytest.fail("NATS Deployment is missing a `data` volume")


def test_default_keeps_emptydir_and_emits_no_pvc() -> None:
    """With `persistence.enabled=false` (the default) the NATS data volume stays
    `emptyDir`, no PersistentVolumeClaim is emitted, and the Deployment carries
    no `strategy` block — byte-identical to the chart before this feature."""
    docs = _render(*_NATS_BASE)

    deployment = _find(docs, "Deployment", _NATS_DEPLOYMENT)
    assert deployment is not None
    assert _nats_data_volume(deployment) == {"name": "data", "emptyDir": {}}
    assert "strategy" not in deployment["spec"]
    assert _find(docs, "PersistentVolumeClaim", _NATS_PVC) is None


def test_opt_in_swaps_volume_adds_pvc_and_forces_recreate_strategy() -> None:
    """With `persistence.enabled=true` the NATS Deployment mounts `data` from a
    PersistentVolumeClaim, the chart emits the matching PVC with the configured
    storage class and size, and the Deployment switches to `strategy: Recreate`.
    Two failure modes a RollingUpdate would hit are both real on this chart:
    (a) different-node scheduling — the new pod hangs on a multi-attach error
    while the single-replica rollout never removes the old pod, so the upgrade
    stalls; (b) same-node co-scheduling under `ReadWriteOnce` — two NATS
    servers write to `/data/jetstream` concurrently and corrupt the store."""
    docs = _render(
        *_NATS_BASE,
        "nautobotNats.persistence.enabled=true",
        "nautobotNats.persistence.storageClass=gp3",
        "nautobotNats.persistence.size=30Gi",
    )

    deployment = _find(docs, "Deployment", _NATS_DEPLOYMENT)
    assert deployment is not None
    assert _nats_data_volume(deployment) == {
        "name": "data",
        "persistentVolumeClaim": {"claimName": _NATS_PVC},
    }
    assert deployment["spec"]["strategy"] == {"type": "Recreate"}

    pvc = _find(docs, "PersistentVolumeClaim", _NATS_PVC)
    assert pvc is not None
    assert pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert pvc["spec"]["storageClassName"] == "gp3"
    assert pvc["spec"]["resources"]["requests"]["storage"] == "30Gi"
    # Both retention annotations: `resource-policy: keep` covers Helm
    # uninstall and redeploy-without-persistence; `sync-options: Prune=false`
    # covers an Argo CD sync-prune that `resource-policy` does not block.
    assert pvc["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"
    assert pvc["metadata"]["annotations"]["argocd.argoproj.io/sync-options"] == "Prune=false"


def test_opt_in_without_storage_class_leaves_cluster_default() -> None:
    """An unset `storageClass` omits `spec.storageClassName`, letting the
    cluster's default StorageClass bind the claim."""
    docs = _render(*_NATS_BASE, "nautobotNats.persistence.enabled=true")
    pvc = _find(docs, "PersistentVolumeClaim", _NATS_PVC)
    assert pvc is not None
    assert "storageClassName" not in pvc["spec"]
    # Default size is 20Gi — above jetstream.maxFile (10G) for WAL headroom.
    assert pvc["spec"]["resources"]["requests"]["storage"] == "20Gi"


def test_storage_class_name_is_quoted() -> None:
    """A `storageClass` value that YAML would read as another type (e.g. the
    string `"true"`) must render as a quoted string, or the PVC API rejects
    the claim template."""
    docs = _render(
        *_NATS_BASE,
        "nautobotNats.persistence.enabled=true",
        "nautobotNats.persistence.storageClass=true",
    )
    pvc = _find(docs, "PersistentVolumeClaim", _NATS_PVC)
    assert pvc is not None
    class_name = pvc["spec"]["storageClassName"]
    assert class_name == "true"
    assert isinstance(class_name, str)


def test_rejects_unsupported_access_mode() -> None:
    """ReadWriteMany/ReadOnlyMany make concurrent multi-pod attach possible,
    and concurrent writers on the same JetStream store corrupt it. The chart
    `fail`s at render time rather than letting the operator discover the
    problem under production load. This check is scoped to the access-mode
    string only — a StorageClass whose backend is unsafe for JetStream (NFS,
    other network filesystems that don't provide single-node POSIX fsync
    durability) still passes the check when the access mode is
    `ReadWriteOnce`; operators are responsible for picking a CSI backend
    whose fsync semantics match what JetStream needs."""
    _skip_if_helm_unavailable()
    for bad in ("ReadWriteMany", "ReadOnlyMany"):
        result = subprocess.run(
            [
                "helm",
                "template",
                _RELEASE,
                str(_CHART_DIR),
                "--values",
                str(_CHART_DIR / "values-ci.yaml"),
                "--show-only",
                "templates/nautobot.yaml",
                "--set",
                "nautobotNats.enabled=true",
                "--set",
                "externalServices.nats.authMethod=password",
                "--set",
                "nautobot.enabled=false",
                "--set",
                "nautobotNats.persistence.enabled=true",
                "--set",
                f"nautobotNats.persistence.accessMode={bad}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0, f"render unexpectedly succeeded for {bad!r}"
        assert "ReadWriteOnce or ReadWriteOncePod" in result.stderr, result.stderr


def test_missing_persistence_key_renders_default_off_path() -> None:
    """A `helm upgrade --reuse-values` from a release predating this chart
    carries forward values with no `persistence` key at all. The template's
    nil-safe guard (`(.Values.nautobotNats.persistence).enabled`) must treat
    that as off: NATS stays on `emptyDir`, no PVC is emitted, and no `strategy`
    override fires. Without the parens the chained selector panics."""
    docs = _render(*_NATS_BASE, "nautobotNats.persistence=null")

    deployment = _find(docs, "Deployment", _NATS_DEPLOYMENT)
    assert deployment is not None
    assert _nats_data_volume(deployment) == {"name": "data", "emptyDir": {}}
    assert "strategy" not in deployment["spec"]
    assert _find(docs, "PersistentVolumeClaim", _NATS_PVC) is None


def test_global_deployment_strategy_does_not_override_recreate_when_persistence_on() -> None:
    """A chart-wide `global.deploymentStrategy: RollingUpdate` must not override
    NATS's forced `Recreate` when persistence is on — a rolling update over a
    ReadWriteOnce claim would otherwise start a second server on the same
    store."""
    docs = _render(
        *_NATS_BASE,
        "nautobotNats.persistence.enabled=true",
        "global.deploymentStrategy.type=RollingUpdate",
        "global.deploymentStrategy.rollingUpdate.maxSurge=50%",
        "global.deploymentStrategy.rollingUpdate.maxUnavailable=0",
    )
    deployment = _find(docs, "Deployment", _NATS_DEPLOYMENT)
    assert deployment is not None
    assert deployment["spec"]["strategy"] == {"type": "Recreate"}
