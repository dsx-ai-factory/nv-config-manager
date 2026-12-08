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
"""Scale fixtures must cooperate with the real DHCP reconciliation loop."""

import importlib.util
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, Never
from unittest.mock import MagicMock, patch

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Load only the standalone test helpers; CI tooling needs neither application
# fixtures nor an installed/importable "tests" package or a custom PYTHONPATH.
adapter_module = _load_module(
    "nvcm_scale_fixture_adapter", ROOT / "src/tests/integration/dcim_adapter.py"
)
with patch.dict(sys.modules, {"tests.integration.dcim_adapter": adapter_module}):
    scale = _load_module("nvcm_scale_fixture", ROOT / "src/tests/integration/test_dhcp.py")
NautobotIntegrationAdapter = adapter_module.NautobotIntegrationAdapter


@pytest.mark.parametrize("fail", [False, True])
def test_static_fixture_is_deleted_after_success_or_failure(fail: bool) -> None:
    adapter = NautobotIntegrationAdapter("http://nautobot", "test-token")
    adapter.session = MagicMock()
    adapter.session.get.return_value.json.return_value = {"results": [{"id": "schema-id"}]}
    adapter.session.post.return_value.json.return_value = {"id": "created-id"}
    subnet = scale._scaled_dhcp4_config({"subnet4": []}, 201)[0]["subnet4"][-1]

    try:
        with adapter.temporary_dhcp_subnet(subnet):
            payload = adapter.session.post.call_args.kwargs["json"]
            assert payload["schema"] == "schema-id"
            assert payload["data"] == {"Dhcp4": {"subnet4": [subnet]}}
            assert len(subnet["pools"]) == len(subnet["reservations"]) == 201
            assert subnet["reservations-in-subnet"] is True
            assert subnet["reservations-global"] is False
            assert subnet["option-data"] == []
            if fail:
                raise RuntimeError("assertion failed")
    except RuntimeError:
        assert fail

    adapter.session.delete.assert_called_once_with(
        "http://nautobot/api/extras/config-contexts/created-id/", timeout=30
    )


def test_scale_failure_deletes_desired_data_before_reconciling_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str | int] = []

    @contextmanager
    def fixture(subnet: dict[str, Any]) -> Iterator[None]:
        events.append("create")
        try:
            yield
        finally:
            events.append("delete")

    test = scale.TestDHCPAPI()
    monkeypatch.setattr(test, "_wait_for_dhcp_data", lambda *args: None)
    monkeypatch.setattr(scale, "_get_dhcp_pod", lambda *args: "pod")
    monkeypatch.setattr(scale, "_get_kea_dhcp4_config", lambda *args: {"subnet4": []})
    monkeypatch.setattr(scale, "_refresh_kea_dhcp4_config", lambda *args: events.append("refresh"))
    monkeypatch.setattr(scale, "_wait_for_scale_subnet", lambda *args: events.append(args[-1]))

    def pagination_failure(*args: Any) -> Never:
        raise RuntimeError("pagination failed")

    monkeypatch.setattr(scale, "_fetch_exact_collection_pages", pagination_failure)
    adapter = MagicMock(temporary_dhcp_subnet=fixture)
    with pytest.raises(RuntimeError, match="pagination failed"):
        test.test_reservation_and_pool_pagination_and_search_at_scale(
            "http://dhcp", MagicMock(), "test-namespace", adapter
        )

    assert events == ["create", "refresh", 201, "delete", "refresh", 0]


@pytest.mark.parametrize("first_count", [0, 14])
def test_scale_fixture_waits_for_both_collections(
    monkeypatch: pytest.MonkeyPatch, first_count: int
) -> None:
    client = MagicMock()
    client.get.side_effect = [
        MagicMock(json=lambda: {"total_count": first_count}),
        MagicMock(json=lambda: {"total_count": 201}),
        MagicMock(json=lambda: {"total_count": 201}),
        MagicMock(json=lambda: {"total_count": 201}),
    ]
    monkeypatch.setattr(scale.time, "monotonic", lambda: 0)
    sleep = MagicMock()
    monkeypatch.setattr(scale.time, "sleep", sleep)

    scale._wait_for_scale_subnet("http://dhcp", client, "198.18.0.0/16", 201)

    assert client.get.call_count == 4
    sleep.assert_called_once_with(1)


def test_scale_fixture_retries_a_temporarily_unready_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    client.get.side_effect = [
        requests.ConnectionError("no ready endpoint"),
        MagicMock(json=lambda: {"total_count": 201}),
        MagicMock(json=lambda: {"total_count": 201}),
    ]
    monkeypatch.setattr(scale.time, "monotonic", lambda: 0)
    monkeypatch.setattr(scale.time, "sleep", lambda _: None)

    scale._wait_for_scale_subnet("http://dhcp", client, "198.18.0.0/16", 201)

    assert client.get.call_count == 3


def test_scale_fixture_times_out_instead_of_accepting_baseline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    times = iter([0, 0, 61])
    monkeypatch.setattr(scale.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(scale.time, "sleep", lambda _: None)
    client = MagicMock()
    client.get.return_value.json.return_value = {"total_count": 14}

    with pytest.raises(pytest.fail.Exception, match="did not converge"):
        scale._wait_for_scale_subnet("http://dhcp", client, "198.18.0.0/16", 201)


def test_scale_fixture_does_not_retry_authorization_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    client = MagicMock()
    client.get.side_effect = requests.HTTPError(response=MagicMock(status_code=403))
    monkeypatch.setattr(scale.time, "monotonic", lambda: 0)
    sleep = MagicMock()
    monkeypatch.setattr(scale.time, "sleep", sleep)

    with pytest.raises(requests.HTTPError):
        scale._wait_for_scale_subnet("http://dhcp", client, "198.18.0.0/16", 201)

    sleep.assert_not_called()
