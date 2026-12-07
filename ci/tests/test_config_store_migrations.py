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
"""Config-store schema migrations run before the API image serves."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm"
ALEMBIC_UPGRADE = ["alembic", "-c", "db/alembic.ini", "upgrade", "head"]
ALEMBIC_UPGRADE_ALLOWING_NEWER = [
    "alembic",
    "-c",
    "db/alembic.ini",
    "-x",
    "allow_newer_schema=true",
    "upgrade",
    "head",
]


def render(*values_files: str, set_values: tuple[str, ...] = ()) -> list[dict]:
    """Render the chart with the CI values and any extra values files."""
    if shutil.which("helm") is None or not (CHART / "charts").is_dir():
        pytest.skip("Helm and vendored chart dependencies are required")
    command = ["helm", "template", "test", str(CHART), "--values", str(CHART / "values-ci.yaml")]
    for values_file in values_files:
        command.extend(["--values", str(CHART / values_file)])
    for value in set_values:
        command.extend(["--set", value])
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def config_store_api(documents: list[dict]) -> dict:
    """Return the config-store API pod spec."""
    deployments = [
        document
        for document in documents
        if document.get("kind") == "Deployment"
        and document["metadata"]["name"].endswith("config-store-api")
    ]
    assert len(deployments) == 1
    return deployments[0]["spec"]["template"]["spec"]


def test_api_migrates_before_it_starts() -> None:
    """The API pod waits for Postgres, then upgrades the schema, then starts."""
    pod = config_store_api(render())
    init_names = [container["name"] for container in pod["initContainers"]]
    assert init_names.index("wait-for-postgres") < init_names.index("migrate")

    migrate = next(c for c in pod["initContainers"] if c["name"] == "migrate")
    api = next(c for c in pod["containers"] if c["name"] == "api")
    assert migrate["command"] == ALEMBIC_UPGRADE
    assert migrate["image"] == api["image"]
    env = {item["name"]: item["value"] for item in migrate["env"]}
    api_env = {item["name"]: item.get("value") for item in api["env"]}
    assert env["NV_CONFIG_MANAGER_INI"] == api_env["NV_CONFIG_MANAGER_INI"]


def test_unknown_revision_is_accepted_only_on_request() -> None:
    """The rollback escape hatch is off unless the operator sets it."""
    pod = config_store_api(render(set_values=("configStore.api.allowNewerSchema=true",)))
    migrate = next(c for c in pod["initContainers"] if c["name"] == "migrate")
    assert migrate["command"] == ALEMBIC_UPGRADE_ALLOWING_NEWER


def test_no_job_runs_migrations() -> None:
    """No Job migrates after the new API pods are already serving.

    Covers init containers, args and shell wrappers, not only a bare command.
    """
    for document in render():
        if document.get("kind") != "Job":
            continue
        pod = document["spec"]["template"]["spec"]
        for container in [*pod.get("initContainers", []), *pod["containers"]]:
            words = [*container.get("command", []), *container.get("args", [])]
            invocation = " ".join(str(word) for word in words)
            assert not ("alembic" in invocation and "upgrade" in invocation), (
                document["metadata"]["name"],
                container["name"],
            )


def test_vault_agent_config_is_ready_before_migration() -> None:
    """Vault's init runs first and both containers read the injected INI."""
    documents = render(set_values=("secrets.method=vault-agent",))
    deployment = next(
        d
        for d in documents
        if d.get("kind") == "Deployment" and d["metadata"]["name"].endswith("config-store-api")
    )
    assert (
        deployment["spec"]["template"]["metadata"]["annotations"][
            "vault.hashicorp.com/agent-init-first"
        ]
        == "true"
    )
    pod = deployment["spec"]["template"]["spec"]
    migrate = next(c for c in pod["initContainers"] if c["name"] == "migrate")
    api = next(c for c in pod["containers"] if c["name"] == "api")
    migrate_env = {e["name"]: e.get("value") for e in migrate["env"]}
    api_env = {e["name"]: e.get("value") for e in api["env"]}
    assert migrate_env["NV_CONFIG_MANAGER_INI"] == api_env["NV_CONFIG_MANAGER_INI"]
    assert migrate_env["NV_CONFIG_MANAGER_INI"].startswith("/vault/secrets/")


@pytest.mark.parametrize("method", ["eso", "kubernetes", "vault-agent"])
def test_database_switch_replaces_pod_and_pins_both_containers(method: str) -> None:
    """A same-host DB change rolls the pod without relying on Secret timing."""
    before = config_store_api(render(set_values=(f"secrets.method={method}",)))
    after = config_store_api(
        render(
            set_values=(
                f"secrets.method={method}",
                "externalServices.postgres.configStore.database=config_store_v2",
            )
        )
    )
    assert before != after
    targets = []
    for pod in (before, after):
        migrate = next(c for c in pod["initContainers"] if c["name"] == "migrate")
        api = next(c for c in pod["containers"] if c["name"] == "api")
        identity = []
        for container in (migrate, api):
            identity.append(
                {
                    e["name"]: e["value"]
                    for e in container["env"]
                    if e["name"].startswith("NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_")
                }
            )
        assert identity[0] == identity[1]
        assert set(identity[0]) == {
            "NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_HOST",
            "NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_PORT",
            "NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_NAME",
        }
        targets.append(identity[0])
    assert (
        targets[0]["NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_HOST"]
        == targets[1]["NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_HOST"]
    )
    assert targets[0]["NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_NAME"] != "config_store_v2"
    assert targets[1]["NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_NAME"] == "config_store_v2"


def test_migration_inherits_runtime_class_and_resource_budgets() -> None:
    """The init-container replacement preserves the removed Job's Kata bounds."""
    pod = config_store_api(
        render(
            set_values=(
                "global.runtimeClassName=kata",
                "global.initContainerResources.limits.memory=256Mi",
                "global.migrationResources.limits.memory=1Gi",
            )
        )
    )
    assert pod["runtimeClassName"] == "kata"
    wait = next(c for c in pod["initContainers"] if c["name"] == "wait-for-postgres")
    migrate = next(c for c in pod["initContainers"] if c["name"] == "migrate")
    assert wait["resources"]["limits"]["memory"] == "256Mi"
    assert migrate["resources"]["limits"]["memory"] == "1Gi"
