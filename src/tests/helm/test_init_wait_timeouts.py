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
"""Init containers that wait for a service must time out each connection attempt.

Without ``nc -w`` or ``wget -T``, one attempt to an address that drops packets
blocks for the kernel's TCP connect timeout (about 2 minutes) before the wait
loop retries.
"""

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
_PROBE = re.compile(r"\buntil (?P<tool>nc|wget) (?P<args>[^;|\n]*)")
# A timeout of 0 disables the limit, so require the exact values.
_TIMEOUT = {"nc": re.compile(r"(^|\s)-w 5(\s|$)"), "wget": re.compile(r"(^|\s)-T 10(\s|$)")}
_WAIT_CONTAINERS = {
    "wait-for-frontend",
    "wait-for-nats",
    "wait-for-nautobot",
    "wait-for-postgres",
    "wait-for-redis",
    "wait-postgres",
    "wait-redis",
}


@pytest.fixture(scope="module")
def wait_probes() -> list[tuple[str, str, str, str]]:
    """Return (workload, container, tool, arguments) for every rendered wait probe."""
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    command = ["helm", "template", "test", str(_CHART_DIR)]
    command += ["--values", str(_CHART_DIR / "values-ci.yaml")]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")

    yaml = YAML(typ="safe", pure=True)
    # The Nautobot celery Deployments render app.kubernetes.io/component twice.
    yaml.allow_duplicate_keys = True
    probes = []
    for doc in yaml.load_all(io.StringIO(result.stdout)):
        for container in _init_containers(doc):
            script = "\n".join([*container.get("command", []), *container.get("args", [])])
            for match in _PROBE.finditer(script):
                workload = f"{doc['kind']}/{doc['metadata']['name']}"
                probes.append((workload, container["name"], match["tool"], match["args"]))
    return probes


def _init_containers(doc: Any) -> list[dict[str, Any]]:
    """Return the init containers of a workload, or nothing for other resources."""
    if not isinstance(doc, dict):
        return []
    spec = doc.get("spec") or {}
    if doc.get("kind") == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    template = spec.get("template") if isinstance(spec, dict) else None
    pod = template.get("spec") if isinstance(template, dict) else None
    return (pod or {}).get("initContainers") or []


def test_every_wait_container_is_checked(wait_probes: list[tuple[str, str, str, str]]) -> None:
    assert {container for _, container, _, _ in wait_probes} == _WAIT_CONTAINERS


def test_wait_probes_limit_each_attempt(wait_probes: list[tuple[str, str, str, str]]) -> None:
    unbounded = [probe for probe in wait_probes if not _TIMEOUT[probe[2]].search(probe[3])]
    assert unbounded == []
