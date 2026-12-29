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
import json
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
dhcp6_state = _load_module("nvcm_dhcp6_state", ROOT / "src/tests/integration/dhcp6_state.py")
with patch.dict(sys.modules, {"tests.integration.dhcp6_state": dhcp6_state}):
    ipv6 = _load_module("nvcm_ipv6_fixture", ROOT / "src/tests/integration/test_dhcp_ipv6.py")


@pytest.mark.parametrize("reverse", [False, True])
def test_scale_fixture_selects_ipv4_independently_of_deployment_order(
    monkeypatch: pytest.MonkeyPatch, reverse: bool
) -> None:
    deployments = [
        {
            "spec": {
                "selector": {"matchLabels": {"app": f"dhcp-v{family}"}},
                "template": {"spec": {"containers": [{"name": f"config-sync-v{family}"}]}},
            }
        }
        for family in (4, 6)
    ]
    run = MagicMock(
        side_effect=[
            MagicMock(
                returncode=0,
                stdout=json.dumps({"items": deployments[::-1] if reverse else deployments}),
            ),
            MagicMock(returncode=0, stdout="ipv4-pod"),
        ]
    )
    monkeypatch.setattr(scale.subprocess, "run", run)
    assert scale._get_dhcp_pod("test") == "ipv4-pod"
    assert "app=dhcp-v4" in run.call_args_list[1].args[0]


@pytest.mark.parametrize("fail", [False, True])
def test_static_fixture_is_deleted_after_success_or_failure(fail: bool) -> None:
    adapter = NautobotIntegrationAdapter("http://nautobot", "test-token")
    adapter.session = MagicMock()
    adapter.session.get.return_value.json.return_value = {"results": [{"id": "schema-id"}]}
    adapter.session.post.return_value.json.return_value = {
        "id": "created-id",
        "config_context_schema": {"id": "schema-id", "object_type": "extras.configcontextschema"},
    }
    subnet = scale._scaled_dhcp4_config({"subnet4": []}, 201)[0]["subnet4"][-1]

    try:
        with adapter.temporary_dhcp_subnet(subnet):
            payload = adapter.session.post.call_args.kwargs["json"]
            # The DHCP refresh reads only contexts linked to this schema, and
            # Nautobot silently drops unknown fields such as "schema".
            assert payload["config_context_schema"] == "schema-id"
            assert "schema" not in payload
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


@pytest.mark.parametrize("linked_schema", [None, {"id": "other-schema"}])
def test_static_fixture_rejects_context_not_linked_to_static_data_schema(
    linked_schema: dict[str, str] | None,
) -> None:
    adapter = NautobotIntegrationAdapter("http://nautobot", "test-token")
    adapter.session = MagicMock()
    # Only the schema lookup is expected: the rejected context is deleted by its
    # known ID, so cleanup must not depend on a second (name) lookup.
    adapter.session.get.side_effect = [
        MagicMock(json=lambda: {"results": [{"id": "schema-id"}]}),
    ]
    adapter.session.post.return_value.json.return_value = {
        "id": "created-id",
        "config_context_schema": linked_schema,
    }

    with pytest.raises(AssertionError, match="Kea static-data schema"):
        with adapter.temporary_dhcp_subnet({"subnet": "198.18.0.0/16"}):
            pytest.fail("An unlinked context would never reach the DHCP refresh")
    assert adapter.session.get.call_count == 1
    adapter.session.delete.assert_called_once_with(
        "http://nautobot/api/extras/config-contexts/created-id/", timeout=30
    )


def test_static_fixture_reports_rejection_when_id_cleanup_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    adapter = NautobotIntegrationAdapter("http://nautobot", "test-token")
    adapter.session = MagicMock()
    adapter.session.get.side_effect = [
        MagicMock(json=lambda: {"results": [{"id": "schema-id"}]}),
    ]
    adapter.session.post.return_value.json.return_value = {
        "id": "created-id",
        "config_context_schema": None,
    }
    adapter.session.delete.side_effect = requests.ConnectionError("cleanup unavailable")

    # The schema rejection, not the cleanup error, is what the test reports.
    with pytest.raises(AssertionError, match="Kea static-data schema"):
        with adapter.temporary_dhcp_subnet({"subnet": "198.18.0.0/16"}):
            pytest.fail("An unlinked context would never reach the DHCP refresh")
    adapter.session.delete.assert_called_once_with(
        "http://nautobot/api/extras/config-contexts/created-id/", timeout=30
    )
    assert "Failed to clean up temporary DHCP context" in caplog.text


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


@pytest.mark.parametrize("failure_point", ["post", "status", "json"])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_static_fixture_recovers_context_after_ambiguous_creation(
    failure_point: str, cleanup_fails: bool
) -> None:
    adapter = NautobotIntegrationAdapter("http://nautobot", "test-token")
    adapter.session = MagicMock()
    lookup = MagicMock()
    adapter.session.get.side_effect = [
        MagicMock(json=lambda: {"results": [{"id": "schema-id"}]}),
        lookup,
    ]
    error = requests.Timeout("creation outcome unknown")
    response = adapter.session.post.return_value
    if failure_point == "post":
        adapter.session.post.side_effect = error
    elif failure_point == "status":
        response.raise_for_status.side_effect = error
    else:
        response.json.side_effect = error

    def matching_contexts() -> dict[str, Any]:
        name = adapter.session.post.call_args.kwargs["json"]["name"]
        return {
            "results": [{"name": name, "id": "created-id"}, {"name": "unrelated", "id": "keep"}]
        }

    lookup.json.side_effect = matching_contexts
    if cleanup_fails:
        adapter.session.delete.side_effect = requests.ConnectionError("cleanup unavailable")
    with pytest.raises(requests.Timeout) as raised:
        with adapter.temporary_dhcp_subnet({"subnet": "198.18.0.0/16"}):
            pytest.fail("An uncertain creation must never enter the context body")
    assert raised.value is error
    name = adapter.session.post.call_args.kwargs["json"]["name"]
    adapter.session.get.assert_called_with(
        "http://nautobot/api/extras/config-contexts/", params={"name": name}, timeout=30
    )
    adapter.session.delete.assert_called_once_with(
        "http://nautobot/api/extras/config-contexts/created-id/", timeout=30
    )


@pytest.mark.parametrize("first_observed", ["empty", "connection", "unready"])
def test_ipv6_fixture_waits_for_running_subnets(
    monkeypatch: pytest.MonkeyPatch, first_observed: str
) -> None:
    config = {"subnet6": [{"subnet": "fd00::/64"}]}
    ready = [{"result": 0, "arguments": {"Dhcp6": config}}]
    first = {
        "empty": [{"result": 0, "arguments": {"Dhcp6": {"subnet6": []}}}],
        "connection": requests.ConnectionError("not ready"),
        "unready": requests.HTTPError(response=MagicMock(status_code=503)),
    }[first_observed]
    get = MagicMock(side_effect=[first, ready])
    monkeypatch.setattr(ipv6, "_get", get)
    monkeypatch.setattr(ipv6.time, "monotonic", lambda: 0)
    sleep = MagicMock()
    monkeypatch.setattr(ipv6.time, "sleep", sleep)
    desired = dhcp6_state.contract_config(config)
    assert ipv6._wait_for_dhcp6_config(MagicMock(), "http://dhcp", desired) == config
    assert get.call_count == 2
    sleep.assert_called_once_with(1)


def test_ipv6_fixture_timeout_rejects_missing_configured_subnets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    times = iter([0, 0, 61])
    monkeypatch.setattr(ipv6.time, "monotonic", lambda: next(times))
    monkeypatch.setattr(ipv6.time, "sleep", lambda _: None)
    payload = [{"result": 0, "arguments": {"Dhcp6": {"subnet6": []}}}]
    monkeypatch.setattr(ipv6, "_get", lambda *args, **kwargs: payload)
    desired = dhcp6_state.contract_config({"subnet6": [{"subnet": "fd00::/64"}]})
    with pytest.raises(pytest.fail.Exception, match="did not converge.*DCIM intent"):
        ipv6._wait_for_dhcp6_config(MagicMock(), "http://dhcp", desired)


def test_ipv6_fixture_fails_fast_on_authorization_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ipv6, "_get", MagicMock(side_effect=requests.HTTPError(response=MagicMock(status_code=403)))
    )
    sleep = MagicMock()
    monkeypatch.setattr(ipv6.time, "sleep", sleep)
    with pytest.raises(requests.HTTPError):
        ipv6._wait_for_dhcp6_config(MagicMock(), "http://dhcp", dhcp6_state.contract_config({}))
    sleep.assert_not_called()


def test_ipv6_fixture_accepts_an_enabled_empty_site(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = [{"result": 0, "arguments": {"Dhcp6": {"subnet6": []}}}]
    get = MagicMock(return_value=payload)
    monkeypatch.setattr(ipv6, "_get", get)
    desired = dhcp6_state.contract_config({})
    assert ipv6._wait_for_dhcp6_config(MagicMock(), "http://dhcp", desired) == {"subnet6": []}
    get.assert_called_once()


def test_ipv6_fixture_skips_only_when_disabled() -> None:
    client = MagicMock()
    with pytest.raises(pytest.skip.Exception, match="disabled"):
        ipv6.dhcp6_config.__wrapped__(client, "http://dhcp", {"enabled": False, "desired": None})
    client.get.assert_not_called()
