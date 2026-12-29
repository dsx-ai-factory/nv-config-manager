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
"""Configuration-aware IPv6 DHCP API integration contracts.

These exercise Kea6 through the administrative API. They do not establish that
client packets crossed an IPv6 load balancer; transport coverage is separate.
"""

import base64
import ipaddress
import time
from typing import Any

import pytest
import requests

from tests.integration.dhcp6_state import contract_config, read_state

pytestmark = [pytest.mark.integration, pytest.mark.ipv6, pytest.mark.timeout(180)]


def _get(client: requests.Session, base_url: str, path: str, **params: Any) -> Any:
    response = client.get(f"{base_url}{path}", params=params, timeout=30)
    response.raise_for_status()
    return response.json()


def _wait_for_dhcp6_config(
    client: requests.Session, base_url: str, desired: dict[str, Any]
) -> dict[str, Any]:
    """Wait for running address data to match DCIM intent, including empty sites."""
    deadline = time.monotonic() + 60
    last_observed = "no response"
    while time.monotonic() < deadline:
        try:
            payload = _get(client, base_url, "/config", ip_version=6)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_observed = type(exc).__name__
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code not in (500, 502, 503, 504):
                raise
            last_observed = f"HTTP {exc.response.status_code}"
        else:
            assert isinstance(payload, list) and len(payload) == 1, "Invalid Kea6 response"
            result = payload[0]
            assert result["result"] == 0, "Kea6 config request was unsuccessful"
            arguments = result["arguments"]
            assert "Dhcp6" in arguments and "Dhcp4" not in arguments, "Wrong DHCP family"
            config = arguments["Dhcp6"]
            assert isinstance(config, dict), "Invalid DHCPv6 configuration"
            if contract_config(config) == desired:
                return config
            last_observed = "running address configuration differs from DCIM intent"
        time.sleep(1)
    pytest.fail(f"IPv6 configuration did not converge; last observed: {last_observed}")


@pytest.fixture(scope="module")
def dhcp6_state(config_manager_namespace: str) -> dict[str, Any]:
    """Read the target feature setting and current intent without changing either."""
    return read_state(config_manager_namespace)


@pytest.fixture(scope="module")
def dhcp6_config(
    dhcp_client: requests.Session, dhcp_api_url: str, dhcp6_state: dict[str, Any]
) -> dict[str, Any]:
    """Skip only when disabled; require enabled Kea6 to apply the actual intent."""
    if not dhcp6_state["enabled"]:
        pytest.skip("DHCPv6 is disabled in the target configuration")
    return _wait_for_dhcp6_config(dhcp_client, dhcp_api_url, dhcp6_state["desired"])


@pytest.mark.ci_only
def test_ci_dhcp6_seed_data(
    dhcp6_state: dict[str, Any], dhcp_client: requests.Session, dhcp_api_url: str
) -> None:
    """CI's seeded topology must actually exercise IPv6 subnet and DUID paths."""
    assert dhcp6_state["enabled"], "The CI profile must enable DHCPv6"
    desired = dhcp6_state["desired"]
    assert desired["subnet6"], "CI topology did not publish IPv6 subnets"
    reservations = list(desired["reservations"])
    for subnet in desired["subnet6"]:
        reservations.extend(subnet["reservations"])
    assert any(r.get("duid") and r["ip-addresses"] for r in reservations), (
        "CI topology did not publish a native DUID address reservation"
    )
    _wait_for_dhcp6_config(dhcp_client, dhcp_api_url, desired)


def test_dhcp6_running_subnets(dhcp6_config: dict[str, Any]) -> None:
    """The reconciled server exposes native IPv6 subnet configuration."""
    for subnet in dhcp6_config.get("subnet6", []):
        assert ipaddress.ip_network(subnet["subnet"]).version == 6


@pytest.mark.parametrize(
    "resource,field", [("lease", "leases"), ("reservation", "reservations"), ("pool", "pools")]
)
def test_dhcp6_collection_pagination(
    dhcp_client: requests.Session,
    dhcp_api_url: str,
    dhcp6_config: dict[str, Any],
    resource: str,
    field: str,
) -> None:
    """Every page stays in the requested family and cursors make progress."""
    cursor = None
    seen: set[str] = set()
    records = []
    total = None
    for _ in range(100):
        params: dict[str, Any] = {"ip_version": 6, "limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        page = _get(dhcp_client, dhcp_api_url, f"/{resource}", **params)
        assert isinstance(page[field], list) and len(page[field]) <= 2, page
        if resource != "lease":
            if total is None:
                total = page["total_count"]
            assert page["total_count"] == total, "Configuration changed during pagination"
        for record in page[field]:
            if resource == "pool":
                assert ipaddress.ip_network(record["subnet"]).version == 6
            else:
                if record.get("ip_address") is not None:
                    assert ipaddress.ip_address(record["ip_address"]).version == 6
                if resource == "lease":
                    assert record.get("duid"), record
            records.append(record)
        cursor = page["next_cursor"]
        if cursor is None:
            break
        assert cursor not in seen, "DHCPv6 pagination repeated a cursor"
        seen.add(cursor)
    else:
        pytest.fail("DHCPv6 collection did not finish within 100 pages")
    if total is not None:
        assert len(records) == total
        if resource == "pool":
            # Reservation-only subnets are valid: reject an empty API result
            # only when the running configuration actually contains pools.
            expected = sum(
                len(subnet.get("pools", [])) for subnet in dhcp6_config.get("subnet6", [])
            )
            assert len(records) == expected
        else:
            expected = len(dhcp6_config.get("reservations", [])) + sum(
                len(subnet.get("reservations", [])) for subnet in dhcp6_config.get("subnet6", [])
            )
            assert len(records) == expected


def test_dhcp6_native_duid_reservation_lookup(
    dhcp_client: requests.Session, dhcp_api_url: str, dhcp6_config: dict[str, Any]
) -> None:
    """A native DUID and IPv6 reservation survive normalization and family inference."""
    reservations = list(dhcp6_config.get("reservations", []))
    for subnet in dhcp6_config.get("subnet6", []):
        reservations.extend(subnet.get("reservations", []))
    reserved = next((r for r in reservations if r.get("duid") and r.get("ip-addresses")), None)
    if reserved is None:
        pytest.skip("No native DUID address reservation is configured for this site")
    address = str(ipaddress.ip_address(reserved["ip-addresses"][0]))
    explicit = _get(dhcp_client, dhcp_api_url, f"/reservation/{address}", ip_version=6)
    inferred = _get(dhcp_client, dhcp_api_url, f"/reservation/{address}")
    assert inferred == explicit
    assert explicit["ip_address"] == address
    assert explicit["identifier_type"] == "duid"
    assert explicit["identifier"].lower() == reserved["duid"].lower()


@pytest.mark.parametrize("resource", ["lease", "reservation", "pool"])
def test_dhcp6_rejects_ipv4_subnet_filter(
    dhcp_client: requests.Session, dhcp_api_url: str, resource: str
) -> None:
    """A family mismatch fails rather than returning an empty success page."""
    response = dhcp_client.get(
        f"{dhcp_api_url}/{resource}",
        params={"ip_version": "6", "subnet": "192.0.2.0/24"},
        timeout=30,
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("resource", ["lease", "reservation", "pool"])
def test_dhcp6_rejects_ipv4_cursor(
    dhcp_client: requests.Session, dhcp_api_url: str, resource: str
) -> None:
    """An IPv4 cursor cannot select or page the IPv6 server."""
    value = "192.0.2.1" if resource == "lease" else f"{resource}:4:1"
    cursor = base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")
    response = dhcp_client.get(
        f"{dhcp_api_url}/{resource}", params={"ip_version": "6", "cursor": cursor}, timeout=30
    )
    assert response.status_code == 422, response.text


def test_ipv4_remains_the_default(dhcp_client: requests.Session, dhcp_api_url: str) -> None:
    """Enabling DHCPv6 keeps the existing administrative API default."""
    default = _get(dhcp_client, dhcp_api_url, "/config")
    explicit = _get(dhcp_client, dhcp_api_url, "/config", ip_version=4)
    assert default == explicit
    assert default[0]["result"] == 0
    assert "Dhcp4" in default[0]["arguments"]
    assert "Dhcp6" not in default[0]["arguments"]
