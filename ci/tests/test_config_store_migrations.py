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
ALEMBIC_UPGRADE = [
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


def test_no_post_rollout_migration_hook() -> None:
    """No hook Job runs migrations after the new API pods are already serving."""
    for document in render():
        if document.get("kind") != "Job":
            continue
        for container in document["spec"]["template"]["spec"]["containers"]:
            assert container.get("command", [])[:1] != ["alembic"]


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


def test_database_cutover_stages_keep_api_and_renderer_stopped() -> None:
    """Existing replica/enable controls support an explicit offline cutover."""
    paused = ("configStore.api.replicas=0", "renderService.enabled=false")
    switched = (*paused, "externalServices.postgres.configStore.database=config_store_v2")
    profiles = [
        ((), 3, True),
        (paused, 0, False),
        (switched, 0, False),
        (
            (
                "configStore.api.replicas=3",
                "renderService.enabled=false",
                "externalServices.postgres.configStore.database=config_store_v2",
            ),
            3,
            False,
        ),
        (("externalServices.postgres.configStore.database=config_store_v2",), 3, True),
    ]
    for overrides, replicas, render_enabled in profiles:
        documents = render(set_values=overrides)
        deployment = next(
            d
            for d in documents
            if d.get("kind") == "Deployment" and d["metadata"]["name"].endswith("config-store-api")
        )
        assert deployment["spec"]["replicas"] == replicas
        assert (
            deployment["spec"].get("strategy", {}).get("type", "RollingUpdate") == "RollingUpdate"
        )
        updater_jobs = [
            d
            for d in documents
            if d.get("kind") == "Job"
            and d["metadata"].get("labels", {}).get("component") == "template-updater"
        ]
        assert bool(updater_jobs) == render_enabled
        renderer_deployments = [
            d
            for d in documents
            if d.get("kind") == "Deployment"
            and d["metadata"].get("labels", {}).get("app.kubernetes.io/component")
            == "render-service"
        ]
        assert bool(renderer_deployments) == render_enabled
        if any("database=config_store_v2" in value for value in overrides):
            for c in deployment["spec"]["template"]["spec"]["containers"]:
                if c["name"] == "api":
                    assert (
                        next(
                            e["value"]
                            for e in c["env"]
                            if e["name"] == "NV_CONFIG_MANAGER_CONFIG_STORE_DATABASE_NAME"
                        )
                        == "config_store_v2"
                    )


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
    assert migrate["resources"]["requests"]["cpu"] == "100m"
