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
"""Helm rendering contracts for the Temporal server log level and memory bounds."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_CONFIG_MAP = "test-nv-config-manager-temporal-config"
_DYNAMIC_CONFIG_MAP = "test-nv-config-manager-temporal-dynamic-config"
_MEMORY_UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30}


def _helm_template(
    *set_args: str, unset: tuple[str, ...] = (), values: tuple[Path, ...] = ()
) -> subprocess.CompletedProcess[str]:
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
        "--show-only",
        "templates/temporal.yaml",
    ]
    for values_file in values:
        command += ["--values", str(values_file)]
    for set_arg in set_args:
        command += ["--set-string", set_arg]
    for key in unset:
        command += ["--set", f"{key}=null"]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def _docs(
    *set_args: str, unset: tuple[str, ...] = (), values: tuple[Path, ...] = ()
) -> list[dict[str, Any]]:
    result = _helm_template(*set_args, unset=unset, values=values)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _server_log_config(*set_args: str) -> dict[str, Any]:
    [config_map] = [
        doc
        for doc in _docs(*set_args)
        if doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == _CONFIG_MAP
    ]
    template = config_map["data"]["config_template.yaml"]
    # The server config is a Go template; its log block has no template actions.
    log_block = template.split("\n\n", 1)[0]
    return YAML(typ="safe", pure=True).load(log_block)["log"]


def _history_deployment(*set_args: str) -> dict[str, Any]:
    [history] = [
        doc
        for doc in _docs(*set_args)
        if doc["kind"] == "Deployment" and doc["metadata"]["name"].endswith("-temporal-history")
    ]
    return history


def _config_checksum(*set_args: str) -> str:
    history = _history_deployment(*set_args)
    return history["spec"]["template"]["metadata"]["annotations"]["checksum/temporal-config"]


def _dynamic_config(unset: tuple[str, ...] = (), values: tuple[Path, ...] = ()) -> dict[str, Any]:
    [config_map] = [
        doc
        for doc in _docs(unset=unset, values=values)
        if doc["kind"] == "ConfigMap" and doc["metadata"]["name"] == _DYNAMIC_CONFIG_MAP
    ]
    return YAML(typ="safe", pure=True).load(config_map["data"]["dynamic_config.yaml"])


def _memory_bytes(quantity: str) -> int:
    for suffix, factor in _MEMORY_UNITS.items():
        if quantity.endswith(suffix):
            return int(quantity.removesuffix(suffix)) * factor
    return int(quantity)


def test_server_logs_at_info_by_default() -> None:
    assert _server_log_config() == {"stdout": True, "level": "info"}


@pytest.mark.parametrize(
    ("value", "level"), [("debug", "debug"), ("WARN", "warn"), ("error", "error")]
)
def test_log_level_is_configurable(value: str, level: str) -> None:
    assert _server_log_config(f"temporal.logLevel={value}")["level"] == level


@pytest.mark.parametrize("value", ["verbose", "trace", "fatal", "info debug"])
def test_rejects_unknown_log_level(value: str) -> None:
    result = _helm_template(f"temporal.logLevel={value}")
    assert result.returncode != 0
    assert "temporal.logLevel must be one of debug, info, warn or error" in result.stderr


def test_changing_log_level_restarts_server_pods() -> None:
    """The level is read at startup, so a change must roll the server pods."""
    assert _config_checksum() != _config_checksum("temporal.logLevel=debug")


def _server_containers(
    *set_args: str, unset: tuple[str, ...] = (), values: tuple[Path, ...] = ()
) -> dict[str, dict[str, Any]]:
    return {
        container["name"]: container
        for doc in _docs(*set_args, unset=unset, values=values)
        if doc["kind"] == "Deployment"
        for container in doc["spec"]["template"]["spec"]["containers"]
        if container["name"].startswith("temporal-")
    }


def _env(container: dict[str, Any]) -> dict[str, str]:
    return {var["name"]: var.get("value", "") for var in container["env"]}


def test_history_cache_is_capped_by_workflow_count() -> None:
    """Temporal's size-based cap undercounts in-memory state and never triggers."""
    dynamic_config = _dynamic_config()
    assert dynamic_config["history.hostLevelCacheMaxSize"] == [{"value": 4000}]
    assert "history.cacheSizeBasedLimit" not in dynamic_config


def test_history_cache_cap_survives_upgrade_from_older_values() -> None:
    """helm upgrade --reuse-values keeps a stored dynamicConfig that predates the cap."""
    dynamic_config = _dynamic_config(
        unset=("temporal.dynamicConfig.history\\.hostLevelCacheMaxSize",)
    )
    assert dynamic_config["history.hostLevelCacheMaxSize"] == [{"value": 4000}]
    assert dynamic_config["history.cacheNonUserContextLockTimeout"] == [{"value": "5s"}]


def test_history_cache_cap_can_be_overridden(tmp_path: Path) -> None:
    values = tmp_path / "values.yaml"
    values.write_text(
        "temporal:\n  dynamicConfig:\n    history.hostLevelCacheMaxSize:\n      - value: 20000\n"
    )
    dynamic_config = _dynamic_config(values=(values,))
    assert dynamic_config["history.hostLevelCacheMaxSize"] == [{"value": 20000}]


def test_server_go_memory_limit_is_80_percent_of_container_limit() -> None:
    containers = _server_containers()
    assert set(containers) == {
        "temporal-frontend",
        "temporal-history",
        "temporal-matching",
        "temporal-worker",
    }
    for container in containers.values():
        limit = _memory_bytes(container["resources"]["limits"]["memory"])
        assert int(_env(container)["GOMEMLIMIT"]) == limit * 4 // 5


@pytest.mark.parametrize(
    ("limit", "expected"),
    [("256Mi", 214748364), ("3Gi", 2576980377), ("01024Mi", 858993459)],
)
def test_go_memory_limit_follows_overridden_limit(limit: str, expected: int) -> None:
    history = _server_containers(f"temporal.services.history.resources.limits.memory={limit}")[
        "temporal-history"
    ]
    assert int(_env(history)["GOMEMLIMIT"]) == expected


def test_go_memory_limit_from_unquoted_byte_count(tmp_path: Path) -> None:
    """Values files decode numbers as float64, which print as 1.073741824e+09 unless respelled."""
    values = tmp_path / "values.yaml"
    values.write_text(
        "temporal:\n  services:\n    history:\n      resources:\n        limits:\n"
        "          memory: 1073741824\n"
    )
    history = _server_containers(values=(values,))["temporal-history"]
    assert int(_env(history)["GOMEMLIMIT"]) == 858993459


def test_no_go_memory_limit_without_container_limit() -> None:
    history = _server_containers(unset=("temporal.services.history.resources.limits",))[
        "temporal-history"
    ]
    assert "GOMEMLIMIT" not in _env(history)


@pytest.mark.parametrize("limit", ["2G", "1.5Gi", "lots", "0", "0Mi"])
def test_rejects_memory_limit_go_cannot_be_derived_from(limit: str) -> None:
    result = _helm_template(f"temporal.services.history.resources.limits.memory={limit}")
    assert result.returncode != 0
    assert "must be a positive whole number of bytes, Ki, Mi or Gi" in result.stderr
