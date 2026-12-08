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
"""Share the last verified Kea configuration hash between pod containers."""

from __future__ import annotations

import os

from nv_config_manager.common.config.loader import load_config
from nv_config_manager.common.log import LogCategory, get_logger
from nv_config_manager.dhcp.settings import sync_setting

logger = get_logger(__name__, category=LogCategory.DHCP)

EXPECTED_CONFIG_HASH_FILE = "/tmp/nv-config-manager-dhcp-state/expected-config-hash-v4"  # nosec B108
_MAX_CONFIG_HASH_LENGTH = 128


def expected_config_hash_file(ip_version: int = 4) -> str:
    """Return the configured path for the last verified Kea config hash."""
    path = EXPECTED_CONFIG_HASH_FILE
    default = path if ip_version == 4 else f"{path.removesuffix('-v4')}-v{ip_version}"
    return sync_setting(load_config(), "expected_hash_file", default, ip_version=ip_version)


def read_expected_config_hash(ip_version: int = 4) -> str | None:
    """Read the last verified Kea config hash, or return ``None`` when unavailable."""
    try:
        with open(expected_config_hash_file(ip_version), encoding="ascii") as hash_file:
            config_hash = hash_file.read(_MAX_CONFIG_HASH_LENGTH + 1).strip()
    except (OSError, UnicodeError):
        return None
    if not config_hash or len(config_hash) > _MAX_CONFIG_HASH_LENGTH:
        return None
    return config_hash


def write_expected_config_hash(config_hash: str, ip_version: int = 4) -> bool:
    """Atomically publish the last verified Kea config hash.

    Returns ``True`` if the hash was written successfully, ``False`` otherwise.
    """
    if not config_hash or len(config_hash) > _MAX_CONFIG_HASH_LENGTH:
        logger.error("Kea configuration hash must contain 1-128 characters")
        return False

    path = expected_config_hash_file(ip_version)
    directory = os.path.dirname(path)
    temporary_path = f"{path}.{os.getpid()}.tmp"  # nosec B108
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        with open(temporary_path, "w", encoding="ascii") as hash_file:
            os.chmod(temporary_path, 0o600)
            hash_file.write(f"{config_hash}\n")
            hash_file.flush()
            os.fsync(hash_file.fileno())
        os.replace(temporary_path, path)
        return True
    except (OSError, UnicodeError):
        logger.exception("Failed to write expected config hash to %s", path)
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        except OSError:
            logger.exception("Failed to delete temporary file %s", temporary_path)
        return False
