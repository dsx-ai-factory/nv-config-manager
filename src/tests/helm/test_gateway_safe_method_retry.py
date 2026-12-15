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
"""Helm rendering tests for the gateway's safe-method retry.

GET and HEAD are retried on a connection reset as well as on the transport
failures every request is retried on. These tests protect the invariants that
keep that retry both effective and safe:

* every route that reaches a backend carries a ``safe-methods`` rule matching
  only GET and HEAD, including the svc-* and auth-bypass routes that reach the
  pods directly;
* on Envoy Gateway, which can attach a policy to one rule only by naming it,
  every such rule is targeted by exactly one policy and no policy targets a rule
  that was not rendered;
* ``reset`` is retried only by the policies attached to those rules, never by a
  policy that also covers writes.

The tests skip cleanly when ``helm`` is unavailable or chart dependencies have
not been vendored (``helm dependency build``).
"""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_RULE = "safe-methods"
_OIDC = (
    "oidc.enabled=true",
    "oidc.issuerUrl=https://idp.example.com",
    "oidc.clientId=client",
)
_KGATEWAY = ("ingress.type=kgateway", "gateway.createGatewayClass=false")
_ENVOY_TEMPLATES = ("templates/httproutes.yaml", "templates/backend-traffic-policy.yaml")
_KGATEWAY_TEMPLATES = ("templates/httproutes.yaml", "templates/kgateway-traffic-policy.yaml")

# Value sets that change which svc-* and auth-bypass routes are rendered, so the
# Envoy Gateway policy must change its targets with them.
_ROUTE_VARIANTS = {
    "defaults": (),
    "no-auth-bypass": ("gateway.authBypass.enabled=false",),
    "no-dhcp-svc-hostname": ("networkDhcp.gateway.svcHostname=",),
    "no-mcp-auth-bypass": ("mcp.gateway.authBypass.enabled=false",),
    "no-temporal-server": (
        "temporal.server.enabled=false",
        "temporal.client.address=temporal.example.com:7233",
    ),
}


def _render(*set_args: str, templates: tuple[str, ...]) -> list[dict[str, Any]]:
    """Render the given templates with values-ci.yaml and parse the objects."""
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    cmd = ["helm", "template", "test", str(_CHART_DIR)]
    cmd += ["--values", str(_CHART_DIR / "values-ci.yaml")]
    for template in templates:
        cmd += ["--show-only", template]
    for pair in set_args:
        cmd += ["--set", pair]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(result.stdout)) if isinstance(doc, dict)]


def _routes(docs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {doc["metadata"]["name"]: doc for doc in docs if doc.get("kind") == "HTTPRoute"}


def _rule(route: dict[str, Any], name: str | None) -> dict[str, Any]:
    rules: list[dict[str, Any]] = [
        rule for rule in route["spec"]["rules"] if rule.get("name") == name
    ]
    assert len(rules) == 1, f"{route['metadata']['name']} has {len(rules)} rules named {name}"
    return rules[0]


def _safe_rules(docs: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {
        (name, _RULE)
        for name, route in _routes(docs).items()
        if any(rule.get("name") == _RULE for rule in route["spec"]["rules"])
    }


def _policies(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in docs if doc.get("kind") == kind and "retry" in doc["spec"]]


def _envoy_triggers(policy: dict[str, Any]) -> list[str]:
    return list(policy["spec"]["retry"]["retryOn"]["triggers"])


def test_svc_route_retries_reads_on_a_rule_of_its_own() -> None:
    """The svc-* routes reach the pods directly, where idle connections are reset."""
    route = _routes(_render(*_OIDC, templates=_ENVOY_TEMPLATES))[
        "test-nv-config-manager-temporal-api-svc"
    ]

    safe = _rule(route, _RULE)
    catch_all = _rule(route, None)
    assert [(m["path"], m["method"]) for m in safe["matches"]] == [
        ({"type": "PathPrefix", "value": "/"}, "GET"),
        ({"type": "PathPrefix", "value": "/"}, "HEAD"),
    ]
    assert safe["backendRefs"] == catch_all["backendRefs"]
    assert safe["filters"] == catch_all["filters"]


def test_auth_bypass_safe_rule_keeps_each_paths_conditions() -> None:
    """The rule must claim nothing the per-path rules would not."""
    route = _routes(_render(*_OIDC, templates=_ENVOY_TEMPLATES))[
        "test-nv-config-manager-nautobot-auth-bypass"
    ]

    safe = _rule(route, _RULE)
    per_path = [rule for rule in route["spec"]["rules"] if rule.get("name") is None]
    expected = [
        {**match, "method": method}
        for rule in per_path
        for match in rule["matches"]
        for method in ("GET", "HEAD")
    ]
    assert safe["matches"] == expected
    assert all(match.get("headers") for match in safe["matches"])
    assert safe["backendRefs"] == per_path[0]["backendRefs"]


@pytest.mark.parametrize("variant", _ROUTE_VARIANTS.values(), ids=_ROUTE_VARIANTS.keys())
def test_envoy_gateway_targets_every_safe_rule_once(variant: tuple[str, ...]) -> None:
    """Envoy Gateway attaches a policy to a rule only through an explicit targetRef."""
    docs = _render(*_OIDC, *variant, templates=_ENVOY_TEMPLATES)

    targeted = [
        (ref["name"], ref["sectionName"])
        for policy in _policies(docs, "BackendTrafficPolicy")
        for ref in policy["spec"].get("targetRefs", [])
        if ref.get("sectionName")
    ]
    assert sorted(targeted) == sorted(_safe_rules(docs))


def test_envoy_gateway_retries_reset_only_for_safe_methods() -> None:
    """A reset can arrive after a write was delivered, so writes are not replayed."""
    docs = _render(*_OIDC, templates=_ENVOY_TEMPLATES)

    for policy in _policies(docs, "BackendTrafficPolicy"):
        refs = policy["spec"].get("targetRefs") or [policy["spec"]["targetRef"]]
        rule_only = all(ref.get("sectionName") == _RULE for ref in refs)
        assert ("reset" in _envoy_triggers(policy)) == rule_only, policy["metadata"]["name"]


def test_kgateway_retries_reset_only_for_safe_methods() -> None:
    """kgateway selects the safe-method rules by label and sectionName."""
    docs = _render(*_OIDC, *_KGATEWAY, templates=_KGATEWAY_TEMPLATES)

    routes = _routes(docs)
    policies = _policies(docs, "TrafficPolicy")
    for policy in policies:
        selectors = policy["spec"]["targetSelectors"]
        rule_only = all(selector.get("sectionName") == _RULE for selector in selectors)
        assert ("reset" in policy["spec"]["retry"]["retryOn"]) == rule_only
    for name, _ in _safe_rules(docs):
        labels = routes[name]["metadata"]["labels"]
        assert any(
            all(labels.get(k) == v for k, v in selector["matchLabels"].items())
            and selector.get("sectionName") == _RULE
            for policy in policies
            for selector in policy["spec"]["targetSelectors"]
        ), name


@pytest.mark.parametrize(
    "disabled", ["gateway.retry.enabled=false", "gateway.retry.safeMethods.enabled=false"]
)
def test_no_safe_rules_without_the_safe_method_retry(disabled: str) -> None:
    """The extra rule exists only to carry the retry."""
    docs = _render(*_OIDC, disabled, templates=_ENVOY_TEMPLATES)

    assert _safe_rules(docs) == set()
