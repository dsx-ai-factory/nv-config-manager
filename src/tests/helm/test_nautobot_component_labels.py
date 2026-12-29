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
"""Helm rendering contracts for the `nv-config-manager.nautobot.labels` helper's
optional `component` override and the one-key-per-Deployment outcome it enables
in `templates/nautobot.yaml`. See issue #668.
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
_NAUTOBOT_PREFIX = f"{_RELEASE}-nv-config-manager-nautobot"


def _render(*set_args: str) -> str:
    """Render the chart with the CI values plus any ``--set`` overrides and return raw YAML."""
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
    ]
    for set_arg in set_args:
        command += ["--set", set_arg]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    return result.stdout


def _parse_strict(raw: str) -> list[dict[str, Any]]:
    """Parse rendered YAML in strict mode — raises on duplicate keys."""
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(raw)) if isinstance(doc, dict)]


def _find(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any] | None:
    """Return the rendered resource with the given kind and name, if any."""
    for doc in docs:
        if doc.get("kind") == kind and doc["metadata"]["name"] == name:
            return doc
    return None


def test_nautobot_yaml_renders_without_duplicate_keys() -> None:
    raw = _render("nautobot.enabled=true", "nautobot.celery.enabled=true")
    _parse_strict(raw)


def test_celery_deployment_carries_only_the_celery_component_label() -> None:
    docs = _parse_strict(_render("nautobot.enabled=true", "nautobot.celery.enabled=true"))
    celery = _find(docs, "Deployment", f"{_NAUTOBOT_PREFIX}-celery")
    assert celery is not None
    assert celery["metadata"]["labels"].get("app.kubernetes.io/component") == "celery"


def test_celery_beat_deployment_carries_only_the_celery_beat_component_label() -> None:
    docs = _parse_strict(
        _render(
            "nautobot.enabled=true",
            "nautobot.celery.enabled=true",
            "nautobot.celery.workers.beat.enabled=true",
        )
    )
    beat = _find(docs, "Deployment", f"{_NAUTOBOT_PREFIX}-celery-beat")
    assert beat is not None
    assert beat["metadata"]["labels"].get("app.kubernetes.io/component") == "celery-beat"


def test_nautobot_service_still_carries_the_default_component_label() -> None:
    """Callers that pass the chart context directly still receive `component: nautobot` —
    backward-compatible for the nine other `nautobot.labels` call sites."""
    docs = _parse_strict(_render("nautobot.enabled=true"))
    service = _find(docs, "Service", _NAUTOBOT_PREFIX)
    assert service is not None
    assert service["metadata"]["labels"].get("app.kubernetes.io/component") == "nautobot"
