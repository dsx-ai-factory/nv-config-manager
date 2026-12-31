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
"""Helm rendering contracts for the Temporal server log level."""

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


def _helm_template(*set_args: str) -> subprocess.CompletedProcess[str]:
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
    for set_arg in set_args:
        command += ["--set-string", set_arg]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def _docs(*set_args: str) -> list[dict[str, Any]]:
    result = _helm_template(*set_args)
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


def _config_checksum(*set_args: str) -> str:
    [history] = [
        doc
        for doc in _docs(*set_args)
        if doc["kind"] == "Deployment" and doc["metadata"]["name"].endswith("-temporal-history")
    ]
    return history["spec"]["template"]["metadata"]["annotations"]["checksum/temporal-config"]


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
