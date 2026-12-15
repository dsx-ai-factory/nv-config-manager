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
"""API servers must hold idle connections longer than the gateway reuses them."""

import importlib
from pathlib import Path
from unittest.mock import patch

import pytest
from ruamel.yaml import YAML

from nv_config_manager.common.config_watch import SERVICE_KEEP_ALIVE_SECONDS

VALUES = Path(__file__).resolve().parents[3] / "deploy" / "helm" / "values.yaml"

# Module, how main() starts Uvicorn, and any attribute main() calls that would
# otherwise start real work. DHCP and ZTP build a uvicorn.Config and run a
# uvicorn.Server so they can pass their own sockets; the rest call uvicorn.run.
# The Config Store API reads its INI at import, so its case lives in
# src/tests/config_store/, whose conftest provides that file.
API_SERVERS = [
    ("nv_config_manager.dhcp.api", "Server", ()),
    ("nv_config_manager.mcp.main", "run", ("create_app",)),
    ("nv_config_manager.render.api.main", "run", ()),
    ("nv_config_manager.temporal.api.main", "run", ()),
    ("nv_config_manager.ztp.api.main", "Server", ()),
]


def _seconds(duration: str) -> int:
    """Convert a Gateway API duration such as "60s" or "5m" to seconds."""
    units = {"s": 1, "m": 60, "h": 3600}
    return int(duration[:-1]) * units[duration[-1]]


def test_keep_alive_outlasts_the_gateway_idle_timeout() -> None:
    """The gateway would otherwise reuse a connection the server is closing."""
    values = YAML(typ="safe").load(VALUES.read_text())
    idle = _seconds(values["gateway"]["timeout"]["connectionIdleTimeout"])

    assert SERVICE_KEEP_ALIVE_SECONDS > idle


@pytest.mark.parametrize(("module_name", "launcher", "stubs"), API_SERVERS)
def test_api_server_uses_the_shared_keep_alive(
    module_name: str, launcher: str, stubs: tuple[str, ...]
) -> None:
    """Uvicorn's 5 second default closes connections the gateway still holds."""
    module = importlib.import_module(module_name)
    with (
        patch("sys.argv", [module_name]),
        patch.object(module, "restart_on_config_change"),
        patch.object(module.uvicorn, "run") as run,
        patch.object(module.uvicorn, "Server") as server,
    ):
        for name in stubs:
            patch.object(module, name).start()
        try:
            module.main()
        finally:
            patch.stopall()

    if launcher == "Server":
        run.assert_not_called()
        server.assert_called_once()
        server.return_value.run.assert_called_once()
        config = server.call_args.args[0]
        assert config.timeout_keep_alive == SERVICE_KEEP_ALIVE_SECONDS
    else:
        server.assert_not_called()
        run.assert_called_once()
        assert run.call_args.kwargs["timeout_keep_alive"] == SERVICE_KEEP_ALIVE_SECONDS
