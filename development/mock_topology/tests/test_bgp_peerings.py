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
"""BGP endpoint selection must remain explicit on dual-stack interfaces."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def design_module(monkeypatch: pytest.MonkeyPatch) -> Any:
    # Replace only the Django/model import surface; execute the real job method.
    dependencies = {
        "django.contrib.contenttypes.models": ["ContentType"],
        "django.db": ["transaction"],
        "nautobot.apps.jobs": ["StringVar", "register_jobs"],
        "nautobot.dcim.models": ["Device", "Interface"],
        "nautobot.extras.models": ["Relationship", "RelationshipAssociation", "Role", "Status"],
        "nautobot.ipam.models": ["IPAddress", "Prefix"],
        "nautobot_bgp_models.models": [
            "AutonomousSystem",
            "BGPRoutingInstance",
            "PeerEndpoint",
            "Peering",
        ],
        "nautobot_design_builder.choices": ["DesignModeChoices"],
        "nautobot_design_builder.contrib.ext": ["CableConnectionExtension", "LookupExtension"],
        "nautobot_design_builder.design_job": ["DesignJob"],
        "bgp_endpoint_test.context": ["BaseContext", "get_mock_topology_context_class"],
    }
    for name, attributes in dependencies.items():
        module = ModuleType(name)
        for attribute in attributes:
            setattr(module, attribute, MagicMock())
        monkeypatch.setitem(sys.modules, name, module)
    sys.modules["nautobot_design_builder.design_job"].DesignJob = object
    path = Path(__file__).resolve().parents[1] / "jobs/mock_topology_design.py"
    spec = importlib.util.spec_from_file_location("bgp_endpoint_test.jobs.design", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("exists", "existing_source"),
    [(False, None), (True, None), (True, "ipv6-id"), (True, "ipv4-id")],
)
def test_seeded_peerings_keep_ipv4_transport_on_dual_stack_interfaces(
    design_module: Any, exists: bool, existing_source: str | None
) -> None:
    interface = MagicMock()
    ipv4 = MagicMock(id="ipv4-id")
    ipv6 = MagicMock(id="ipv6-id")
    interface.ip_addresses.all.return_value = [ipv6, ipv4]
    interface.ip_addresses.get.return_value = ipv4
    existing = MagicMock(source_ip_id=existing_source) if exists else None
    design_module.PeerEndpoint.objects.filter.return_value.first.return_value = existing

    result = design_module.MockTopologyDesign._ensure_bgp_peer_endpoint(
        MagicMock(), MagicMock(), interface
    )

    interface.ip_addresses.get.assert_called_once_with(ip_version=4)
    if existing is None:
        assert design_module.PeerEndpoint.call_args.kwargs["source_ip"] is ipv4
        result.validated_save.assert_called_once()
    else:
        assert result is existing
        if existing_source != ipv4.id:
            assert result.source_ip is ipv4
            result.validated_save.assert_called_once()
        else:
            result.validated_save.assert_not_called()
