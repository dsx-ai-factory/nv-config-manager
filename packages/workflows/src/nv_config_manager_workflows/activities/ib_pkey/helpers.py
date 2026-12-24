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
"""Support functions for InfiniBand PKey activities."""

from typing import Any

from temporalio.exceptions import ApplicationError

from nv_config_manager_workflows.activities.ib_pkey.models import PKEY_RESERVED
from nv_config_manager_workflows.activities.ib_pkey.resolution import normalize_ib_guid
from nv_config_manager_workflows.clients.ufm import UFMClient, UFMClientError


def validate_memberships_aligned(pkey: str, guids: list[str], memberships: list[str]) -> None:
    """Ensure ``memberships`` is index-aligned with ``guids``."""
    if len(memberships) != len(guids):
        raise ApplicationError(
            f"PKey {pkey}: memberships length ({len(memberships)}) must match "
            f"guids length ({len(guids)})",
            non_retryable=True,
        )


def pkey_guid_entries(
    pkey: str, pkey_data: dict[str, Any], *, allow_null: bool = False
) -> list[Any]:
    """Require the detail response requested with guids_data=true.

    A partition summary omits guids even when the partition has members.
    Treating that summary as empty would let a merge-and-PUT discard them.
    """
    if "guids" in pkey_data:
        entries = pkey_data["guids"]
        if isinstance(entries, list):
            return entries
        if allow_null and entries is None:
            return []
    raise ApplicationError(
        f"PKey {pkey}: UFM did not return a valid guids list for guids_data=true",
        non_retryable=True,
    )


def member_guid(pkey: str, entry: Any) -> str:
    """Normalize a member's GUID, also accepting bare GUIDs during verification."""
    raw_guid = entry.get("guid") if isinstance(entry, dict) else entry
    guid = normalize_ib_guid(raw_guid) if isinstance(raw_guid, str) else ""
    if not guid:
        raise ApplicationError(
            f"PKey {pkey}: member with no guid",
            non_retryable=True,
        )
    return guid


def record_membership(pkey: str, members: dict[str, str], guid: str, membership: str) -> None:
    """Collapse identical entries but never let response order choose a membership."""
    value = membership.strip().lower()
    if guid in members and members[guid] != value:
        raise ApplicationError(
            f"PKey {pkey}: conflicting memberships for GUID {guid}",
            non_retryable=True,
        )
    members[guid] = value


def requested_memberships(pkey: str, guids: list[str], memberships: list[str]) -> dict[str, str]:
    """Validate one request separately so it can change a current membership."""
    validate_memberships_aligned(pkey, guids, memberships)
    members: dict[str, str] = {}
    for guid, membership in zip(guids, memberships, strict=True):
        if not membership.strip():
            raise ApplicationError(f"PKey {pkey}: empty membership", non_retryable=True)
        record_membership(pkey, members, member_guid(pkey, guid), membership)
    return members


async def get_pkey_state(client: UFMClient, pkey: str) -> tuple[bool, dict[str, str], bool | None]:
    """Read a PKey's current members from UFM."""
    try:
        pkey_data = await client.request(
            "GET",
            f"/resources/pkeys/{pkey}",
            params={"guids_data": "true"},
        )
    except UFMClientError as e:
        if e.status_code != 404:
            raise
        return False, {}, None

    if not isinstance(pkey_data, dict):
        raise ApplicationError(
            f"PKey {pkey} returned an unexpected response from UFM",
            non_retryable=True,
        )

    members: dict[str, str] = {}
    # State reads allow an explicit null. Verification requires a list.
    for entry in pkey_guid_entries(pkey, pkey_data, allow_null=True):
        membership = entry.get("membership") if isinstance(entry, dict) else None
        if not isinstance(membership, str) or not membership.strip():
            raise ApplicationError(
                f"PKey {pkey}: UFM returned a member with no guid or membership: {entry!r}",
                non_retryable=True,
            )
        record_membership(pkey, members, member_guid(pkey, entry), membership)

    ip_over_ib = pkey_data.get("ip_over_ib")
    return True, members, ip_over_ib if isinstance(ip_over_ib, bool) else None


def parse_pkey_int(pkey_str: str) -> int:
    """Parse a PKey hex string to an integer, stripping the high bit."""
    return int(pkey_str, 16) & 0x7FFF


def extract_pkey_strings(raw: Any) -> list[str]:
    """Extract PKey hex strings from the UFM response.

    UFM may return pkeys as a dict (keys are pkey hex strings),
    a list of strings, or a list of dicts with a 'pkey' field.
    """
    if isinstance(raw, dict):
        return [str(k) for k in raw]
    if isinstance(raw, list):
        result: list[str] = []
        for item in raw:
            if isinstance(item, str):
                result.append(item)
            elif isinstance(item, dict) and "pkey" in item:
                result.append(str(item["pkey"]))
        return result
    return []


def find_next_available_pkey(existing: set[int], pkey_min: int, pkey_max: int) -> int | None:
    """Find the lowest available PKey value in the given range."""
    for candidate in range(pkey_min, pkey_max + 1):
        if candidate not in existing and candidate not in PKEY_RESERVED:
            return candidate
    return None


def verify_memberships(
    pkey: str,
    raw_guids: list[Any],
    expected_guids: list[str],
    expected_memberships: list[str],
) -> None:
    """Raise if any expected GUID's membership on UFM differs from what we set."""
    if len(expected_memberships) != len(expected_guids):
        raise ApplicationError(
            f"PKey {pkey}: expected_memberships length ({len(expected_memberships)}) "
            f"must match expected_guids length ({len(expected_guids)})",
            non_retryable=True,
        )

    membership_by_guid: dict[str, str] = {}
    for entry in raw_guids:
        if isinstance(entry, dict):
            guid = member_guid(pkey, entry)
            record_membership(pkey, membership_by_guid, guid, str(entry.get("membership", "")))

    desired = requested_memberships(pkey, expected_guids, expected_memberships)
    mismatches = {
        guid: (membership_by_guid.get(guid), expected)
        for guid, expected in desired.items()
        if membership_by_guid.get(guid) != expected
    }
    if mismatches:
        raise ApplicationError(
            f"PKey {pkey}: membership mismatch on UFM: {mismatches}",
            non_retryable=False,
        )
