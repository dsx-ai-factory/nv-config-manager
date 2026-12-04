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
"""Render hooks in dependency order for Helm and Argo CD."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm"


def test_config_store_migration_precedes_template_updater() -> None:
    """Rendering requires the new schema, so the updater must follow the migration.

    The config-store API pod migrates in an init container, so it is not Ready
    until the schema is at head. The updater is a post-install/post-upgrade hook,
    which Helm with --wait and Argo CD (PostSync) run after that rollout.
    """
    if shutil.which("helm") is None or not (CHART / "charts").is_dir():
        pytest.skip("helm and vendored chart dependencies are required")
    result = subprocess.run(
        ["helm", "template", "test", str(CHART), "--values", str(CHART / "values-ci.yaml")],
        capture_output=True,
        text=True,
        check=True,
    )
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    (api,) = (
        doc["spec"]["template"]["spec"]
        for doc in docs
        if doc.get("kind") == "Deployment" and doc["metadata"]["name"].endswith("config-store-api")
    )
    assert [
        container["name"]
        for container in api["initContainers"]
        if container.get("command", [])[:1] == ["alembic"] and "upgrade" in container["command"]
    ] == ["migrate"]
    (updater,) = (
        doc["metadata"]["annotations"]
        for doc in docs
        if doc.get("kind") == "Job"
        and doc["metadata"].get("labels", {}).get("component") == "template-updater"
    )
    assert set(updater["helm.sh/hook"].split(",")) == {"post-install", "post-upgrade"}
    assert not [
        doc["metadata"]["name"]
        for doc in docs
        if doc.get("kind") == "Job"
        and doc["metadata"].get("labels", {}).get("component") == "db-init"
        and "config-store" in doc["metadata"]["name"]
    ]
