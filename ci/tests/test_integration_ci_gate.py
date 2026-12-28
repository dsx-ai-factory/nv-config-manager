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
"""Exercise source integration-test selection without running live fixtures."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = ROOT / "src/tests/integration"
CI_TARGETS = [
    "test_diagnostics.py",
    "test_diagnostics_ticketless.py",
    "test_temporal.py::TestTemporalAPI::test_backup_workflow_has_no_failed_stages_and_backup_configs_exist",
    "test_ztp.py::TestZTPAPI::test_provisioned_endpoint_updates_status",
    "test_dhcp.py::TestDHCPAPI::test_smn_devices_have_dhcp_pools",
]
KEPT_TARGETS = [
    "test_render.py",
    "test_ztp.py::TestZTPAPI::test_ztp_devices_can_fetch_config",
    "test_ztp.py::TestZTPAPI::test_ztp_devices_exist",
    "test_ztp.py::TestZTPSFTP::test_sftp_fetch_config",
    "test_ztp.py::TestZTPSFTP::test_sftp_healthcheck",
    "test_ztp.py::TestZTPSFTP::test_sftp_connection",
    "test_dhcp.py::TestDHCPAPI::test_dhcp_healthcheck",
    "test_dhcp.py::TestDHCPAPI::test_dhcp_config_accessible",
]


@pytest.fixture
def gated_suite(tmp_path: Path) -> Path:
    """Keep real test definitions and collection hooks; block all live setup."""
    destination = tmp_path / "tests/integration"
    destination.mkdir(parents=True)
    (tmp_path / "tests/__init__.py").touch()
    (destination / "__init__.py").touch()
    modules = {target.split("::")[0] for target in CI_TARGETS + KEPT_TARGETS}
    for module in modules | {"dcim_adapter.py"}:
        shutil.copyfile(INTEGRATION / module, destination / module)

    # Load the actual collection policy without application fixtures or imports.
    tree = ast.parse((INTEGRATION / "conftest.py").read_text())
    hooks = ast.Module(
        body=[
            node
            for node in tree.body
            if (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "DEFAULT_BASE_HOSTNAME"
                    for target in node.targets
                )
            )
            or (
                isinstance(node, ast.FunctionDef)
                and node.name
                in {"pytest_addoption", "pytest_configure", "pytest_collection_modifyitems"}
            )
        ],
        type_ignores=[],
    )
    (destination / "conftest.py").write_text(
        "from __future__ import annotations\nimport os\nimport pytest\n"
        + ast.unparse(hooks)
        + '\n@pytest.fixture(scope="session", autouse=True)\n'
        "def block_live_setup() -> None:\n"
        '    pytest.fail("CI gate reached setup; live fixtures are blocked")\n'
    )
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    return tmp_path


def invoke(
    root: Path, targets: list[str], *, ci: bool = False, flag: bool = False
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("CI", None)
    env.update(
        PYTEST_ADDOPTS="",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        PYTHONPATH=str(root),
        JIRA_ISSUE_KEY="EXAMPLE-1",
    )
    if ci:
        env["CI"] = "true"
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            *["tests/integration/" + target for target in targets],
            *(["--ci"] if flag else []),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_default_skips_device_tests_before_live_setup(gated_suite: Path) -> None:
    result = invoke(gated_suite, CI_TARGETS)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "22 skipped" in result.stdout
    assert "CI gate reached setup" not in result.stdout


@pytest.mark.parametrize("flag,ci", [(True, False), (False, True)])
def test_ci_opt_in_reaches_setup(gated_suite: Path, flag: bool, ci: bool) -> None:
    result = invoke(gated_suite, CI_TARGETS, flag=flag, ci=ci)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "22 errors" in result.stdout
    assert "CI gate reached setup" in result.stdout


def test_render_inventory_and_ztp_reads_remain_selected(gated_suite: Path) -> None:
    result = invoke(gated_suite, KEPT_TARGETS)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "11 errors" in result.stdout
    assert "CI gate reached setup" in result.stdout
    assert "skipped" not in result.stdout
