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
def test_runtime_configuration_is_rendered_into_every_ini_provider(method, template):
    rendered = _render(f"secrets.method={method}", template=template)
    assert f"bootstrap_server = {_DHCP_NAME}-kea-bootstrap" in rendered
    assert "bootstrap_port = 8000" in rendered
    assert "refresh_interval = 300" in rendered
    assert "sync_interval = 10" in rendered
    assert "heartbeat_max_age = 90" in rendered
    assert "heartbeat_file_v4 = /tmp/config-sync-v4.heartbeat" in rendered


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
