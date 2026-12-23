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
"""Helm rendering tests for the health-check echo container probes.

The probes are rendered by the ``nv-config-manager.probe`` helper from the
``GET /`` handler on port 8080 plus ``gateway.healthChecks.probes``. http-echo answers
``OK`` on every path. Helper semantics (merge, replace, ``null``) are covered by
``test_dhcp_probes.py``.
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
_ECHO = {"path": "/", "port": 8080}


def _render(*set_args: str, chart_dir: Path = _CHART_DIR) -> list[dict[str, Any]]:
    """Render the health-check template with values-ci.yaml, or skip if unrenderable."""
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (chart_dir / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    command = [
        "helm",
        "template",
        "test",
        str(chart_dir),
        "--values",
        str(chart_dir / "values-ci.yaml"),
        "--show-only",
        "templates/health-check-service.yaml",
    ]
    for set_arg in set_args:
        command += ["--set", set_arg]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _probe(docs: list[dict[str, Any]], kind: str) -> Any:
    """Return the rendered ``<kind>Probe`` of the health-check container, or None."""
    for doc in docs:
        if doc.get("kind") == "Deployment" and doc["metadata"]["name"] == "health-check":
            container = doc["spec"]["template"]["spec"]["containers"][0]
            return container.get(f"{kind}Probe")
    raise AssertionError("health-check Deployment not rendered")


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("liveness", {"periodSeconds": 10, "timeoutSeconds": 3, "failureThreshold": 3}),
        ("readiness", {"periodSeconds": 5, "timeoutSeconds": 3, "failureThreshold": 3}),
        ("startup", {"periodSeconds": 2, "timeoutSeconds": 3, "failureThreshold": 15}),
    ],
)
def test_default_probes_hit_the_echo_listener(kind: str, expected: dict[str, Any]) -> None:
    assert _probe(_render(), kind) == {"httpGet": _ECHO, **expected}


def test_timing_override_keeps_the_default_handler() -> None:
    docs = _render("gateway.healthChecks.probes.liveness.failureThreshold=6")
    liveness = _probe(docs, "liveness")
    assert liveness["failureThreshold"] == 6
    assert liveness["httpGet"] == _ECHO
    assert _probe(docs, "readiness")["failureThreshold"] == 3


@pytest.mark.parametrize("kind", ["liveness", "readiness", "startup"])
def test_missing_probes_map_keeps_the_chart_default_timings(kind: str) -> None:
    """``helm upgrade --reuse-values`` from an older chart leaves the map unset.

    Without defaults the helper would render bare handlers with Kubernetes'
    1s timeout instead of the chart's timings.
    """
    assert _probe(_render("gateway.healthChecks.probes=null"), kind) == _probe(_render(), kind)


@pytest.mark.parametrize("kind", ["liveness", "readiness", "startup"])
def test_null_entry_keeps_the_probe_with_chart_defaults(kind: str) -> None:
    """Nulling a whole entry does not omit the probe; only ``enabled: false`` does."""
    assert _probe(_render(f"gateway.healthChecks.probes.{kind}=null"), kind) == _probe(
        _render(), kind
    )


@pytest.mark.parametrize("kind", ["liveness", "readiness", "startup"])
def test_null_entry_kept_by_a_reuse_values_upgrade_gets_the_chart_defaults(
    kind: str, tmp_path: Path
) -> None:
    """``--reuse-values`` after installing with ``gateway.healthChecks.probes.<kind>=null``.

    Helm drops a null only where the chart's values have the key. The upgrade
    merges the stored null over the previous values, which the null already
    removed the entry from, so it reaches the marked map. A chart copy without
    the entry reproduces that.
    """
    chart_dir = tmp_path / "helm"
    shutil.copytree(_CHART_DIR, chart_dir)
    yaml = YAML()
    values_path = chart_dir / "values.yaml"
    values = yaml.load(values_path)
    del values["gateway"]["healthChecks"]["probes"][kind]
    yaml.dump(values, values_path)
    docs = _render(f"gateway.healthChecks.probes.{kind}=null", chart_dir=chart_dir)
    assert _probe(docs, kind) == _probe(_render(), kind)


# ``--reuse-values`` from an older chart renders with that chart's values, which
# have no ``gateway.healthChecks.probes``. ``helm template`` always merges in this
# chart's values.yaml, so the older map is reproduced by nulling the chart's keys.
_OLDER_RELEASE_MAP = ("gateway.healthChecks.probes.chartDefaults=null",)


def test_partial_probes_map_from_an_older_release_gets_the_missing_defaults() -> None:
    """``--reuse-values --set gateway.healthChecks.probes.liveness.failureThreshold=6``."""
    docs = _render(
        *_OLDER_RELEASE_MAP,
        "gateway.healthChecks.probes.readiness=null",
        "gateway.healthChecks.probes.startup=null",
        "gateway.healthChecks.probes.liveness.enabled=null",
        "gateway.healthChecks.probes.liveness.periodSeconds=null",
        "gateway.healthChecks.probes.liveness.timeoutSeconds=null",
        "gateway.healthChecks.probes.liveness.failureThreshold=6",
    )
    defaults = _render()
    assert _probe(docs, "readiness") == _probe(defaults, "readiness")
    assert _probe(docs, "startup") == _probe(defaults, "startup")
    assert _probe(docs, "liveness") == {**_probe(defaults, "liveness"), "failureThreshold": 6}


def test_enabling_a_probe_on_an_older_release_upgrade_keeps_the_default_timings() -> None:
    """``--reuse-values --set gateway.healthChecks.probes.startup.enabled=true``."""
    docs = _render(
        *_OLDER_RELEASE_MAP,
        "gateway.healthChecks.probes.liveness=null",
        "gateway.healthChecks.probes.readiness=null",
        "gateway.healthChecks.probes.startup.periodSeconds=null",
        "gateway.healthChecks.probes.startup.timeoutSeconds=null",
        "gateway.healthChecks.probes.startup.failureThreshold=null",
    )
    defaults = _render()
    assert all(_probe(docs, k) == _probe(defaults, k) for k in ("liveness", "readiness", "startup"))


@pytest.mark.parametrize(
    ("kind", "period_seconds"), [("liveness", 10), ("readiness", 5), ("startup", 2)]
)
def test_null_still_drops_a_default_timing_field(kind: str, period_seconds: int) -> None:
    """Holds because values.yaml marks the map with ``chartDefaults``, so nothing is filled."""
    probe = _probe(_render(f"gateway.healthChecks.probes.{kind}.timeoutSeconds=null"), kind)
    assert "timeoutSeconds" not in probe
    assert probe["periodSeconds"] == period_seconds


@pytest.mark.parametrize("kind", ["liveness", "readiness", "startup"])
def test_enabled_false_omits_only_that_probe(kind: str) -> None:
    docs = _render(f"gateway.healthChecks.probes.{kind}.enabled=false")
    assert _probe(docs, kind) is None
    others = {"liveness", "readiness", "startup"} - {kind}
    assert all(_probe(docs, other) is not None for other in others)
