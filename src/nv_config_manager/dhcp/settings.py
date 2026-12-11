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
"""INI-first DHCP settings with compatibility for existing 1.x deployments."""

from __future__ import annotations

import os
from configparser import ConfigParser

# Deprecated compatibility inputs only: remove these environment fallbacks in
# the next major release (2.0). New configuration belongs in the shared INI;
# do not extend this map for new settings or emit these variables from the chart.
LEGACY_SYNC_ENV = {
    "redis_timeout": "CONFIG_SYNC_REDIS_TIMEOUT",
    "kea_timeout": "CONFIG_SYNC_KEA_TIMEOUT",
    "startup_apply_attempts": "CONFIG_SYNC_STARTUP_APPLY_ATTEMPTS",
    "heartbeat_max_age": "CONFIG_SYNC_HEARTBEAT_MAX_AGE",
    "heartbeat_file": "CONFIG_SYNC_HEARTBEAT_FILE",
    "expected_hash_file": "CONFIG_SYNC_EXPECTED_HASH_FILE",
}


def sync_setting(
    config: ConfigParser, option: str, default: str, *, ip_version: int | None = None
) -> str:
    """Prefer the INI; consult legacy env only when its INI option is absent.

    Resolve before converting types so an obsolete malformed environment value
    cannot override or invalidate an explicitly configured INI value. Runtime
    files use family-specific INI keys; legacy per-process paths stay literal.
    """
    key = f"{option}_v{ip_version}" if ip_version is not None else option
    if config.has_option("dhcp.sync", key):
        return config.get("dhcp.sync", key)
    value = os.environ.get(LEGACY_SYNC_ENV[option], default)
    # Click historically ignored empty heartbeat-file and max-age env values.
    return default if option in {"heartbeat_file", "heartbeat_max_age"} and not value else value
