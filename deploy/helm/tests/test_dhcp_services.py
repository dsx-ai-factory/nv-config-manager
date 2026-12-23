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
"""Helm rendering tests for the DHCP strict traffic-gating Services and probes.

These render ``deploy/helm/templates/dhcp.yaml`` with ``helm template`` and
assert on the resulting Kubernetes objects. They protect the invariants that
keep an unconfigured DHCP pod from becoming a Ready external DHCP target:

* the external DHCP LoadBalancer selects ONLY Ready pods and never exposes the
  Kea control port (8000);
* ONLY the internal Kea bootstrap/validation Service sets
  ``publishNotReadyAddresses`` and exposes ONLY port 8000;
* the config-refresh container is pointed at that bootstrap Service;
* container liveness uses ``/livez`` (Kea process) while readiness uses the
  strict ``/healthcheck`` (Kea online AND desired config applied);
* the config-sync sidecar's liveness is its own heartbeat exec probe, so it is
  never gated on an HTTP endpoint that reflects config state.

The tests skip cleanly when ``helm`` is unavailable or chart dependencies have
not been vendored (``helm dependency build``), so they never block a plain
``uv run pytest`` in a minimal environment.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

_CHART_DIR = Path(__file__).resolve().parents[3] / "deploy" / "helm"
_TEMPLATE = "templates/dhcp.yaml"
_INI_TEMPLATE = "templates/vault-secrets.yaml"
_RELEASE = "test"
_DHCP_NAME = "test-nv-config-manager-dhcp"


def _render_result(
    *set_args: str,
    set_string: tuple[str, ...] = (),
    template: str = _TEMPLATE,
    extra_values: tuple[Path, ...] = (),
) -> subprocess.CompletedProcess[str]:
    """Render one chart template, preserving a non-zero exit for negative tests."""
    if shutil.which("helm") is None:
        pytest.skip("helm binary not available")
    if not (_CHART_DIR / "charts").is_dir():
        pytest.skip("helm chart dependencies not vendored (run `helm dependency build`)")

    cmd = [
        "helm",
        "template",
        _RELEASE,
        str(_CHART_DIR),
        "--values",
        str(_CHART_DIR / "values-ci.yaml"),
        "--show-only",
        template,
    ]
    for pair in set_args:
        cmd += ["--set", pair]
    for pair in set_string:
        cmd += ["--set-string", pair]
    for path in extra_values:
        cmd += ["--values", str(path)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _render(
    *set_args: str,
    set_string: tuple[str, ...] = (),
    template: str = _TEMPLATE,
    extra_values: tuple[Path, ...] = (),
) -> str:
    """Render one chart template with values-ci.yaml, or skip if unrenderable."""
    result = _render_result(
        *set_args, set_string=set_string, template=template, extra_values=extra_values
    )
    if result.returncode != 0:
        # Both environment preconditions are checked above, so a non-zero exit
        # here is a template regression -- the thing this file exists to catch.
        # Skipping would let it through silently.
        pytest.fail(f"helm template failed:\n{result.stderr.strip()}")
    return result.stdout


def _kea_threading(
    *set_args: str,
    set_string: tuple[str, ...] = (),
    extra_values: tuple[Path, ...] = (),
) -> dict[str, str]:
    """Return thread_pool_size and packet_queue_size from the rendered [dhcp.kea] INI."""
    rendered = _render(
        *set_args, set_string=set_string, template=_INI_TEMPLATE, extra_values=extra_values
    )
    settings: dict[str, str] = {}
    for key in ("thread_pool_size", "packet_queue_size"):
        match = re.search(rf"^\s*{re.escape(key)} = (\S+)\s*$", rendered, re.MULTILINE)
        if match is None:
            pytest.fail(f"{key} missing from rendered [dhcp.kea] INI")
        settings[key] = match.group(1)
    return settings


def _refresh_env(*set_args: str, set_string: tuple[str, ...] = ()) -> dict[str, str]:
    """Return environment variables rendered for config-refresh-v4."""
    docs = _load_docs(_render(*set_args, set_string=set_string))
    containers = _containers(docs, f"{_DHCP_NAME}-refresh")
    return {
        item["name"]: item.get("value") for item in containers["config-refresh-v4"].get("env", [])
    }


def _load_docs(rendered: str) -> list[dict[str, Any]]:
    """Parse rendered multi-document YAML into a list of non-empty objects."""
    yaml = YAML(typ="safe", pure=True)
    return [doc for doc in yaml.load_all(io.StringIO(rendered)) if isinstance(doc, dict)]


def _services(docs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Index rendered Service objects by name."""
    return {doc["metadata"]["name"]: doc for doc in docs if doc.get("kind") == "Service"}


def _containers(docs: list[dict[str, Any]], deployment_name: str) -> dict[str, dict[str, Any]]:
    """Index the containers of a named Deployment by container name."""
    for doc in docs:
        if doc.get("kind") == "Deployment" and doc["metadata"]["name"] == deployment_name:
            containers = doc["spec"]["template"]["spec"]["containers"]
            return {c["name"]: c for c in containers}
    raise AssertionError(f"Deployment {deployment_name} not rendered")


# NLB overrides so the external LoadBalancer Service renders.
_NLB_SET = (
    "networkDhcp.ingress.nlb.name=test-dhcp-lb",
    "networkDhcp.ingress.nlb.sg=sg-test",
    "networkDhcp.ingress.nlb.subnets=subnet-test",
)


def test_external_dhcp_service_selects_only_ready_pods() -> None:
    """External DHCP LB must not publish not-ready addresses or expose Kea 8000."""
    docs = _load_docs(_render(*_NLB_SET))
    services = _services(docs)

    external = services[f"{_DHCP_NAME}-service"]
    assert external["spec"]["type"] == "LoadBalancer"
    # Ready-only: the field must be absent or explicitly false.
    assert external["spec"].get("publishNotReadyAddresses", False) is False

    exposed_ports = {port.get("port") for port in external["spec"]["ports"]}
    # DHCP (67) + healthcheck (80 -> 9090); the Kea control port is never exposed.
    assert 67 in exposed_ports
    assert 8000 not in exposed_ports


def test_only_bootstrap_service_publishes_not_ready_and_exposes_only_kea() -> None:
    """Exactly one Service enables publishNotReadyAddresses; it exposes ONLY 8000."""
    docs = _load_docs(_render(*_NLB_SET))
    services = _services(docs)

    not_ready = {
        name
        for name, svc in services.items()
        if svc["spec"].get("publishNotReadyAddresses") is True
    }
    assert not_ready == {f"{_DHCP_NAME}-kea-bootstrap"}

    bootstrap = services[f"{_DHCP_NAME}-kea-bootstrap"]
    assert bootstrap["spec"]["type"] == "ClusterIP"
    ports = bootstrap["spec"]["ports"]
    assert [p["port"] for p in ports] == [8000]
    assert ports[0]["targetPort"] == 8000
    assert bootstrap["spec"]["selector"] == {"app": _DHCP_NAME}


def test_internal_service_is_ready_only() -> None:
    """The internal ClusterIP Service must remain Ready-only (no bootstrap leakage)."""
    docs = _load_docs(_render())
    services = _services(docs)

    internal = services[f"{_DHCP_NAME}-internal"]
    assert internal["spec"].get("publishNotReadyAddresses", False) is False


def test_config_refresh_targets_bootstrap_service() -> None:
    """config-refresh-v4 must reach Kea via the internal bootstrap Service."""
    docs = _load_docs(_render())
    containers = _containers(docs, f"{_DHCP_NAME}-refresh")
    env = {e["name"]: e.get("value") for e in containers["config-refresh-v4"].get("env", [])}

    assert "NV_CONFIG_MANAGER_KEA_SERVER" not in env
    assert "NV_CONFIG_MANAGER_KEA_PORT" not in env
    ini = _render(template=_INI_TEMPLATE)
    assert f"bootstrap_server = {_DHCP_NAME}-kea-bootstrap" in ini
    assert "bootstrap_port = 8000" in ini
    assert "NV_CONFIG_MANAGER_KEA_THREAD_POOL_SIZE" not in env
    assert "NV_CONFIG_MANAGER_KEA_PACKET_QUEUE_SIZE" not in env


@pytest.mark.parametrize(
    "method,template",
    [
        ("eso", "templates/vault-secrets.yaml"),
        ("kubernetes", "templates/kubernetes-secrets.yaml"),
        ("vault-agent", "templates/vault-agent-configmap.yaml"),
    ],
)
@pytest.mark.parametrize("custom", [False, True])
def test_sync_settings_survive_chart_rendering_in_every_ini_provider(method, template, custom):
    settings = (
        ("redisTimeout", "redis_timeout", 10, 60),
        ("keaTimeout", "kea_timeout", 15, 45),
        ("startupApplyAttempts", "startup_apply_attempts", 30, 120),
        ("heartbeatMaxAge", "heartbeat_max_age", 90, 180),
    )
    overrides = (
        [f"networkDhcp.sync.{key}={value}" for key, _, _, value in settings] if custom else []
    )
    rendered = _render(f"secrets.method={method}", *overrides, template=template)
    for _, ini_key, default, value in settings:
        assert re.search(
            rf"^\s*{ini_key} = {value if custom else default}\s*$", rendered, re.MULTILINE
        )


@pytest.mark.parametrize(
    "method,template",
    [
        ("eso", "templates/vault-secrets.yaml"),
        ("kubernetes", "templates/kubernetes-secrets.yaml"),
        ("vault-agent", "templates/vault-agent-configmap.yaml"),
    ],
)
@pytest.mark.parametrize("sync_values", ["absent", "empty", "null", "partial"])
def test_reused_chart_values_without_new_sync_defaults(
    method, template, sync_values, tmp_path, monkeypatch
):
    """--reuse-values can retain old defaults without the new sync map/keys."""
    chart = tmp_path / "chart"
    shutil.copytree(_CHART_DIR, chart, ignore=shutil.ignore_patterns("charts"))
    (chart / "charts").symlink_to(_CHART_DIR / "charts", target_is_directory=True)
    yaml = YAML()
    values_path = chart / "values.yaml"
    values = yaml.load(values_path.read_text())
    dhcp = values["networkDhcp"]
    dhcp.pop("sync")
    expected = {
        "redis_timeout": 10,
        "kea_timeout": 15,
        "startup_apply_attempts": 30,
        "heartbeat_max_age": 90,
    }
    if sync_values == "empty":
        dhcp["sync"] = {}
    elif sync_values == "null":
        dhcp["sync"] = None
    elif sync_values == "partial":
        dhcp["sync"] = {"redisTimeout": 60, "startupApplyAttempts": 0}
        expected.update(redis_timeout=60, startup_apply_attempts=0)
    with values_path.open("w") as stream:
        yaml.dump(values, stream)
    monkeypatch.setattr(f"{__name__}._CHART_DIR", chart)
    rendered = _render(f"secrets.method={method}", template=template)
    for key, value in expected.items():
        assert re.search(rf"^\s*{key} = {value}\s*$", rendered, re.MULTILINE)


def test_kea_threading_defaults_match_historical_kea_config() -> None:
    """Default values keep Kea's auto-detected pool and 64-packet queue."""
    settings = _kea_threading()

    assert settings["thread_pool_size"] == "0"
    assert settings["packet_queue_size"] == "64"


def test_quoted_false_size_from_cpu_request_keeps_historical_defaults() -> None:
    """A quoted "false" is off, so the pool and queue stay at 0 and 64."""
    settings = _kea_threading(
        "networkDhcp.resources.dhcp.requests.cpu=1500m",
        set_string=("networkDhcp.kea.multiThreading.sizeFromCpuRequest=false",),
    )

    assert settings["thread_pool_size"] == "0"
    assert settings["packet_queue_size"] == "64"


def test_quoted_true_size_from_cpu_request_uses_the_cpu_request() -> None:
    """A quoted "true" enables CPU sizing."""
    settings = _kea_threading(
        "networkDhcp.resources.dhcp.requests.cpu=1500m",
        set_string=("networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",),
    )

    assert settings["thread_pool_size"] == "2"
    assert settings["packet_queue_size"] == "16"


def test_fractional_dhcp_cpu_request_rounds_the_thread_pool_up() -> None:
    """With CPU sizing enabled, 1500 millicores is two threads and queue 16."""
    settings = _kea_threading(
        "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
        "networkDhcp.resources.dhcp.requests.cpu=1500m",
    )

    assert settings["thread_pool_size"] == "2"
    assert settings["packet_queue_size"] == "16"


def test_subcore_dhcp_cpu_request_uses_one_thread() -> None:
    """With CPU sizing enabled, a request below one CPU still gets one thread."""
    settings = _kea_threading(
        "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
        "networkDhcp.resources.dhcp.requests.cpu=500m",
    )

    assert settings["thread_pool_size"] == "1"
    assert settings["packet_queue_size"] == "8"


def test_exponent_dhcp_cpu_request_is_normalized() -> None:
    """With CPU sizing enabled, exponent form 1.5e0 is two threads and queue 16."""
    settings = _kea_threading(
        "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
        "networkDhcp.resources.dhcp.requests.cpu=1.5e0",
    )

    assert settings["thread_pool_size"] == "2"
    assert settings["packet_queue_size"] == "16"


def test_empty_threading_overrides_keep_historical_kea_config() -> None:
    """Blank overrides stay unset even when the DHCP CPU request changes."""
    settings = _kea_threading(
        "networkDhcp.resources.dhcp.requests.cpu=1500m",
        "networkDhcp.kea.multiThreading.threadPoolSize=",
        "networkDhcp.kea.multiThreading.packetQueueSize=",
    )

    assert settings["thread_pool_size"] == "0"
    assert settings["packet_queue_size"] == "64"


def test_empty_threading_overrides_keep_cpu_derived_sizing() -> None:
    """Blank overrides fall through to CPU sizing when it is enabled."""
    settings = _kea_threading(
        "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
        "networkDhcp.resources.dhcp.requests.cpu=1500m",
        "networkDhcp.kea.multiThreading.threadPoolSize=",
        "networkDhcp.kea.multiThreading.packetQueueSize=",
    )

    assert settings["thread_pool_size"] == "2"
    assert settings["packet_queue_size"] == "16"


def test_signed_dhcp_cpu_request_is_accepted() -> None:
    """A leading plus sign is a valid Kubernetes quantity."""
    settings = _kea_threading(
        "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
        set_string=("networkDhcp.resources.dhcp.requests.cpu=+1",),
    )

    assert settings["thread_pool_size"] == "1"
    assert settings["packet_queue_size"] == "8"


def test_empty_thread_pool_keeps_an_explicit_packet_queue() -> None:
    """A blank thread pool stays at auto-detect while an explicit queue is kept."""
    settings = _kea_threading(
        "networkDhcp.resources.dhcp.requests.cpu=1500m",
        "networkDhcp.kea.multiThreading.threadPoolSize=",
        "networkDhcp.kea.multiThreading.packetQueueSize=10",
    )

    assert settings["thread_pool_size"] == "0"
    assert settings["packet_queue_size"] == "10"


def test_explicit_thread_pool_derives_packet_queue() -> None:
    """An explicit thread override replaces CPU sizing and scales the queue."""
    settings = _kea_threading("networkDhcp.kea.multiThreading.threadPoolSize=3")

    assert settings["thread_pool_size"] == "3"
    assert settings["packet_queue_size"] == "24"


def test_explicit_packet_queue_overrides_derived_queue() -> None:
    """An explicit queue override is independent of the eight-times default."""
    settings = _kea_threading(
        "networkDhcp.kea.multiThreading.threadPoolSize=3",
        "networkDhcp.kea.multiThreading.packetQueueSize=10",
    )

    assert settings["thread_pool_size"] == "3"
    assert settings["packet_queue_size"] == "10"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            (
                "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
                "networkDhcp.resources.dhcp.requests.cpu=lots",
            ),
            "requests.cpu",
        ),
        (
            (
                "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
                "networkDhcp.resources.dhcp.requests.cpu=1e3m",
            ),
            "requests.cpu",
        ),
        (("networkDhcp.kea.multiThreading.threadPoolSize=-1",), "threadPoolSize"),
        (("networkDhcp.kea.multiThreading.packetQueueSize=0",), "packetQueueSize"),
        (("networkDhcp.kea.multiThreading.sizeFromCpuRequest=yes",), "sizeFromCpuRequest"),
        (
            (
                "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
                "networkDhcp.kea.multiThreading.threadPoolSize=3",
            ),
            "mutually exclusive",
        ),
        (
            (
                "networkDhcp.kea.multiThreading.sizeFromCpuRequest=true",
                "networkDhcp.kea.multiThreading.threadPoolSize=0",
            ),
            "mutually exclusive",
        ),
    ],
)
def test_invalid_kea_threading_input_fails_rendering(
    overrides: tuple[str, ...], message: str
) -> None:
    """Malformed CPU quantities and non-positive overrides fail chart rendering."""
    result = _render_result(*overrides, template=_INI_TEMPLATE)

    assert result.returncode != 0
    assert message in result.stderr


def _probe_path(container: dict[str, Any], probe: str) -> str:
    return container[probe]["httpGet"]["path"]


def test_large_whole_number_overrides_from_a_values_file(tmp_path: Path) -> None:
    """A values-file integer of 1000000 or more must render the same as --set.

    Helm decodes values-file numbers as float64, and toString prints 1000000
    as 1e+06. --set keeps the same number as an integer.
    """
    values = tmp_path / "queue.yaml"
    values.write_text(
        "networkDhcp:\n"
        "  kea:\n"
        "    multiThreading:\n"
        "      threadPoolSize: 1000000\n"
        "      packetQueueSize: 1000000\n"
    )

    assert _kea_threading(extra_values=(values,)) == {
        "thread_pool_size": "1000000",
        "packet_queue_size": "1000000",
    }


def test_null_cpu_requests_name_the_missing_quantity(tmp_path: Path) -> None:
    """A null requests map must fail with the CPU request in the message."""
    values = tmp_path / "requests.yaml"
    values.write_text(
        "networkDhcp:\n"
        "  kea:\n"
        "    multiThreading:\n"
        "      sizeFromCpuRequest: true\n"
        "  resources:\n"
        "    dhcp:\n"
        "      requests: null\n"
    )

    result = _render_result(template=_INI_TEMPLATE, extra_values=(values,))

    assert result.returncode != 0
    assert "networkDhcp.resources.dhcp.requests.cpu" in result.stderr


def test_null_cpu_requests_are_ignored_when_cpu_sizing_is_off(tmp_path: Path) -> None:
    values = tmp_path / "requests.yaml"
    values.write_text("networkDhcp:\n  resources:\n    dhcp:\n      requests: null\n")

    assert _kea_threading(extra_values=(values,)) == {
        "thread_pool_size": "0",
        "packet_queue_size": "64",
    }


def _kea_client_timeout(
    *set_args: str, template: str = _INI_TEMPLATE, extra_values: tuple[Path, ...] = ()
) -> str:
    """Return client_timeout_seconds from the rendered [dhcp.kea] INI."""
    rendered = _render(*set_args, template=template, extra_values=extra_values)
    match = re.search(r"^\s*client_timeout_seconds = (\S+)\s*$", rendered, re.MULTILINE)
    if match is None:
        pytest.fail("client_timeout_seconds missing from rendered [dhcp.kea] INI")
    return match.group(1)


@pytest.mark.parametrize(
    ("secret_method", "template"),
    [
        ("eso", "templates/vault-secrets.yaml"),
        ("kubernetes", "templates/kubernetes-secrets.yaml"),
        ("vault-agent", "templates/vault-agent-configmap.yaml"),
    ],
)
def test_kea_client_timeout_is_written_to_the_shared_ini(secret_method: str, template: str) -> None:
    """Every secrets method renders the client timeout, with its default and an override."""
    method = f"secrets.method={secret_method}"

    assert _kea_client_timeout(method, template=template) == "10"
    assert (
        _kea_client_timeout(method, "networkDhcp.kea.clientTimeoutSeconds=25", template=template)
        == "25"
    )


@pytest.mark.parametrize(("value", "rendered"), [("2.5", "2.5"), ("1000000", "1000000")])
def test_kea_client_timeout_from_a_values_file_keeps_its_value(
    tmp_path: Path, value: str, rendered: str
) -> None:
    """Decimal and large whole-number values render as written, not in exponent form."""
    values = tmp_path / "timeouts.yaml"
    values.write_text(f"networkDhcp:\n  kea:\n    clientTimeoutSeconds: {value}\n")

    assert _kea_client_timeout(extra_values=(values,)) == rendered


def test_unset_kea_client_timeout_renders_the_default() -> None:
    """A null value, as after --reuse-values from an older release, keeps the default."""
    assert _kea_client_timeout("networkDhcp.kea.clientTimeoutSeconds=null") == "10"


@pytest.mark.parametrize("value", ["0", "-1", "soon"])
def test_invalid_kea_client_timeout_fails_rendering(value: str) -> None:
    """A zero, negative, or non-numeric client timeout fails the Helm render."""
    result = _render_result(f"networkDhcp.kea.clientTimeoutSeconds={value}", template=_INI_TEMPLATE)

    assert result.returncode != 0
    assert "must be a positive number of seconds" in result.stderr


def test_kea_timeouts_are_not_rendered_as_container_env() -> None:
    """The timeouts live in the shared INI, not in per-container env vars."""
    docs = _load_docs(_render())
    containers = {
        **_containers(docs, _DHCP_NAME),
        **_containers(docs, f"{_DHCP_NAME}-refresh"),
    }
    for name, container in containers.items():
        env = {item["name"] for item in container.get("env", [])}
        assert not env & {"NV_CONFIG_MANAGER_KEA_TIMEOUT", "CONFIG_SYNC_KEA_TIMEOUT"}, name


def test_liveness_uses_livez_and_readiness_uses_healthcheck() -> None:
    """Liveness probes gate on Kea process (/livez); readiness stays strict."""
    docs = _load_docs(_render())
    containers = _containers(docs, _DHCP_NAME)

    # Kea container liveness only checks the process, never config.
    assert _probe_path(containers["kea"], "livenessProbe") == "/livez"

    # Healthcheck sidecar + api: liveness -> /livez, readiness -> strict /healthcheck.
    for name in ("healthcheck", "api"):
        assert _probe_path(containers[name], "livenessProbe") == "/livez"
        assert _probe_path(containers[name], "readinessProbe") == "/healthcheck"


def test_verified_config_hash_is_shared_with_readiness_containers() -> None:
    """Sync publishes its verified hash through a pod-local volume mounted by probes."""
    docs = _load_docs(_render())
    deployment = next(
        doc
        for doc in docs
        if doc.get("kind") == "Deployment" and doc["metadata"]["name"] == _DHCP_NAME
    )
    pod_spec = deployment["spec"]["template"]["spec"]
    volumes = {volume["name"]: volume for volume in pod_spec["volumes"]}
    containers = {container["name"]: container for container in pod_spec["containers"]}

    assert volumes["dhcp-sync-state"]["emptyDir"] == {"sizeLimit": "1Mi"}
    for name in ("healthcheck", "api", "config-sync-v4"):
        mounts = {mount["name"]: mount for mount in containers[name]["volumeMounts"]}
        assert mounts["dhcp-sync-state"]["mountPath"] == "/tmp/nv-config-manager-dhcp-state"
    for name in ("healthcheck", "api"):
        mounts = {mount["name"]: mount for mount in containers[name]["volumeMounts"]}
        assert mounts["dhcp-sync-state"]["readOnly"] is True


def test_config_sync_liveness_is_the_heartbeat_probe() -> None:
    """config-sync liveness tracks its own loop, not an endpoint reflecting config state.

    #170 pointed this probe at ``/livez`` so a config mismatch could not restart
    the sidecar. The heartbeat exec probe keeps that invariant and narrows it
    further: liveness now depends only on this container's own loop progress, so
    neither a config mismatch nor a dead Kea recycles it. Kea process health is
    covered by the kea container's own ``/livez`` probe.
    """
    docs = _load_docs(_render())
    containers = _containers(docs, _DHCP_NAME)

    probe = containers["config-sync-v4"]["livenessProbe"]
    assert probe["exec"]["command"] == [
        "nv-config-manager-dhcp-confgen",
        "check-sync-heartbeat",
    ]
    assert "httpGet" not in probe


@pytest.mark.parametrize(
    "provider,annotation",
    [
        ("cilium", "lbipam.cilium.io/ips"),
        ("metallb", "metallb.io/loadBalancerIPs"),
    ],
)
def test_opt_in_dhcp6_has_independent_sync_and_services(provider, annotation):
    docs = _load_docs(
        _render(
            "networkDhcp.dhcp6.enabled=true",
            f"networkDhcp.ingress.{provider}.staticIP=192.0.2.10",
            f"networkDhcp.dhcp6.ingress.{provider}.staticIP=2001:db8::10",
        )
    )
    service = _services(docs)[f"{_DHCP_NAME}-service"]
    assert service["spec"]["ipFamilies"] == ["IPv4"]
    assert service["spec"]["ipFamilyPolicy"] == "SingleStack"
    assert service["metadata"]["annotations"][annotation] == "192.0.2.10"
    assert 547 not in {p["port"] for p in service["spec"]["ports"]}
    service6 = _services(docs)[f"{_DHCP_NAME}-service-v6"]
    assert service6["spec"]["ipFamilies"] == ["IPv6"]
    assert service6["metadata"]["annotations"][annotation] == "2001:db8::10"
    assert {p["port"] for p in service6["spec"]["ports"]} == {547, 80}
    containers = _containers(docs, f"{_DHCP_NAME}-v6")
    sync = containers["config-sync-v6"]
    assert "6" in sync["command"]
    assert sync["ports"][0]["containerPort"] == 9092
    env = {e["name"]: e.get("value") for e in sync["env"]}
    assert "CONFIG_SYNC_HEARTBEAT_FILE" not in env
    assert sync["livenessProbe"]["exec"]["command"][-3:] == [
        "check-sync-heartbeat",
        "--ip-version",
        "6",
    ]
    refresh = _containers(docs, f"{_DHCP_NAME}-v6-refresh")["config-refresh-v6"]
    assert "6" in refresh["command"]
    assert all(
        len(port["name"]) <= 15
        for container in containers.values()
        for port in container.get("ports", [])
    )
    assert all(len(port["name"]) <= 15 for port in refresh.get("ports", []))
    assert "NV_CONFIG_MANAGER_KEA_SERVER" not in {e["name"] for e in refresh["env"]}
    for family, deployment in ((4, _DHCP_NAME), (6, f"{_DHCP_NAME}-v6")):
        serving = _containers(docs, deployment)
        other = 6 if family == 4 else 4
        assert f"config-sync-v{family}" in serving
        assert f"config-sync-v{other}" not in serving
        assert serving["kea"]["args"] == ["--ip-version", str(family)]
        dockerfile = (_CHART_DIR.parents[1] / "build/kea.Dockerfile").read_text()
        image_command = json.loads(
            next(line[4:] for line in dockerfile.splitlines() if line.startswith("CMD "))
        )
        assert serving["kea"]["command"] == image_command
        assert serving["api"]["args"] == ["--ip-version", str(family)]
        assert serving["healthcheck"]["args"] == ["--healthcheck", "--ip-version", str(family)]
        udp_ports = {
            p["containerPort"] for p in serving["kea"]["ports"] if p.get("protocol") == "UDP"
        }
        assert udp_ports == {67 if family == 4 else 547}
        bootstrap = _services(docs)[f"{deployment}-kea-bootstrap"]
        assert bootstrap["spec"]["publishNotReadyAddresses"] is True
        assert bootstrap["spec"]["selector"] == {"app": deployment}
        assert [port["port"] for port in bootstrap["spec"]["ports"]] == [8000]
        refresh_containers = _containers(docs, f"{deployment}-refresh")
        assert f"config-refresh-v{family}" in refresh_containers
        assert f"config-refresh-v{other}" not in refresh_containers


def test_ipv4_default_does_not_enable_dhcp6():
    docs = _load_docs(_render(*_NLB_SET))
    assert "config-sync-v6" not in _containers(docs, _DHCP_NAME)
    assert 547 not in {p["port"] for p in _services(docs)[f"{_DHCP_NAME}-service"]["spec"]["ports"]}


@pytest.mark.parametrize(
    "method,template",
    [
        ("eso", "templates/vault-secrets.yaml"),
        ("kubernetes", "templates/kubernetes-secrets.yaml"),
        ("vault-agent", "templates/vault-agent-configmap.yaml"),
    ],
)
@pytest.mark.parametrize("enabled", [False, True])
def test_runtime_configuration_is_rendered_into_every_ini_provider(method, template, enabled):
    rendered = _render(
        f"secrets.method={method}",
        f"networkDhcp.dhcp6.enabled={str(enabled).lower()}",
        "networkZtp.listenHost=::",
        "networkDhcp.kea.interface=net1",
        template=template,
    )
    assert f"dhcp6_enabled = {str(enabled).lower()}" in rendered
    assert f"bootstrap_server = {_DHCP_NAME}-kea-bootstrap" in rendered
    assert f"bootstrap_server_v6 = {_DHCP_NAME}-v6-kea-bootstrap" in rendered
    assert f"server_v6 = {_DHCP_NAME}-v6-internal" in rendered
    assert "interface = net1" in rendered
    assert "bootstrap_port = 8000" in rendered
    assert "listen_host = ::" in rendered
    assert "sftp_port = 2222" in rendered
    assert "heartbeat_max_age = 90" in rendered
    for version in (4, 6):
        assert f"heartbeat_file_v{version} = /tmp/config-sync-v{version}.heartbeat" in rendered
        assert (
            f"expected_hash_file_v{version} = /tmp/nv-config-manager-dhcp-state/expected-config-hash-v{version}"
            in rendered
        )
    docs = _load_docs(_render(f"networkDhcp.dhcp6.enabled={str(enabled).lower()}"))
    for deployment in (_DHCP_NAME, f"{_DHCP_NAME}-refresh"):
        for container in _containers(docs, deployment).values():
            env = {e["name"] for e in container.get("env", [])}
            assert not env.intersection(
                {
                    "KEA_DHCP6_ENABLED",
                    "CONFIG_SYNC_HEARTBEAT_FILE",
                    "NV_CONFIG_MANAGER_KEA_SERVER",
                    "NV_CONFIG_MANAGER_KEA_PORT",
                }
            )


@pytest.mark.parametrize("provider", ["nlb", "cilium", "metallb"])
@pytest.mark.parametrize("component,v6key", [("Dhcp", "dhcp6"), ("Ztp", "ipv6")])
def test_device_services_preserve_family_ports_and_client_ip(provider, component, v6key):
    key = f"network{component}"
    settings = [f"{key}.{v6key}.enabled=true", "externalDns.aliasRecordTypesSupported=true"]
    for path, address, suffix in [
        ("ingress", "192.0.2.10", "v4"),
        (f"{v6key}.ingress", "2001:db8::10", "v6"),
    ]:
        settings += [f"{key}.{path}.{provider}.hostname=devices.example.com"]
        if provider == "nlb":
            settings += [f"{key}.{path}.nlb.name=devices-{suffix}", f"{key}.{path}.nlb.sg=sg-test"]
        else:
            settings += [f"{key}.{path}.{provider}.staticIP={address}"]
    services = _services(
        _load_docs(_render(*settings, template=f"templates/{component.lower()}.yaml"))
    )
    name = f"test-nv-config-manager-{component.lower()}-service"
    external = {n: s for n, s in services.items() if s["spec"]["type"] == "LoadBalancer"}
    assert set(external) == {name, f"{name}-v6"}
    for six, family in [(False, "IPv4"), (True, "IPv6")]:
        service = external[name + ("-v6" if six else "")]
        spec = service["spec"]
        assert spec["ipFamilyPolicy"] == "SingleStack"
        assert spec["ipFamilies"] == [family]
        assert spec["externalTrafficPolicy"] == "Local"
        assert not spec.get("publishNotReadyAddresses", False)
        ports = {(p["port"], p["protocol"]) for p in spec["ports"]}
        expected = (
            {(547 if six else 67, "UDP"), (80, "TCP")}
            if component == "Dhcp"
            else {(80, "TCP"), (443, "TCP"), (2222, "TCP")}
        )
        assert ports == expected
        annotations = service["metadata"]["annotations"]
        assert annotations["external-dns.alpha.kubernetes.io/hostname"] == "devices.example.com"
        if provider == "nlb":
            prefix = "service.beta.kubernetes.io/aws-load-balancer-"
            assert annotations[prefix + "ip-address-type"] == ("dualstack" if six else "ipv4")
            assert annotations[prefix + "nlb-target-type"] == "ip"
            assert (
                annotations[prefix + "target-group-attributes"] == "preserve_client_ip.enabled=true"
            )
            assert prefix + "manage-backend-security-group-rules" not in annotations
            assert annotations["external-dns.alpha.kubernetes.io/alias"] == ("AAAA" if six else "A")
            assert (prefix + "enable-prefix-for-ipv6-source-nat" in annotations) == (
                six and component == "Dhcp"
            )
    if component == "Dhcp":
        assert external[name]["spec"]["selector"] == {"app": _DHCP_NAME}
        assert external[name + "-v6"]["spec"]["selector"] == {"app": f"{_DHCP_NAME}-v6"}
    else:
        assert external[name]["spec"]["selector"] == external[name + "-v6"]["spec"]["selector"]


@pytest.mark.parametrize("component,v6key", [("Dhcp", "dhcp6"), ("Ztp", "ipv6")])
@pytest.mark.parametrize(
    "invalid,message",
    [
        ("missing", "configure its own ingress"),
        ("address", "one IPv6 address"),
        ("prefix", "allowedPrefixes must match IPv6"),
        ("instance", "require IP targets"),
        ("name", "NLB names must be different"),
        ("providers", "exactly one load-balancer provider"),
    ],
)
def test_invalid_family_service_configuration_fails(component, v6key, invalid, message):
    key = f"network{component}"
    settings = [f"{key}.{v6key}.enabled=true", f"{key}.ingress.nlb.name=v4"]
    if invalid != "missing":
        settings += [f"{key}.{v6key}.ingress.nlb.name=v6"]
    extras = {
        "missing": [],
        "address": [f"{key}.{v6key}.ingress.nlb.staticIP=192.0.2.1"],
        "prefix": [f"{key}.{v6key}.ingress.nlb.allowedPrefixes={{192.0.2.0/24}}"],
        "instance": [f"{key}.{v6key}.ingress.nlb.target_type=instance"],
        "name": [f"{key}.{v6key}.ingress.nlb.name=v4"],
        "providers": [f"{key}.{v6key}.ingress.metallb.staticIP=2001:db8::10"],
    }
    result = _render_result(*settings, *extras[invalid])
    assert result.returncode != 0
    assert message in result.stderr


@pytest.mark.parametrize(
    "method,template",
    [
        ("eso", "templates/vault-secrets.yaml"),
        ("kubernetes", "templates/kubernetes-secrets.yaml"),
        ("vault-agent", "templates/vault-agent-configmap.yaml"),
    ],
)
@pytest.mark.parametrize("enabled,host", [(False, "0.0.0.0"), (True, "::")])
def test_ztp_listener_automatically_accepts_enabled_families(method, template, enabled, host):
    rendered = _render(
        f"secrets.method={method}",
        f"networkZtp.ipv6.enabled={str(enabled).lower()}",
        template=template,
    )
    assert re.search(rf"\[ztp\]\s+listen_host = {re.escape(host)}\s", rendered)


def test_ztp_ipv6_rejects_ipv4_only_listener():
    result = _render_result("networkZtp.ipv6.enabled=true", "networkZtp.listenHost=0.0.0.0")
    assert result.returncode != 0
    assert "requires listenHost" in result.stderr


@pytest.mark.parametrize("host", ["192.0.2.1", "2001:db8::1", "pod.example.com"])
def test_ztp_chart_rejects_listeners_unreachable_by_local_probes(host):
    result = _render_result(f"networkZtp.listenHost={host}")
    assert result.returncode != 0
    assert "localhost health probes" in result.stderr


@pytest.mark.parametrize("provider", ["nlb", "cilium", "metallb"])
@pytest.mark.parametrize("component,v6key", [("Dhcp", "dhcp6"), ("Ztp", "ipv6")])
@pytest.mark.parametrize("enabled", [False, True])
def test_network_policies_follow_each_family_ingress(provider, component, v6key, enabled):
    key = f"network{component}"
    rendered = _render(
        "networkPolicy.enabled=true",
        f"{key}.ingress.{provider}.allowedPrefixes={{192.0.2.0/24}}",
        f"{key}.{v6key}.enabled={str(enabled).lower()}",
        f"{key}.{v6key}.ingress.{provider}.allowedPrefixes={{2001:db8::/64}}",
        template="templates/network-policy.yaml",
    )
    policy = next(
        d
        for d in _load_docs(rendered)
        if d.get("metadata", {}).get("name") == f"{component.lower()}-loadbalancer-access"
    )
    rules = policy["spec"]["ingress"]
    prefixes = {peer["ipBlock"]["cidr"] for rule in rules for peer in rule["from"]}
    assert prefixes == ({"192.0.2.0/24", "2001:db8::/64"} if enabled else {"192.0.2.0/24"})
    if component == "Dhcp":
        for rule in rules:
            families = {":" in peer["ipBlock"]["cidr"] for peer in rule["from"]}
            assert len(families) == 1
            assert {(p["protocol"], p["port"]) for p in rule["ports"]} == {
                ("TCP", 9090),
                ("UDP", 547 if True in families else 67),
            }


@pytest.mark.parametrize("component,v6key", [("Dhcp", "dhcp6"), ("Ztp", "ipv6")])
def test_ipv6_nlb_dns_requires_verified_alias_support(component, v6key):
    key = f"network{component}"
    result = _render_result(
        f"{key}.{v6key}.enabled=true", f"{key}.{v6key}.ingress.nlb.dns_name=devices.example.com"
    )
    assert result.returncode != 0
    assert "ExternalDNS >=0.22.0" in result.stderr


@pytest.mark.parametrize("component,port", [("dhcp", 9090), ("ztp", 8000)])
@pytest.mark.parametrize("device_rules", [False, True])
def test_external_health_checks_only_admit_health_port(component, port, device_rules):
    settings = [
        "networkPolicy.enabled=true",
        f"networkPolicy.loadBalancerHealthCheckPrefixes.{component}={{10.0.10.0/24,2001:db8:10::/64}}",
    ]
    if device_rules:
        key = "networkDhcp" if component == "dhcp" else "networkZtp"
        settings.append(f"{key}.ingress.nlb.allowedPrefixes={{192.0.2.0/24}}")
    docs = _load_docs(_render(*settings, template="templates/network-policy.yaml"))
    policy = next(
        d for d in docs if d.get("metadata", {}).get("name") == f"{component}-loadbalancer-access"
    )
    rules = policy["spec"]["ingress"]
    health = next(r for r in rules if r["from"][0]["ipBlock"]["cidr"] == "10.0.10.0/24")
    assert {p["ipBlock"]["cidr"] for p in health["from"]} == {"10.0.10.0/24", "2001:db8:10::/64"}
    assert health["ports"] == [{"protocol": "TCP", "port": port}]
    assert len(rules) == (2 if device_rules else 1)
    if device_rules:
        assert rules[0]["from"] == [{"ipBlock": {"cidr": "192.0.2.0/24"}}]


@pytest.mark.parametrize("value", ["true", "false"])
def test_nlb_backend_security_rule_management_is_explicit(value):
    service = _services(
        _load_docs(
            _render(
                *_NLB_SET, f"networkDhcp.ingress.nlb.manage_backend_security_group_rules={value}"
            )
        )
    )[f"{_DHCP_NAME}-service"]
    assert (
        service["metadata"]["annotations"][
            "service.beta.kubernetes.io/aws-load-balancer-manage-backend-security-group-rules"
        ]
        == value
    )


def test_existing_ipv4_nlb_retains_dns_and_security_management_defaults():
    service = _services(
        _load_docs(_render(*_NLB_SET, "networkDhcp.ingress.nlb.dns_name=dhcp.example.com"))
    )[f"{_DHCP_NAME}-service"]
    annotations = service["metadata"]["annotations"]
    assert annotations["external-dns.alpha.kubernetes.io/hostname"] == "dhcp.example.com"
    assert "external-dns.alpha.kubernetes.io/alias" not in annotations
    assert (
        "service.beta.kubernetes.io/aws-load-balancer-manage-backend-security-group-rules"
        not in annotations
    )


@pytest.mark.parametrize("provider", ["nlb", "cilium", "metallb"])
def test_ipv6_only_ztp_ingress_includes_device_http_listener(provider):
    docs = _load_docs(
        _render(
            "networkZtp.ipv6.enabled=true",
            f"networkZtp.ipv6.ingress.{provider}.name=test",
            template="templates/ztp.yaml",
        )
    )
    containers = _containers(docs, "test-nv-config-manager-ztp")
    assert "--device" in containers["http-lb"]["args"]
    services = _services(docs)
    assert "test-nv-config-manager-ztp-service-v6" in services
    assert "test-nv-config-manager-ztp-service" not in services
    monitoring = _load_docs(
        _render(
            "networkZtp.ipv6.enabled=true",
            f"networkZtp.ipv6.ingress.{provider}.name=test",
            "monitoring.enabled=true",
            "monitoring.podMonitors.enabled=true",
            template="templates/monitoring.yaml",
        )
    )
    monitor = next(
        d
        for d in monitoring
        if d.get("kind") == "PodMonitor"
        and d["spec"].get("selector", {}).get("matchLabels", {}).get("app")
        == "test-nv-config-manager-ztp"
    )
    assert "http-lb" in {e["port"] for e in monitor["spec"]["podMetricsEndpoints"]}
