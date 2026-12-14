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
"""Local KEA Client for managing DHCP Configuration testing and reloads."""

from __future__ import annotations

import os
from configparser import ConfigParser
from enum import IntEnum
from math import isfinite
from typing import Any, Literal

import aiohttp

from nv_config_manager.common.config.loader import load_config

# Deprecated 1.x endpoint fallbacks: remove in the next major release (2.0).
# New deployments configure the role-specific endpoints in [dhcp.kea].
KEA_SERVER_ENV = "NV_CONFIG_MANAGER_KEA_SERVER"
KEA_PORT_ENV = "NV_CONFIG_MANAGER_KEA_PORT"

# [dhcp.kea] option for the total HTTP timeout (seconds) of each Kea control
# request, used when the caller does not pass ``timeout_seconds`` explicitly.
CLIENT_TIMEOUT_OPTION = "client_timeout_seconds"

# Default total HTTP timeout for a single Kea control request. Callers that wrap
# Kea calls in their own deadline (e.g. config-sync) should pass a value at or
# above it so this inner timeout never fires first.
DEFAULT_TIMEOUT_SECONDS = 10.0


def timeout_option(config: ConfigParser, option: str, default: float) -> float:
    """Return a positive, finite ``[dhcp.kea]`` timeout in seconds, or ``default`` if unset."""
    raw = config.get("dhcp.kea", option, fallback="").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"[dhcp.kea] {option} must be a number of seconds, got {raw!r}") from exc
    if not isfinite(value) or value <= 0:
        raise ValueError(f"[dhcp.kea] {option} must be a positive number of seconds, got {raw!r}")
    return value


class IpVersion(IntEnum):
    """Supported DHCP address families."""

    V4 = 4
    V6 = 6

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: Any, handler: Any) -> dict[str, Any]:
        """Expose stable enum names to generated API clients."""
        schema: dict[str, Any] = handler(core_schema)
        schema["x-enum-varnames"] = [member.name for member in cls]
        return schema


class KeaException(Exception):
    """KEA Exception Class."""


class KeaClient:
    """Async KEA REST Client."""

    @staticmethod
    def from_config(
        config: ConfigParser | None = None,
        attached: bool = False,
        timeout_seconds: float | None = None,
        *,
        bootstrap: bool = False,
    ) -> KeaClient:
        """Create a KEA client from the configured server and port.

        When ``attached`` is set, the client always targets the co-located Kea
        over localhost (same pod / shared network namespace).

        Refresh selects the INI bootstrap endpoint to validate and seed desired
        configuration before pods become Ready. Other callers use the regular
        Ready-only endpoint. If the role's INI key is absent, honor the legacy
        per-container environment value before falling back to the ordinary INI
        endpoint. This keeps old charts' bootstrap overrides working. Attached
        callers always use the local Kea process and ordinary INI port.

        ``timeout_seconds`` is the total HTTP timeout applied to each request.
        An explicit value wins; otherwise ``[dhcp.kea] client_timeout_seconds``
        is used when set, falling back to ``DEFAULT_TIMEOUT_SECONDS``.
        """
        if config is None:
            config = load_config()
        if timeout_seconds is None:
            timeout_seconds = timeout_option(config, CLIENT_TIMEOUT_OPTION, DEFAULT_TIMEOUT_SECONDS)
        if attached:
            host = "localhost"
            port = int(config["dhcp.kea"]["port"])
        else:

            def endpoint_value(option: str, legacy_env: str) -> str:
                key = f"bootstrap_{option}" if bootstrap else option
                if config.has_option("dhcp.kea", key):
                    return config.get("dhcp.kea", key)
                return os.environ.get(legacy_env) or config.get("dhcp.kea", option)

            host = endpoint_value("server", KEA_SERVER_ENV)
            port = int(endpoint_value("port", KEA_PORT_ENV))
        client = KeaClient(host=host, port=port, timeout_seconds=timeout_seconds)
        if not attached:
            prefix = "bootstrap_" if bootstrap else ""
            # Older INIs retain a single control agent for both families.
            host6 = config.get("dhcp.kea", f"{prefix}server_v6", fallback=host)
            port6 = config.getint("dhcp.kea", f"{prefix}port_v6", fallback=port)
            client.family_urls[6] = KeaClient(host6, port6).url
        return client

    def __init__(
        self,
        host: str | None = None,
        port: int = 8000,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        """Initialize a KEA REST Client.

        ``timeout_seconds`` bounds the total time of each HTTP request. Large
        ``config-set`` payloads can take longer than the default under load.
        """
        if not isfinite(timeout_seconds):
            raise ValueError(f"timeout_seconds must be a finite number, got {timeout_seconds}")
        if timeout_seconds <= 0:
            raise ValueError(f"timeout_seconds must be positive, got {timeout_seconds}")
        authority = f"[{host}]" if host and ":" in host and not host.startswith("[") else host
        self.url = f"http://{authority}:{port}/"
        self.family_urls: dict[int, str] = {}
        self.timeout_seconds = timeout_seconds
        self._session: aiohttp.ClientSession | None = None

    def _url_for(self, version: int | None) -> str:
        """Route family commands to their independently Ready control agents."""
        return self.family_urls.get(version, self.url) if version is not None else self.url

    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create the aiohttp session."""
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
            connector = aiohttp.TCPConnector()
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                connector=connector,
            )
        return self._session

    async def close(self) -> None:
        """Close the client session."""
        if self._session and not self._session.closed:
            await self._session.close()

    async def __aenter__(self) -> KeaClient:
        """Async context manager entry."""
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc_val: BaseException | None, exc_tb: object
    ) -> None:
        """Async context manager exit."""
        await self.close()

    async def status(self, version: int | None = None) -> Any:
        """Return the status of the KEA control agent, or of a DHCP server.

        ``status-get`` without a ``service`` is answered by kea-ctrl-agent about
        itself, so it stays ``result: 0`` even when kea-dhcp4 is dead. Pass
        ``version`` to have the control agent forward the command to that DHCP
        server instead; an unreachable server then returns a non-zero result.
        """
        data: dict[str, Any] = {"command": "status-get"}
        if version is not None:
            data["service"] = [f"dhcp{version}"]
        session = await self._get_session()
        try:
            async with session.post(self._url_for(version), json=data) as rsp:
                rsp.raise_for_status()
                return await rsp.json()
        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def test_config(
        self, configuration: dict[str, Any], version: int = 4
    ) -> tuple[bool, str | None]:
        """Test if a proposed configuration is valid."""
        data = {
            "command": "config-test",
            "service": [f"dhcp{version}"],
            "arguments": configuration,
        }
        session = await self._get_session()
        try:
            async with session.post(self._url_for(version), json=data) as rsp:
                result = await rsp.json()
                if result[0]["result"] != 0:
                    return False, result[0]["text"]
                return True, None
        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def set_config(self, configuration: dict[str, Any], version: int = 4) -> str | None:
        """Set the KEA DHCP Configuration.

        Returns the SHA-256 hash of the effective configuration reported by KEA
        (Kea 2.4+ returns this digest from ``config-set``). ``None`` is returned
        when the running KEA server predates hash support and omits it.
        """
        session = await self._get_session()
        try:
            # Set configuration in memory
            data = {
                "command": "config-set",
                "service": [f"dhcp{version}"],
                "arguments": configuration,
            }
            async with session.post(self._url_for(version), json=data) as rsp:
                result = await rsp.json()
                if result[0]["result"] != 0:
                    raise KeaException(f"Failed to set configuration: {result[0]['text']}")
                config_hash: str | None = result[0].get("arguments", {}).get("hash")

            # Persist configuration to disk
            data = {
                "command": "config-write",
                "service": [f"dhcp{version}"],
                "arguments": {"filename": f"/etc/kea/kea-dhcp{version}.conf"},
            }
            async with session.post(self._url_for(version), json=data) as rsp:
                result = await rsp.json()
                if result[0]["result"] != 0:
                    raise KeaException(
                        f"Failed to persist updated configuration to disk: {result[0]['text']}"
                    )

            return config_hash

        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def get_config_hash(self, version: int = 4) -> str | None:
        """Return the SHA-256 hash of the running KEA DHCP Configuration.

        Uses KEA's ``config-hash-get`` command (Kea 2.4+) to detect configuration
        drift cheaply, without comparing full ``config-get`` output (which
        contains KEA-generated defaults). ``None`` is returned when the running
        KEA server predates hash support and omits the digest.
        """
        data = {
            "command": "config-hash-get",
            "service": [f"dhcp{version}"],
        }
        session = await self._get_session()
        try:
            async with session.post(self._url_for(version), json=data) as rsp:
                result = await rsp.json()
                if result[0]["result"] != 0:
                    raise KeaException(f"Failed to get configuration hash: {result[0]['text']}")
                arguments: dict[str, Any] = result[0].get("arguments", {})
                config_hash: str | None = arguments.get("hash")
                return config_hash
        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def get_config(self, version: int = 4) -> list[dict[str, Any]]:
        """Return the running KEA DHCP Configuration."""
        session = await self._get_session()
        try:
            data = {
                "command": "config-get",
                "service": [f"dhcp{version}"],
            }
            async with session.post(self._url_for(version), json=data) as rsp:
                result: list[dict[str, Any]] = await rsp.json()
                return result

        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def _lease_command(
        self,
        operation: Literal["get", "del"],
        ip_address: str,
        version: IpVersion,
    ) -> list[dict[str, Any]]:
        """Run a lease command against the selected KEA service."""
        arguments: dict[str, Any] = {"ip-address": ip_address}
        if version == IpVersion.V6 and operation == "get":
            arguments["type"] = "IA_NA"
        data = {
            "command": f"lease{version}-{operation}",
            "service": [f"dhcp{version}"],
            "arguments": arguments,
        }
        session = await self._get_session()
        try:
            async with session.post(self._url_for(version), json=data) as rsp:
                rsp.raise_for_status()
                result: list[dict[str, Any]] = await rsp.json()
                return result
        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def get_lease(
        self,
        ip_address: str,
        version: IpVersion = IpVersion.V4,
    ) -> list[dict[str, Any]]:
        """Return one lease from the selected KEA service."""
        return await self._lease_command("get", ip_address, version)

    async def delete_lease(
        self,
        ip_address: str,
        version: IpVersion = IpVersion.V4,
    ) -> list[dict[str, Any]]:
        """Delete one lease from the selected KEA service."""
        return await self._lease_command("del", ip_address, version)

    async def get_lease_page(
        self,
        limit: int = 100,
        version: IpVersion = IpVersion.V4,
        from_address: str = "start",
    ) -> list[dict[str, Any]]:
        """Return a page of leases from the selected KEA service."""
        data = {
            "command": f"lease{version}-get-page",
            "service": [f"dhcp{version}"],
            "arguments": {"from": from_address, "limit": limit},
        }
        session = await self._get_session()
        try:
            async with session.post(self._url_for(version), json=data) as rsp:
                rsp.raise_for_status()
                result: list[dict[str, Any]] = await rsp.json()
                return result
        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc

    async def get_lease_statistics(self, version: int = 4) -> list[dict[str, Any]]:
        """Return lease counts from the shared database, independent of server counters."""
        data = {
            "command": f"stat-lease{version}-get",
            "service": [f"dhcp{version}"],
            "arguments": {},
        }
        session = await self._get_session()
        try:
            async with session.post(self._url_for(version), json=data) as rsp:
                rsp.raise_for_status()
                result: list[dict[str, Any]] = await rsp.json()
                return result
        except TimeoutError as exc:
            raise TimeoutError(
                "KEA Request timed out, are you running within a KEA Docker Container?"
            ) from exc
