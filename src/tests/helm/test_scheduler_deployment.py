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
_BACKUP_JITTER = r"temporal.scheduler.schedulers.builtin\.backup.jitterMinutes"
_JITTER_ENV = "NVCM_BACKUP_SCHEDULE_JITTER_MINUTES"
_JITTER_INI_SECTION = "[temporal.scheduler]"
_JITTER_INI_OPTION = "backup_jitter_minutes"
_JITTER_CHECKSUM = "checksum/backup-jitter"
_JITTER_ERROR = "temporal.scheduler.schedulers.builtin.backup.jitterMinutes must be an integer from 60 through 630"
_SYNC_OPTIONS = "argocd.argoproj.io/sync-options"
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


def _render_failure(
    *set_args: str,
    set_string_args: tuple[str, ...] = (),
    extra_values: tuple[str, ...] = (),
) -> str:
    """Render the Temporal template and return helm's error output."""
    result = subprocess.run(
        _helm_command(*set_args, set_string_args=set_string_args, extra_values=extra_values),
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
    return _environment(_scheduler_container(deployment))["NVCM_ENABLED_SCHEDULERS"]


def _init_container_names(deployment: dict[str, Any]) -> set[str]:
    """Return the scheduler pod init container names."""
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
        return worker["spec"]["template"]["metadata"]["annotations"]["checksum/worker-limits"]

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


def _deployment(rendered: str, name: str) -> dict[str, Any]:
    """Return one rendered Deployment by name."""
    return next(
        document
        for document in _documents(rendered)
        if document.get("kind") == "Deployment" and document["metadata"]["name"] == name
    )


def _worker_and_api_deployments(rendered: str) -> list[dict[str, Any]]:
    """Return the worker and API Deployments rendered beside the scheduler."""
    return [
        _deployment(rendered, "test-nv-config-manager-temporal-api"),
        _deployment(rendered, "test-nv-config-manager-temporal-nv-config-manager-worker"),
    ]


@pytest.mark.parametrize(
    "global_strategy",
    [
        (),
        (
            "global.deploymentStrategy.type=RollingUpdate",
            "global.deploymentStrategy.rollingUpdate.maxSurge=1",
        ),
    ],
)
def test_scheduler_alone_renders_recreate_with_client_side_apply(
    global_strategy: tuple[str, ...],
) -> None:
    rendered = _render(*global_strategy)
    scheduler = _scheduler_deployment(rendered)

    assert scheduler is not None
    assert scheduler["spec"]["strategy"] == {"type": "Recreate", "rollingUpdate": None}
    assert scheduler["metadata"]["annotations"][_SYNC_OPTIONS] == "ServerSideApply=false"
    for deployment in _worker_and_api_deployments(rendered):
        assert _SYNC_OPTIONS not in deployment["metadata"].get("annotations", {})


def test_worker_and_api_strategy_remain_governed_by_existing_values() -> None:
    default = _worker_and_api_deployments(_render())
    rolling = _worker_and_api_deployments(
        _render(
            "global.deploymentStrategy.type=RollingUpdate",
            "global.deploymentStrategy.rollingUpdate.maxSurge=1",
        )
    )

    for deployment in default:
        assert "strategy" not in deployment["spec"]
    for deployment in rolling:
        assert deployment["spec"]["strategy"]["type"] == "RollingUpdate"
        assert deployment["spec"]["strategy"]["rollingUpdate"]["maxSurge"] == 1


_INI_RENDERERS = [
    pytest.param("eso", _VAULT_SECRETS_TEMPLATE, id="eso"),
    pytest.param("kubernetes", _KUBERNETES_SECRETS_TEMPLATE, id="kubernetes"),
    pytest.param("vault-agent", _VAULT_AGENT_CONFIGMAP_TEMPLATE, id="vault-agent"),
]
_SECRET_METHODS = [pytest.param(param.values[0], id=param.id) for param in _INI_RENDERERS]


def _jitter_ini(
    secret_method: str,
    template: str,
    *set_args: str,
    set_string_args: tuple[str, ...] = (),
    extra_values: tuple[str, ...] = (),
) -> str:
    """Return the backup jitter line one secrets method writes into the unified INI."""
    rendered = _render(
        f"secrets.method={secret_method}",
        *set_args,
        set_string_args=set_string_args,
        extra_values=extra_values,
        templates=(template,),
    )
    documents = _documents(rendered)
    if secret_method == "eso":
        ini = next(
            data["nv-config-manager.ini"]
            for document in documents
            if (
                data := document.get("spec", {})
                .get("target", {})
                .get("template", {})
                .get("data", {})
            )
            and "nv-config-manager.ini" in data
        )
    elif secret_method == "kubernetes":
        job = next(document for document in documents if document.get("kind") == "Job")
        script = job["spec"]["template"]["spec"]["containers"][0]["command"][-1]
        marker = "cat > /tmp/nv-config-manager.ini << 'INIEOF'\n"
        ini = script.split(marker, 1)[1].split("\nINIEOF", 1)[0]
    else:
        config_map = next(document for document in documents if document.get("kind") == "ConfigMap")
        ini = config_map["data"]["nv-config-manager.ini.tpl"]

    in_scheduler_section = False
    matches: list[str] = []
    for raw_line in ini.splitlines():
        line = raw_line.strip()
        if line.startswith("[") and line.endswith("]"):
            in_scheduler_section = line == _JITTER_INI_SECTION
        elif in_scheduler_section and line.partition("=")[0].strip() == _JITTER_INI_OPTION:
            matches.append(line)
    assert len(matches) == 1, ini
    return matches[0]


def _jitter_values_file(tmp_path: Path, value: str) -> str:
    """Write the jitter as an unquoted values-file number."""
    values_file = tmp_path / "jitter.yaml"
    values_file.write_text(
        "temporal:\n  scheduler:\n    schedulers:\n      builtin.backup:\n"
        f"        jitterMinutes: {value}\n"
    )
    return str(values_file)


def _jitter_checksum(secret_method: str, *set_args: str) -> str:
    """Return the scheduler pod-template checksum of the effective backup jitter."""
    deployment = _scheduler_deployment(_render(f"secrets.method={secret_method}", *set_args))
    assert deployment is not None
    checksum = deployment["spec"]["template"]["metadata"]["annotations"][_JITTER_CHECKSUM]
    assert isinstance(checksum, str)
    return checksum


@pytest.mark.parametrize(("secret_method", "template"), _INI_RENDERERS)
def test_default_values_write_a_sixty_minute_backup_jitter_to_the_unified_ini(
    secret_method: str, template: str
) -> None:
    yaml = YAML(typ="safe", pure=True)
    values = yaml.load((_CHART_DIR / "values.yaml").read_text())
    backup = values["temporal"]["scheduler"]["schedulers"]["builtin.backup"]

    assert backup["jitterMinutes"] == 60
    assert _jitter_ini(secret_method, template) == f"{_JITTER_INI_OPTION} = 60"


@pytest.mark.parametrize(("secret_method", "template"), _INI_RENDERERS)
def test_null_or_omitted_backup_jitter_writes_the_default(
    secret_method: str, template: str
) -> None:
    """helm upgrade --reuse-values from an older release has no key; null removes it here."""
    line = _jitter_ini(secret_method, template, f"{_BACKUP_JITTER}=null")

    assert line == f"{_JITTER_INI_OPTION} = 60"


@pytest.mark.parametrize(("secret_method", "template"), _INI_RENDERERS)
@pytest.mark.parametrize("value", ["61", "360", "630"])
def test_backup_jitter_override_is_written_to_the_unified_ini(
    secret_method: str, template: str, value: str
) -> None:
    line = _jitter_ini(secret_method, template, f"{_BACKUP_JITTER}={value}")

    assert line == f"{_JITTER_INI_OPTION} = {value}"


@pytest.mark.parametrize(("secret_method", "template"), _INI_RENDERERS)
@pytest.mark.parametrize(("value", "expected"), [("60.0", "60"), ("630.0", "630")])
def test_values_file_backup_jitter_writes_whole_floats_as_integers(
    tmp_path: Path, secret_method: str, template: str, value: str, expected: str
) -> None:
    line = _jitter_ini(
        secret_method, template, extra_values=(_jitter_values_file(tmp_path, value),)
    )

    assert line == f"{_JITTER_INI_OPTION} = {expected}"


@pytest.mark.parametrize(("secret_method", "template"), _INI_RENDERERS)
def test_backup_jitter_is_written_while_the_backup_entry_is_disabled(
    secret_method: str, template: str
) -> None:
    line = _jitter_ini(secret_method, template, f"{_BACKUP_ENABLED}=false", f"{_BACKUP_JITTER}=90")

    assert line == f"{_JITTER_INI_OPTION} = 90"


@pytest.mark.parametrize(("secret_method", "template"), _INI_RENDERERS)
def test_backup_jitter_is_not_written_when_the_scheduler_host_is_disabled(
    secret_method: str, template: str
) -> None:
    rendered = _render(
        f"secrets.method={secret_method}",
        "temporal.scheduler.enabled=false",
        f"{_BACKUP_JITTER}=631",
        templates=(template,),
    )

    assert _JITTER_INI_SECTION not in rendered
    assert _JITTER_INI_OPTION not in rendered


@pytest.mark.parametrize("value", ["59", "631", "0", "-60", "true", "false", "60.5", "630.5"])
def test_backup_jitter_rejects_invalid_values(value: str) -> None:
    assert _JITTER_ERROR in _render_failure(f"{_BACKUP_JITTER}={value}")


@pytest.mark.parametrize("value", ["60.5", "630.5", "59", "631"])
def test_values_file_backup_jitter_rejects_fractional_and_out_of_range_numbers(
    tmp_path: Path, value: str
) -> None:
    stderr = _render_failure(extra_values=(_jitter_values_file(tmp_path, value),))

    assert _JITTER_ERROR in stderr


@pytest.mark.parametrize("value", ["60", "abc", ""])
def test_backup_jitter_rejects_quoted_strings(value: str) -> None:
    assert _JITTER_ERROR in _render_failure(set_string_args=(f"{_BACKUP_JITTER}={value}",))


def test_backup_jitter_is_validated_even_when_the_backup_entry_is_disabled() -> None:
    stderr = _render_failure(f"{_BACKUP_ENABLED}=false", f"{_BACKUP_JITTER}=631")

    assert _JITTER_ERROR in stderr


def test_backup_jitter_is_not_validated_when_the_scheduler_host_is_disabled() -> None:
    rendered = _render("temporal.scheduler.enabled=false", f"{_BACKUP_JITTER}=631")

    assert _scheduler_deployment(rendered) is None


@pytest.mark.parametrize("secret_method", _SECRET_METHODS)
def test_backup_jitter_change_rolls_the_scheduler_pod(secret_method: str) -> None:
    default = _jitter_checksum(secret_method)

    assert default == _jitter_checksum(secret_method, f"{_BACKUP_JITTER}=60")
    assert default == _jitter_checksum(secret_method, f"{_BACKUP_JITTER}=null")
    assert default != _jitter_checksum(secret_method, f"{_BACKUP_JITTER}=90")
    assert _jitter_checksum(secret_method, f"{_BACKUP_JITTER}=90") != _jitter_checksum(
        secret_method, f"{_BACKUP_JITTER}=630"
    )


@pytest.mark.parametrize("secret_method", _SECRET_METHODS)
def test_backup_jitter_is_not_passed_to_any_container_environment(secret_method: str) -> None:
    rendered = _render(f"secrets.method={secret_method}", f"{_BACKUP_JITTER}=90")
    scheduler = _scheduler_deployment(rendered)
    assert scheduler is not None

    for deployment in [scheduler, *_worker_and_api_deployments(rendered)]:
        pod_spec = deployment["spec"]["template"]["spec"]
        for container in [*pod_spec.get("initContainers", []), *pod_spec["containers"]]:
            assert _JITTER_ENV not in {item["name"] for item in container.get("env", [])}
    assert _JITTER_ENV not in rendered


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
