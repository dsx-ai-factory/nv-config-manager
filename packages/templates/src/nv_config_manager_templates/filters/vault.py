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
"""Custom vault filters."""

import configparser
import os
import pathlib

import hvac
from passlib.hash import cisco_type7, md5_crypt, sha512_crypt

from nv_config_manager_templates.filters import FilterException, TemplateConfigurationException


def _hvac_client():
    """Return a Hashicorp Vault client for the Vault named in VAULT_ADDR.

    There is no default address, so an unconfigured render fails instead of
    sending the local Vault token to a server the user did not choose.
    """
    url = os.getenv("VAULT_ADDR", "").strip()
    if not url:
        raise TemplateConfigurationException(
            "No Vault address configured. Set VAULT_ADDR (and VAULT_NAMESPACE if your "
            "Vault uses namespaces), set NV_CONFIG_MANAGER_CONFIG_SECRET_PATH to read "
            "secrets from a file, or set NV_CONFIG_MANAGER_SKIP_VAULT=1 to render "
            "placeholders."
        )
    # TODO: Detect AWS and extract token from environment
    token_path = pathlib.Path("~/.vault-token").expanduser()
    with open(token_path, encoding="utf-8") as f:
        token = f.read()
    return hvac.Client(
        url=url, verify=True, namespace=os.getenv("VAULT_NAMESPACE") or None, token=token
    )


def load_secret(value: str, region: str = None, site: str = None) -> str:
    """Load a secret value from a given path."""
    if not isinstance(value, str) or not value.strip():
        raise FilterException("Secret lookup requires a nonempty secret key.")
    if any(
        scope is not None and (not isinstance(scope, str) or not scope.strip())
        for scope in (site, region)
    ):
        raise FilterException("Secret lookup requires a nonempty site or region name.")
    site_slug = site.replace(" ", "-").lower() if site else None
    region_slug = region.replace(" ", "-").lower() if region else None
    if region:
        path = f"nvdc-net/kiwi/region/{region_slug}/config_secrets"
    elif site:
        path = f"nvdc-net/kiwi/site/{site_slug}/config_secrets"
    else:
        raise FilterException("Must supply site or region for key lookup.")

    # Return the path/key if we're skipping vault lookups
    # this is useful for local renders and unit testing
    if os.getenv("NV_CONFIG_MANAGER_SKIP_VAULT") == "1":
        return f"{path}:{value}"

    # If we're running in a K8s environment with vault agent injector
    # the secrets will be synced to a file by the injector
    if os.getenv("NV_CONFIG_MANAGER_CONFIG_SECRET_PATH"):
        parser = configparser.ConfigParser(interpolation=None)
        if not parser.read(os.getenv("NV_CONFIG_MANAGER_CONFIG_SECRET_PATH")):
            raise TemplateConfigurationException("Could not read the configured secrets file.")
        if region:
            section = f"region.{region_slug}"
        elif site:
            section = f"site.{site_slug}"
        try:
            return parser[section][value]
        except KeyError as exc:
            raise FilterException(
                f"Secret {value} not found for {region if region else site}."
            ) from exc

    client = _hvac_client()
    rsp = client.secrets.kv.read_secret_version(path=path, mount_point="secrets")
    # Malformed dependency responses are operational failures. Only a missing
    # key within a valid secret payload is an actionable template input error.
    secrets = rsp["data"]["data"]
    try:
        return secrets[value]
    except KeyError as exc:
        raise FilterException(
            f"Secret {value} not found for {region if region else site}."
        ) from exc


def encrypt(value: str, algo: str, site: str | None = None) -> str:
    """Encrypt a secret using the given algorithm.

    Args:
        value: The secret value to encrypt
        algo: The algorithm to use (sha512, md5, ciscot7)
        site: Optional site name to use for salt lookup
    """
    if algo not in ("sha512", "md5", "ciscot7"):
        raise FilterException(f"No encryption implementation present for {algo}.")
    if not isinstance(value, str):
        raise FilterException("Encryption input must be a string.")

    # Fetch secrets outside the validation block so dependency failures retain
    # their original types, including ValueError/TypeError from a broken client.
    salt = None
    if site:
        # If skipping vault, use static salt for testing
        if os.getenv("NV_CONFIG_MANAGER_SKIP_VAULT") == "1":
            salt = "0" if algo == "ciscot7" else "H0QFj2rx"
        else:
            if algo == "ciscot7":
                salt = load_secret("hash_salt_t7", site=site)
            else:
                salt = load_secret("hash_salt", site=site)

    if site and (not isinstance(salt, str) or not salt.strip()):
        raise FilterException(f"Invalid {algo} salt value for site {site}.")
    try:
        if algo == "sha512":
            # Keep fixed rounds so they are excluded from the final hash string.
            return sha512_crypt.using(rounds=5000, salt=salt).hash(value)
        if algo == "md5":
            return md5_crypt.using(salt=salt).hash(value)
        salt_int = int(salt) if salt else None
        return cisco_type7.using(salt=salt_int).hash(value)
    except (TypeError, ValueError):
        # Hash-library validation messages may contain secret material. Do not
        # expose their text or chain them into the public/logged diagnostic.
        raise FilterException(f"Invalid {algo} salt value or encryption input.") from None
