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
"""Install synthetic DHCPv6 data in the ephemeral Kind integration Nautobot.

Run via nautobot-server nbshell --command with ci/fixtures/dhcpv6.json on stdin.
The workflow verifies the exact ephemeral Kind context before calling this.
"""

import json
import sys
from typing import Any

from nautobot.extras.models import ConfigContext, ConfigContextSchema

CONTEXT_NAME = "ci-integration-ipv6-dhcp"


def seed_context(data: dict[str, Any]) -> None:
    """Refresh this fixture only; preserve all existing IPv4/topology contexts."""
    if set(data) != {"Dhcp6"}:
        raise ValueError("CI DHCPv6 fixture must contain only Dhcp6")
    schema = ConfigContextSchema.objects.get(name="nv-config-manager-kea-static-data")
    context, _ = ConfigContext.objects.get_or_create(
        name=CONTEXT_NAME, defaults={"data": data, "config_context_schema": schema}
    )
    context.config_context_schema = schema
    context.data = data
    context.is_active = True
    context.weight = 1000
    context.validated_save()
    print(json.dumps({"context_name": context.name, "subnets": len(data["Dhcp6"]["subnet6"])}))


if __name__ == "__main__":
    seed_context(json.load(sys.stdin))
