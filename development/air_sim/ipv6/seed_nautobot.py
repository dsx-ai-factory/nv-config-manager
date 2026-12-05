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
"""Seed only synthetic DHCP reservations in a dedicated Air Nautobot instance.

Pass this source as nbshell --command and pipe nautobot-static-data.json to stdin.
Never run against production.
"""

import json
import sys

from nautobot.extras.models import ConfigContext, ConfigContextSchema

fixture = json.load(sys.stdin)
schema = ConfigContextSchema.objects.get(name="nv-config-manager-kea-static-data")
context, created = ConfigContext.objects.get_or_create(
    name="ipv6-air-static-dhcp", defaults={"data": fixture}
)
context.config_context_schema = schema
context.data = fixture
context.is_active = True
context.weight = 1000
context.validated_save()
print(json.dumps({"context_id": str(context.pk), "context_name": context.name, "created": created}))
