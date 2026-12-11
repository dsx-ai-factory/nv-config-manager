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
"""Helm rendering contracts for scheduler and attribution workloads."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

from nv_config_manager_workflows.retry_timeout import DEFAULT_FAILED_STAGE_RETRY_TIMEOUT_SECONDS

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_TEMPORAL_TEMPLATE = "templates/temporal.yaml"
_RENDER_TEMPLATE = "templates/render-service.yaml"
_VAULT_SECRETS_TEMPLATE = "templates/vault-secrets.yaml"
_KUBERNETES_SECRETS_TEMPLATE = "templates/kubernetes-secrets.yaml"
_VAULT_AGENT_CONFIGMAP_TEMPLATE = "templates/vault-agent-configmap.yaml"
_SCHEDULER_DEPLOYMENT = "test-nv-config-manager-temporal-scheduler"
_ATTRIBUTION_WORKLOADS = (
    ("Deployment", "test-nv-config-manager-temporal-api", "api"),
    ("Deployment", "test-nv-config-manager-temporal-nv-config-manager-worker", "worker"),
    ("Deployment", "test-nv-config-manager-render-api", "api"),
    ("Deployment", "test-nv-config-manager-render-consumer-nautobot", "consumer"),
    ("Deployment", "test-nv-config-manager-render-consumer-device", "consumer"),
    ("Job", "test-nv-config-manager-render-template-updater", "template-updater"),
)
_NON_NAUTOBOT = (
    "secrets.method=kubernetes",
    "dcim.provider=fixture",
    "dcim.server=https://dcim.example.com",
)
_SCHEDULERS = "temporal.scheduler.schedulers"
_BACKUP_ENABLED = r"temporal.scheduler.schedulers.builtin\.backup.enabled"
_BACKUP_REQUIREMENT = r"temporal.scheduler.schedulers.builtin\.backup.requiresDcimProvider"
_BACKUP_DISTRIBUTE = r"temporal.scheduler.schedulers.builtin\.backup.distributeSchedules"
_FIXTURE_ENABLED = r"temporal.scheduler.schedulers.fixture\.cleanup.enabled"
_FIXTURE_REQUIREMENT = r"temporal.scheduler.schedulers.fixture\.cleanup.requiresDcimProvider"
_REQUIREMENT_ERROR = (
    "temporal.scheduler.schedulers.{identity}.requiresDcimProvider must be a non-empty string"
)


def _helm_command(
    *set_args: str,
    set_string_args: tuple[str, ...] = (),
    extra_values: tuple[str, ...] = (),
    templates: tuple[str, ...] = (_TEMPORAL_TEMPLATE,),
) -> list[str]:
    """Build the scheduler template command from the required CI values."""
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
    ]
    for template in templates:
        command += ["--show-only", template]
    for values_file in extra_values:
        command += ["--values", str(_CHART_DIR / values_file)]
    for pair in set_args:
        command += ["--set", pair]
    for pair in set_string_args:
        command += ["--set-string", pair]
    return command


def _render(
    *set_args: str,
    set_string_args: tuple[str, ...] = (),
    extra_values: tuple[str, ...] = (),
    templates: tuple[str, ...] = (_TEMPORAL_TEMPLATE,),
) -> str:
    """Render selected templates and fail on template regressions."""
    result = subprocess.run(
        _helm_command(
            *set_args,
            set_string_args=set_string_args,
            extra_values=extra_values,
            templates=templates,
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    return result.stdout


def _render_failure(*set_args: str, set_string_args: tuple[str, ...] = ()) -> str:
    """Render the Temporal template and return helm's error output."""
    result = subprocess.run(
        _helm_command(*set_args, set_string_args=set_string_args),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0, "helm template unexpectedly succeeded"
    return result.stderr


def _documents(rendered: str) -> list[dict[str, Any]]:
    """Parse non-empty Kubernetes documents from rendered YAML."""
    yaml = YAML(typ="safe", pure=True)
    return [document for document in yaml.load_all(io.StringIO(rendered)) if document]


def _scheduler_deployment(rendered: str) -> dict[str, Any] | None:
    """Return the scheduler Deployment when it is rendered."""
    for document in _documents(rendered):
        if (
            document.get("kind") == "Deployment"
            and document["metadata"]["name"] == _SCHEDULER_DEPLOYMENT
        ):
            return document
    return None


def _workload_container(
    rendered: str, kind: str, workload_name: str, container_name: str
) -> dict[str, Any]:
    """Return one container from a named rendered workload."""
    for document in _documents(rendered):
        if document.get("kind") == kind and document["metadata"]["name"] == workload_name:
            return next(
                container
                for container in document["spec"]["template"]["spec"]["containers"]
                if container["name"] == container_name
            )
    raise AssertionError(f"{kind} {workload_name} was not rendered")


def _scheduler_container(deployment: dict[str, Any]) -> dict[str, Any]:
    """Return the scheduler host container from its Deployment."""
    return next(
        container
        for container in deployment["spec"]["template"]["spec"]["containers"]
        if container["name"] == "scheduler"
    )


def _environment(container: dict[str, Any]) -> dict[str, Any]:
    """Index literal container environment variables by name."""
    return {item["name"]: item.get("value") for item in container["env"]}


def _selected_schedulers(deployment: dict[str, Any] | None) -> str:
    """Return the scheduler selection Helm passes to the host."""
    assert deployment is not None, "scheduler Deployment was not rendered"
    selected = _environment(_scheduler_container(deployment))["NVCM_ENABLED_SCHEDULERS"]
    assert isinstance(selected, str)
    return selected


def _init_container_names(deployment: dict[str, Any] | None) -> set[str]:
    """Return the scheduler pod init container names."""
    assert deployment is not None, "scheduler Deployment was not rendered"
    return {
        container["name"]
        for container in deployment["spec"]["template"]["spec"].get("initContainers", [])
    }


def test_nautobot_renders_backup_scheduler_deployment() -> None:
    deployment = _scheduler_deployment(_render())

    assert deployment is not None
    assert deployment["spec"]["replicas"] == 1
    pod_spec = deployment["spec"]["template"]["spec"]
    assert "wait-for-nautobot" in {container["name"] for container in pod_spec["initContainers"]}
    scheduler = _scheduler_container(deployment)
    assert scheduler["command"] == ["nv-config-manager-temporal-scheduler"]
    assert _environment(scheduler)["NVCM_ENABLED_SCHEDULERS"] == "builtin.backup"
    assert _environment(scheduler)["NVCM_DISTRIBUTE_BACKUP_SCHEDULES"] == "false"


def test_backup_schedule_distribution_can_be_enabled() -> None:
    deployment = _scheduler_deployment(_render(f"{_BACKUP_DISTRIBUTE}=true"))

    assert deployment is not None
    scheduler = _scheduler_container(deployment)
    assert _environment(scheduler)["NVCM_DISTRIBUTE_BACKUP_SCHEDULES"] == "true"


def test_backup_schedule_distribution_change_rolls_scheduler_pod() -> None:
    default = _scheduler_deployment(_render())
    distributed = _scheduler_deployment(_render(f"{_BACKUP_DISTRIBUTE}=true"))

    assert default is not None
    assert distributed is not None
    assert default["spec"]["template"] != distributed["spec"]["template"]


def test_backup_schedule_distribution_must_be_boolean() -> None:
    stderr = _render_failure(set_string_args=(f"{_BACKUP_DISTRIBUTE}=true",))

    assert (
        "temporal.scheduler.schedulers.builtin.backup.distributeSchedules must be true or false"
    ) in stderr


def test_plugin_scheduler_distribution_setting_is_not_validated() -> None:
    rendered = _render(
        f"{_FIXTURE_ENABLED}=true",
        set_string_args=(
            r"temporal.scheduler.schedulers.fixture\.cleanup.distributeSchedules=plugin",
        ),
    )

    assert _selected_schedulers(_scheduler_deployment(rendered)) == (
        "builtin.backup,fixture.cleanup"
    )


def test_default_user_domain_is_shared_by_attribution_workloads() -> None:
    rendered = _render(
        set_string_args=("global.defaultUserDomain=ci.example.com",),
        templates=(_TEMPORAL_TEMPLATE, _RENDER_TEMPLATE),
    )

    for kind, workload, container in _ATTRIBUTION_WORKLOADS:
        environment = _environment(_workload_container(rendered, kind, workload, container))
        assert environment["NV_CONFIG_MANAGER_DOMAIN"] == "ci.example.com"


def test_unset_user_domain_is_not_injected() -> None:
    rendered = _render(templates=(_TEMPORAL_TEMPLATE, _RENDER_TEMPLATE))

    for kind, workload, container in _ATTRIBUTION_WORKLOADS:
        environment = _environment(_workload_container(rendered, kind, workload, container))
        assert "NV_CONFIG_MANAGER_DOMAIN" not in environment


@pytest.mark.parametrize(
    ("secret_method", "template"),
    [
        ("eso", _VAULT_SECRETS_TEMPLATE),
        ("kubernetes", _KUBERNETES_SECRETS_TEMPLATE),
        ("vault-agent", _VAULT_AGENT_CONFIGMAP_TEMPLATE),
    ],
)
def test_default_user_domain_is_written_to_unified_ini(secret_method: str, template: str) -> None:
    rendered = _render(
        f"secrets.method={secret_method}",
        set_string_args=("global.defaultUserDomain=ci.example.com",),
        templates=(template,),
    )

    assert "user_domain = ci.example.com" in rendered


@pytest.mark.parametrize(
    ("secret_method", "template"),
    [
        ("eso", _VAULT_SECRETS_TEMPLATE),
        ("kubernetes", _KUBERNETES_SECRETS_TEMPLATE),
        ("vault-agent", _VAULT_AGENT_CONFIGMAP_TEMPLATE),
    ],
)
def test_worker_limits_are_written_to_unified_ini(secret_method: str, template: str) -> None:
    default = _render(f"secrets.method={secret_method}", templates=(template,))
    overridden = _render(
        f"secrets.method={secret_method}",
        "temporal.configManagerWorker.maxCachedWorkflows=400",
        "temporal.configManagerWorker.maxConcurrentWorkflowTasks=20",
        "temporal.configManagerWorker.failedStageRetryTimeoutSeconds=7200",
        templates=(template,),
    )

    assert "[temporal.worker]" in default
    assert "max_cached_workflows = 200" in default
    assert "max_concurrent_workflow_tasks = 10" in default
    assert "failed_stage_retry_timeout_seconds = 10800" in default
    assert "max_cached_workflows = 400" in overridden
    assert "max_concurrent_workflow_tasks = 20" in overridden
    assert "failed_stage_retry_timeout_seconds = 7200" in overridden


@pytest.mark.parametrize("secret_method", ["eso", "kubernetes", "vault-agent"])
@pytest.mark.parametrize(
    "override",
    [
        "temporal.configManagerWorker.maxCachedWorkflows=400",
        "temporal.configManagerWorker.maxConcurrentWorkflowTasks=20",
        "temporal.configManagerWorker.failedStageRetryTimeoutSeconds=7200",
    ],
)
def test_worker_limit_change_rolls_the_worker_pods(secret_method: str, override: str) -> None:
    def checksum(*set_args: str) -> str:
        rendered = _render(f"secrets.method={secret_method}", *set_args)
        (worker,) = [
            document
            for document in _documents(rendered)
            if document.get("kind") == "Deployment"
            and document["metadata"]["name"].endswith("-nv-config-manager-worker")
        ]
        result = worker["spec"]["template"]["metadata"]["annotations"]["checksum/worker-limits"]
        assert isinstance(result, str)
        return result

    assert checksum() != checksum(override)


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "true"])
def test_failed_stage_retry_window_requires_positive_integer(value: str) -> None:
    command = _helm_command(f"temporal.configManagerWorker.failedStageRetryTimeoutSeconds={value}")
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode != 0
    assert "failedStageRetryTimeoutSeconds must be a positive integer" in result.stderr


@pytest.mark.parametrize(
    ("secret_method", "template"),
    [
        ("eso", _VAULT_SECRETS_TEMPLATE),
        ("kubernetes", _KUBERNETES_SECRETS_TEMPLATE),
        ("vault-agent", _VAULT_AGENT_CONFIGMAP_TEMPLATE),
    ],
)
def test_missing_retry_window_renders_the_default(secret_method: str, template: str) -> None:
    """helm upgrade --reuse-values from an older release has no key; null removes it here."""
    rendered = _render(
        f"secrets.method={secret_method}",
        "temporal.configManagerWorker.failedStageRetryTimeoutSeconds=null",
        templates=(template, _TEMPORAL_TEMPLATE),
    )

    assert (
        f"failed_stage_retry_timeout_seconds = {DEFAULT_FAILED_STAGE_RETRY_TIMEOUT_SECONDS}\n"
        in rendered
    )


def test_values_default_retry_window_matches_the_services() -> None:
    """values.yaml, the helper fallback above, and the services share one default."""
    yaml = YAML(typ="safe", pure=True)
    values = yaml.load((_CHART_DIR / "values.yaml").read_text())
    worker = values["temporal"]["configManagerWorker"]

    assert worker["failedStageRetryTimeoutSeconds"] == DEFAULT_FAILED_STAGE_RETRY_TIMEOUT_SECONDS


def _retry_window_values_file(tmp_path: Path, value: str) -> str:
    """Write the retry window as an unquoted values-file number."""
    values_file = tmp_path / "retry-window.yaml"
    values_file.write_text(
        f"temporal:\n  configManagerWorker:\n    failedStageRetryTimeoutSeconds: {value}\n"
    )
    return str(values_file)


@pytest.mark.parametrize(
    ("secret_method", "template"),
    [
        ("eso", _VAULT_SECRETS_TEMPLATE),
        ("kubernetes", _KUBERNETES_SECRETS_TEMPLATE),
        ("vault-agent", _VAULT_AGENT_CONFIGMAP_TEMPLATE),
    ],
)
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1209600", "1209600"),
        ("1209600.0", "1209600"),
        ("10000000", "10000000"),
        ("31536000", "31536000"),
    ],
)
def test_values_file_retry_window_renders_decimal_seconds(
    tmp_path: Path, secret_method: str, template: str, value: str, expected: str
) -> None:
    """Values files decode numbers as floats; large whole values must still render."""
    rendered = _render(
        f"secrets.method={secret_method}",
        extra_values=(_retry_window_values_file(tmp_path, value),),
        templates=(template,),
    )

    assert f"failed_stage_retry_timeout_seconds = {expected}\n" in rendered


@pytest.mark.parametrize("value", ["0", "-7200", "1.5", "1209600.5", "1.0e+30"])
def test_values_file_retry_window_rejects_non_positive_integers(tmp_path: Path, value: str) -> None:
    command = _helm_command(extra_values=(_retry_window_values_file(tmp_path, value),))
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode != 0
    assert "failedStageRetryTimeoutSeconds must be a positive integer" in result.stderr


_TOO_LARGE = "failedStageRetryTimeoutSeconds must not exceed 31536000 seconds (365 days)"


@pytest.mark.parametrize("value", ["31536001", "1000000000000000"])
def test_values_file_retry_window_rejects_more_than_365_days(tmp_path: Path, value: str) -> None:
    command = _helm_command(extra_values=(_retry_window_values_file(tmp_path, value),))
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode != 0
    assert _TOO_LARGE in result.stderr


@pytest.mark.parametrize(
    ("set_args", "set_string_args"),
    [
        (("temporal.configManagerWorker.failedStageRetryTimeoutSeconds=31536001",), ()),
        ((), ("temporal.configManagerWorker.failedStageRetryTimeoutSeconds=" + "9" * 30,)),
    ],
)
def test_set_retry_window_rejects_more_than_365_days(
    set_args: tuple[str, ...], set_string_args: tuple[str, ...]
) -> None:
    command = _helm_command(*set_args, set_string_args=set_string_args)
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode != 0
    assert _TOO_LARGE in result.stderr


_SCHEDULER_SYNC_OPTIONS = "ServerSideApply=false"
_SYNC_OPTIONS_ANNOTATION = "argocd.argoproj.io/sync-options"


@pytest.mark.parametrize("distribute", ["false", "true"])
@pytest.mark.parametrize(
    ("global_strategy", "expected_worker_strategy"),
    [
        ((), None),
        (
            (
                "global.deploymentStrategy.type=RollingUpdate",
                "global.deploymentStrategy.rollingUpdate.maxSurge=1",
            ),
            {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}},
        ),
        (("global.deploymentStrategy.type=Recreate",), {"type": "Recreate"}),
    ],
    ids=["unset", "rolling-surge", "recreate"],
)
def test_scheduler_recreates_without_changing_other_deployment_strategies(
    distribute: str,
    global_strategy: tuple[str, ...],
    expected_worker_strategy: dict[str, Any] | None,
) -> None:
    rendered = _render(f"{_BACKUP_DISTRIBUTE}={distribute}", *global_strategy)
    deployment = _scheduler_deployment(rendered)
    assert deployment is not None
    # Recreate waits for the old pod to terminate before creating its replacement.
    # The explicit null and client-side apply annotation make the transition from
    # the live RollingUpdate strategy safe under Argo CD. This asserts the manifest,
    # not runtime behavior; the exclusivity itself is Kubernetes Recreate semantics.
    assert deployment["spec"]["strategy"] == {"type": "Recreate", "rollingUpdate": None}
    assert deployment["metadata"]["annotations"] == {
        _SYNC_OPTIONS_ANNOTATION: _SCHEDULER_SYNC_OPTIONS
    }
    (worker,) = [
        document
        for document in _documents(rendered)
        if document.get("kind") == "Deployment"
        and document["metadata"]["name"].endswith("-nv-config-manager-worker")
    ]
    assert worker["spec"].get("strategy") == expected_worker_strategy
    assert _SYNC_OPTIONS_ANNOTATION not in worker["metadata"].get("annotations", {})


def test_scheduler_deployment_can_be_disabled() -> None:
    assert _scheduler_deployment(_render("temporal.scheduler.enabled=false")) is None


def test_enabling_a_plugin_scheduler_keeps_the_builtin_default() -> None:
    deployment = _scheduler_deployment(_render(f"{_FIXTURE_ENABLED}=true"))

    assert _selected_schedulers(deployment) == "builtin.backup,fixture.cleanup"
    assert "wait-for-nautobot" in _init_container_names(deployment)


def test_non_nautobot_default_renders_no_scheduler_deployment() -> None:
    # builtin.backup requires nautobot-2x, so nothing is selected on other providers.
    assert _scheduler_deployment(_render(*_NON_NAUTOBOT)) is None


def test_non_nautobot_plugin_scheduler_runs_without_nautobot_wait() -> None:
    deployment = _scheduler_deployment(_render(*_NON_NAUTOBOT, f"{_FIXTURE_ENABLED}=true"))

    assert _selected_schedulers(deployment) == "fixture.cleanup"
    assert "wait-for-nautobot" not in _init_container_names(deployment)


def test_builtin_backup_can_be_disabled_while_plugin_schedulers_run() -> None:
    # Only built-in schedulers receive DCIM access, so plugin schedulers must keep
    # starting while Nautobot is unavailable.
    deployment = _scheduler_deployment(
        _render(f"{_BACKUP_ENABLED}=false", f"{_FIXTURE_ENABLED}=true")
    )

    assert _selected_schedulers(deployment) == "fixture.cleanup"
    assert "wait-for-nautobot" not in _init_container_names(deployment)


def test_no_selected_schedulers_renders_no_scheduler_deployment() -> None:
    assert _scheduler_deployment(_render(f"{_BACKUP_ENABLED}=false")) is None


@pytest.mark.parametrize(
    ("provider_args", "requirement", "expected"),
    [
        pytest.param((), "nautobot-2x", "builtin.backup,fixture.cleanup", id="nautobot-match"),
        pytest.param((), "fixture", "builtin.backup", id="nautobot-mismatch"),
        pytest.param(_NON_NAUTOBOT, "fixture", "fixture.cleanup", id="fixture-match"),
        pytest.param(_NON_NAUTOBOT, "nautobot-2x", None, id="fixture-mismatch"),
    ],
)
def test_plugin_scheduler_provider_requirement(
    provider_args: tuple[str, ...], requirement: str, expected: str | None
) -> None:
    deployment = _scheduler_deployment(
        _render(
            *provider_args,
            f"{_FIXTURE_ENABLED}=true",
            set_string_args=(f"{_FIXTURE_REQUIREMENT}={requirement}",),
        )
    )

    if expected is None:
        assert deployment is None
    else:
        assert _selected_schedulers(deployment) == expected


def test_null_requirement_removes_the_builtin_provider_rule() -> None:
    """A null requirement deletes the default, so Helm selects builtin.backup.

    The scheduler host is provider-neutral, so it then runs builtin.backup against
    the configured DCIM provider rather than skipping it.
    """
    deployment = _scheduler_deployment(_render(*_NON_NAUTOBOT, f"{_BACKUP_REQUIREMENT}=null"))

    assert _selected_schedulers(deployment) == "builtin.backup"
    assert "wait-for-nautobot" not in _init_container_names(deployment)


def test_null_requirement_keeps_the_nautobot_wait_for_builtin_backup() -> None:
    # The wait follows the built-in DCIM dependency, not the selection requirement.
    deployment = _scheduler_deployment(_render(f"{_BACKUP_REQUIREMENT}=null"))

    assert _selected_schedulers(deployment) == "builtin.backup"
    assert "wait-for-nautobot" in _init_container_names(deployment)


def test_scheduler_entry_must_be_a_map() -> None:
    stderr = _render_failure(
        set_string_args=("temporal.scheduler.schedulers.fixture\\.cleanup=yes",)
    )

    assert "temporal.scheduler.schedulers.fixture.cleanup must be a map" in stderr


def test_scheduler_enabled_flag_must_be_boolean() -> None:
    stderr = _render_failure(set_string_args=(f"{_FIXTURE_ENABLED}=true",))

    assert "temporal.scheduler.schedulers.fixture.cleanup.enabled must be true or false" in stderr


def test_scheduler_requirement_must_not_be_empty() -> None:
    stderr = _render_failure(set_string_args=(f"{_BACKUP_REQUIREMENT}=",))

    assert _REQUIREMENT_ERROR.format(identity="builtin.backup") in stderr


@pytest.mark.parametrize("value", ["1", "true"])
def test_scheduler_requirement_must_be_a_string(value: str) -> None:
    # Validation applies to disabled entries too.
    stderr = _render_failure(f"{_FIXTURE_ENABLED}=false", f"{_FIXTURE_REQUIREMENT}={value}")

    assert _REQUIREMENT_ERROR.format(identity="fixture.cleanup") in stderr


def test_missing_schedulers_map_fails_instead_of_removing_the_scheduler() -> None:
    # Helm deletes a null key, matching --reuse-values from a chart that predates the map.
    stderr = _render_failure(f"{_SCHEDULERS}=null")

    assert "temporal.scheduler.schedulers is missing" in stderr
    assert "--reuse-values" in stderr
    assert r"builtin\.backup.enabled=true" in stderr
    assert r"builtin\.backup.requiresDcimProvider=nautobot-2x" in stderr


def test_missing_schedulers_map_is_allowed_when_scheduler_is_disabled() -> None:
    rendered = _render(f"{_SCHEDULERS}=null", "temporal.scheduler.enabled=false")

    assert _scheduler_deployment(rendered) is None


def test_observability_overlay_renders_scheduler_telemetry() -> None:
    deployment = _scheduler_deployment(_render(extra_values=("values-observability.yaml",)))

    assert deployment is not None
    environment = _environment(_scheduler_container(deployment))
    assert environment["OTEL_SERVICE_NAME"] == "nv-config-manager-temporal-scheduler"
    assert environment["NVCM_ENABLED_SCHEDULERS"] == "builtin.backup"
