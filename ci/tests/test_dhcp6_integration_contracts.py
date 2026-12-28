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
"""Exercise site-aware IPv6 test contracts without Kubernetes or live services."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import requests

ROOT = Path(__file__).resolve().parents[2]
URL = "https://dhcp.example"
EMPTY = {"subnet6": [], "reservations": []}
CONFIG = {
    "subnet6": [
        {
            "id": 27,
            "subnet": "2001:db8:123::/64",
            "pools": [{"pool": "2001:db8:123::10 - 2001:db8:123::20"}],
            "reservations": [{"duid": "00:03:00:01:AA:BB", "ip-addresses": ["2001:db8:123::5"]}],
        }
    ],
}


def load(name: str, filename: str, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    path = ROOT / "src/tests/integration" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def modules(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, ModuleType]:
    state = load("tests.integration.dhcp6_state", "dhcp6_state.py", monkeypatch)
    tests = load("_dhcp6_contract_tests", "test_dhcp_ipv6.py", monkeypatch)
    clock = SimpleNamespace(now=0)

    def sleep(_seconds: float) -> None:
        clock.now += 30

    monkeypatch.setattr(tests, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    return state, tests


def response(payload: Any, status: int = 200) -> requests.Response:
    result = requests.Response()
    result.status_code = status
    result.url = URL
    result._content = json.dumps(payload).encode()
    return result


def kea(config: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"result": 0, "arguments": {"Dhcp6": config}}]


def test_disabled_skips_without_contacting_kea(modules: tuple) -> None:
    _state, tests = modules
    client = Mock()
    with pytest.raises(pytest.skip.Exception, match="disabled"):
        tests.dhcp6_config.__wrapped__(client, URL, {"enabled": False, "desired": None})
    client.get.assert_not_called()


def test_empty_enabled_site_is_valid(modules: tuple) -> None:
    state, tests = modules
    client = Mock(get=Mock(return_value=response(kea({}))))
    assert tests._wait_for_dhcp6_config(client, URL, state.contract_config({})) == {}
    assert client.get.call_count == 1


def test_waits_for_expected_configuration(modules: tuple) -> None:
    state, tests = modules
    client = Mock(get=Mock(side_effect=[response(kea({})), response(kea(CONFIG))]))
    assert tests._wait_for_dhcp6_config(client, URL, state.contract_config(CONFIG)) == CONFIG
    assert client.get.call_count == 2


@pytest.mark.parametrize("status", [200, 503])
def test_missing_intent_or_enabled_outage_fails(modules: tuple, status: int) -> None:
    state, tests = modules
    client = Mock(get=Mock(return_value=response(kea({}), status)))
    with pytest.raises(pytest.fail.Exception, match="did not converge"):
        tests._wait_for_dhcp6_config(client, URL, state.contract_config(CONFIG))


def test_authentication_failure_is_not_disabled(modules: tuple) -> None:
    _state, tests = modules
    client = Mock(get=Mock(return_value=response({}, 401)))
    with pytest.raises(requests.HTTPError):
        tests._wait_for_dhcp6_config(client, URL, EMPTY)
    assert client.get.call_count == 1


def test_wrong_family_fails(modules: tuple) -> None:
    _state, tests = modules
    client = Mock(get=Mock(return_value=response([{"result": 0, "arguments": {"Dhcp4": {}}}])))
    with pytest.raises(AssertionError, match="Wrong DHCP family"):
        tests._wait_for_dhcp6_config(client, URL, EMPTY)


@pytest.mark.parametrize(
    "resource,field", [("lease", "leases"), ("reservation", "reservations"), ("pool", "pools")]
)
def test_empty_collections_are_valid(modules: tuple, resource: str, field: str) -> None:
    _state, tests = modules
    client = Mock(
        get=Mock(return_value=response({field: [], "total_count": 0, "next_cursor": None}))
    )
    tests.test_dhcp6_collection_pagination(client, URL, {}, resource, field)


def test_missing_configured_reservation_is_not_an_empty_site(modules: tuple) -> None:
    _state, tests = modules
    client = Mock(
        get=Mock(return_value=response({"reservations": [], "total_count": 0, "next_cursor": None}))
    )
    with pytest.raises(AssertionError):
        tests.test_dhcp6_collection_pagination(client, URL, CONFIG, "reservation", "reservations")


def test_pagination_follows_site_records(modules: tuple) -> None:
    _state, tests = modules
    records = [{"ip_address": f"2001:db8::a:{i}"} for i in range(1, 4)]
    config = {"reservations": [{"duid": str(i)} for i in range(3)]}
    client = Mock(
        get=Mock(
            side_effect=[
                response({"reservations": records[:2], "total_count": 3, "next_cursor": "next"}),
                response({"reservations": records[2:], "total_count": 3, "next_cursor": None}),
            ]
        )
    )
    tests.test_dhcp6_collection_pagination(client, URL, config, "reservation", "reservations")
    assert client.get.call_args_list[1].kwargs["params"]["cursor"] == "next"


def test_no_duid_skips_only_lookup(modules: tuple) -> None:
    _state, tests = modules
    with pytest.raises(pytest.skip.Exception, match="No native DUID"):
        tests.test_dhcp6_native_duid_reservation_lookup(Mock(), URL, {})


def test_expected_duid_lookup_failure_does_not_skip(modules: tuple) -> None:
    _state, tests = modules
    client = Mock(get=Mock(return_value=response({}, 404)))
    with pytest.raises(requests.HTTPError):
        tests.test_dhcp6_native_duid_reservation_lookup(client, URL, CONFIG)


@pytest.mark.parametrize(
    "state",
    [
        {"enabled": False, "desired": None},
        {"enabled": True, "desired": EMPTY},
        {
            "enabled": True,
            "desired": {
                "subnet6": [{"subnet": "2001:db8::/64", "reservations": []}],
                "reservations": [],
            },
        },
    ],
)
def test_ci_requires_seeded_data(modules: tuple, state: dict) -> None:
    _helper, tests = modules
    with pytest.raises(AssertionError):
        tests.test_ci_dhcp6_seed_data(state, Mock(), URL)


def test_contract_ignores_ids_defaults_and_options(modules: tuple) -> None:
    helper, _tests = modules
    actual = {
        "subnet6": [
            {**CONFIG["subnet6"][0], "id": 999, "option-data": [{"data": "DUMMY-PRIVATE-OPTION"}]}
        ]
    }
    assert helper.contract_config(actual) == helper.contract_config(CONFIG)
    assert "DUMMY-PRIVATE-OPTION" not in json.dumps(helper.contract_config(actual))
    assert helper._pool("2001:db8::/120") == helper._pool("2001:db8:: - 2001:db8::ff")


def remote(monkeypatch: pytest.MonkeyPatch, helper: ModuleType, output: str, code: int = 0) -> Mock:
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    monkeypatch.delenv("NV_CONFIG_MANAGER_INI", raising=False)
    lookup = subprocess.CompletedProcess(
        [], 0, json.dumps({"items": [{"metadata": {"name": "site-nvcm-ztp"}}]}), ""
    )
    inspect = subprocess.CompletedProcess([], code, output, "DUMMY-PRIVATE-ERROR")
    run = Mock(side_effect=[lookup, inspect])
    monkeypatch.setattr(helper.subprocess, "run", run)
    return run


def test_reads_target_release_and_explicit_disabled_state(
    modules: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper, _tests = modules
    state = {"enabled": False, "desired": None}
    run = remote(monkeypatch, helper, helper.PREFIX + json.dumps(state))
    assert helper.read_state("site") == state
    assert "deployment/site-nvcm-ztp" in run.call_args_list[1].args[0]
    assert run.call_args_list[0].args[0][4] == "site"
    assert "PYTHONPATH=/code/nv-config-manager/src" not in run.call_args_list[1].args[0]


@pytest.mark.parametrize("pod_namespace", ["site", "other"])
def test_in_pod_probe_checks_namespace_and_preserves_provider_path(
    modules: tuple, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pod_namespace: str
) -> None:
    helper, _tests = modules
    ini = tmp_path / "config.ini"
    ini.write_text("[dhcp.kea]\ndhcp6_enabled=false\n")
    namespace_file = tmp_path / "namespace"
    namespace_file.write_text(pod_namespace + "\n")
    monkeypatch.setattr(helper, "SERVICE_ACCOUNT_NAMESPACE", namespace_file)
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "kubernetes.example")
    monkeypatch.setenv("NV_CONFIG_MANAGER_INI", str(ini))
    monkeypatch.setenv("PYTHONPATH", "/plugins/provider")
    state = {"enabled": False, "desired": None}
    run = Mock(return_value=subprocess.CompletedProcess([], 0, helper.PREFIX + json.dumps(state)))
    monkeypatch.setattr(helper.subprocess, "run", run)
    if pod_namespace != "site":
        with pytest.raises(RuntimeError, match="does not belong to the requested namespace"):
            helper.read_state("site")
        run.assert_not_called()
        return
    assert helper.read_state("site") == state
    run.assert_called_once()
    assert run.call_args.args[0] == [sys.executable, "-c", helper.PROBE]
    assert run.call_args.kwargs["env"]["PYTHONPATH"].endswith("/plugins/provider")
    assert run.call_args.kwargs["env"]["NV_CONFIG_MANAGER_INI"] == str(ini)


def test_ambiguous_target_fails_before_exec(
    modules: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper, _tests = modules
    run = remote(monkeypatch, helper, "unused")
    run.side_effect = [subprocess.CompletedProcess([], 0, '{"items": [{}, {}]}')]
    with pytest.raises(RuntimeError, match="Expected one target"):
        helper.read_state("site")
    run.assert_called_once()


@pytest.mark.parametrize(
    "output,code",
    [("not state", 0), ('NVCM_DHCP6_STATE:{"enabled":"false"}', 0), ("DUMMY-PRIVATE-OUTPUT", 1)],
)
def test_inspection_errors_do_not_become_skips_or_leak(
    modules: tuple, monkeypatch: pytest.MonkeyPatch, output: str, code: int
) -> None:
    helper, _tests = modules
    remote(monkeypatch, helper, output, code)
    with pytest.raises(RuntimeError) as error:
        helper.read_state("site")
    assert "DUMMY-PRIVATE" not in str(error.value)


@pytest.mark.parametrize("enabled", [False, True])
def test_probe_reads_flag_and_current_dcim_intent(
    modules: tuple,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    enabled: bool,
) -> None:
    helper, _tests = modules
    client = object()

    @asynccontextmanager
    async def session() -> AsyncIterator[object]:
        yield client

    generate = AsyncMock(return_value={"Dhcp6": CONFIG})
    packages = {
        "nv_config_manager.common.config": SimpleNamespace(
            load_config=lambda: SimpleNamespace(getboolean=lambda *args: enabled)
        ),
        "nv_config_manager.dcim.registry": SimpleNamespace(dcim_client_session=session),
        "nv_config_manager.dhcp.kea_dhcp_confgen": SimpleNamespace(generate_config=generate),
    }
    for name, module in packages.items():
        monkeypatch.setitem(sys.modules, name, module)
    exec(compile(helper.PROBE, "dhcp6-probe", "exec"), {})
    state = json.loads(capsys.readouterr().out.split(helper.PREFIX)[1])
    assert state["enabled"] is enabled
    if enabled:
        generate.assert_awaited_once_with(client, version=6)
        assert state["desired"] == helper.contract_config(CONFIG)
    else:
        generate.assert_not_awaited()
        assert state["desired"] is None
