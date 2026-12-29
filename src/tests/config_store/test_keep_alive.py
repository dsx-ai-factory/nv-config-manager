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
"""The Config Store API holds idle connections longer than the gateway reuses them."""

from unittest.mock import patch

from nv_config_manager.common.config_watch import SERVICE_KEEP_ALIVE_SECONDS
from nv_config_manager.config_store.api import main as config_store_main


def test_api_server_uses_the_shared_keep_alive() -> None:
    """Uvicorn's 5 second default closes connections the gateway still holds."""
    with (
        patch.object(config_store_main, "restart_on_config_change"),
        patch.object(config_store_main.uvicorn, "run") as run,
    ):
        config_store_main.main()

    run.assert_called_once()
    assert run.call_args.kwargs["timeout_keep_alive"] == SERVICE_KEEP_ALIVE_SECONDS
