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
"""Docker Registry V2 tag listing client.

Supports the full Docker V2 Bearer-token authentication flow used by
NVCR, Docker Hub, GCR, private OCI registries, and other production registries:

1. ``GET /v2/<repo>/tags/list`` → 401 with ``Www-Authenticate`` header
2. Parse the ``realm``, ``service``, and ``scope`` from that header
3. ``GET <realm>?service=...&scope=...`` with Basic-auth credentials
4. Retry the original request with ``Authorization: Bearer <token>``
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

_WWW_AUTH_RE = re.compile(r'(\w+)="([^"]*)"')
# Stop a registry that keeps returning new cursors from paging forever.
_MAX_TAG_PAGES = 1000


def _parse_www_authenticate(header: str) -> dict[str, str]:
    """Extract key=value pairs from a ``Www-Authenticate: Bearer ...`` header."""
    return dict(_WWW_AUTH_RE.findall(header))


def _fetch_bearer_token(
    www_auth: dict[str, str],
    username: str,
    password: str,
    timeout: int,
) -> str | None:
    """Request a bearer token from the auth realm using Basic credentials."""
    realm = www_auth.get("realm", "")
    if not realm:
        return None

    params: dict[str, str] = {}
    if "service" in www_auth:
        params["service"] = www_auth["service"]
    if "scope" in www_auth:
        params["scope"] = www_auth["scope"]

    auth = (username, password) if username and password else None
    try:
        resp = requests.get(realm, params=params, auth=auth, timeout=timeout)
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
    except Exception:
        return None

    return data.get("token") or data.get("access_token") or None


def list_tags(
    registry: str,
    repository: str,
    username: str = "",
    password: str = "",
    *,
    timeout: int = 15,
) -> tuple[list[str], str]:
    """Query a Docker V2 registry for available tags on *repository*.

    Returns ``(tags, error_message)``.  On success *error_message* is empty.
    On failure *tags* is empty and *error_message* describes what went wrong.
    """
    parts = registry.rstrip("/").split("/", 1)
    host = parts[0]
    path_prefix = parts[1] if len(parts) > 1 else ""

    full_repo = f"{path_prefix}/{repository}" if path_prefix else repository
    full_repo = full_repo.strip("/")

    url = f"https://{host}/v2/{full_repo}/tags/list"

    auth = (username, password) if username and password else None
    try:
        resp = requests.get(url, auth=auth, timeout=timeout)
    except requests.ConnectionError:
        return [], f"Cannot reach registry {host}: connection refused"
    except requests.RequestException as exc:
        return [], f"Registry query failed: {exc}"

    headers: dict[str, str] = {}
    if resp.status_code == 401:
        www_auth_header = resp.headers.get("Www-Authenticate", "")
        if "bearer" not in www_auth_header.lower():
            return [], "Authentication failed — registry requires credentials."

        bearer = _fetch_bearer_token(
            _parse_www_authenticate(www_auth_header), username, password, timeout
        )
        if not bearer:
            return (
                [],
                "Authentication failed — could not obtain bearer token. Check your registry key.",
            )

        auth = None
        headers = {"Authorization": f"Bearer {bearer}"}
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            return [], f"Registry query failed: {exc}"

    registry_url = urlsplit(url)
    seen = {url}
    tags: set[str] = set()
    while True:
        if not resp.ok:
            return _http_error(resp.status_code, resp.reason, full_repo, host)
        try:
            data = resp.json()
            if not isinstance(data, dict) or "tags" not in data or data.get("errors"):
                return [], "Unexpected response format from registry."
            if "name" in data and data["name"] != full_repo:
                return [], "Registry returned tags for a different repository."
            page = data["tags"]
            if page is not None:
                if not isinstance(page, list) or not all(isinstance(t, str) for t in page):
                    return [], "Unexpected response format from registry."
                tags.update(page)
            links = requests.utils.parse_header_links(resp.headers.get("Link", ""))
            next_links = [link for link in links if "next" in link.get("rel", "").lower().split()]
            if not next_links:
                break
            if len(next_links) > 1:
                return [], "Registry pagination provided multiple next pages."
            target = urlsplit(urljoin(resp.url, next_links[0]["url"]))
            next_url = target._replace(fragment="").geturl()
            if (
                target.scheme != "https"
                or target.hostname != registry_url.hostname
                or (target.port if target.port is not None else 443)
                != (registry_url.port if registry_url.port is not None else 443)
                or target.username is not None
                or target.password is not None
            ):
                return [], "Registry pagination link must use the same HTTPS origin."
            if next_url in seen:
                return [], "Registry pagination repeated a page."
            if len(seen) >= _MAX_TAG_PAGES:
                return [], "Registry pagination exceeded the page limit."
            seen.add(next_url)
            resp = requests.get(
                next_url, auth=auth, headers=headers, timeout=timeout, allow_redirects=False
            )
        except (KeyError, ValueError):
            return [], "Unexpected response format from registry."
        except requests.RequestException as exc:
            return [], f"Registry query failed: {exc}"

    return sorted((t for t in tags if not _ARCH_SUFFIX_RE.search(t)), key=_tag_sort_key), ""


_SEMVER_RE = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)"
    r"(?:-((?:rc|alpha|beta|dev)\.?\d*))?"
    r"$",
    re.IGNORECASE,
)

_ARCH_SUFFIX_RE = re.compile(r"-(arm64|amd64|linux|windows|s390x|ppc64le)$", re.IGNORECASE)

_PRERELEASE_ORDER = {"rc": 0, "beta": 1, "alpha": 2, "dev": 3}


def _prerelease_sort_key(pre: str) -> tuple[int, int]:
    """Return (kind_rank, number) for a pre-release label like 'rc1' or 'beta.2'."""
    pre_lower = pre.lower()
    for prefix, rank in _PRERELEASE_ORDER.items():
        if pre_lower.startswith(prefix):
            num_str = pre_lower[len(prefix) :].lstrip(".")
            num = int(num_str) if num_str.isdigit() else 0
            return rank, num
    return 99, 0


def _tag_sort_key(tag: str) -> tuple[int, tuple[int, ...], tuple[int, ...], str]:
    """Produce a sort key that orders tags: releases > pre-releases > other.

    Lower key values sort first. Within each tier, higher version numbers
    come first (achieved by negating the version components).
    """
    m = _SEMVER_RE.match(tag)
    if m:
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
        ver = (-major, -minor, -patch)
        pre = m.group(4)
        if pre:
            kind_rank, num = _prerelease_sort_key(pre)
            return (1, ver, (kind_rank, -num), tag)
        return (0, ver, (0, 0), tag)
    if tag == "latest":
        return (2, (0, 0, 0), (0, 0), tag)
    return (3, (0, 0, 0), (0, 0), tag)


def _http_error(code: int, reason: str, full_repo: str, host: str) -> tuple[list[str], str]:
    if code == 401:
        return [], "Authentication failed — check your registry key."
    if code == 404:
        return [], f"Repository '{full_repo}' not found on {host}."
    return [], f"Registry returned HTTP {code}: {reason}"
