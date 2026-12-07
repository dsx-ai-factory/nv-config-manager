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
"""Tests for DSX Air simulation manager helpers."""

from __future__ import annotations

import hashlib
import json
import shlex
import signal
import subprocess
from datetime import UTC, datetime
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import requests
from air_sdk.exceptions import AirError

import nv_config_manager_installer.air_sim.sim_manager as sim_manager_module
from nv_config_manager_installer.air_sim.models import NVCMServerConfig
from nv_config_manager_installer.air_sim.sim_manager import AirSimulationManager


def _image(name: str, modified: datetime, version: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        version=version,
        modified=modified,
        created=modified,
    )


def _manager_with_images(images: list[SimpleNamespace]) -> AirSimulationManager:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = SimpleNamespace(
        images=SimpleNamespace(list=lambda: iter(images)),
    )
    return manager


def test_resolve_cumulus_vx_images_prefers_exact_name() -> None:
    manager = _manager_with_images(
        [
            _image(
                "cumulus-linux-vx-amd64-5.16.1.0008.qcow2",
                datetime(2026, 1, 2, tzinfo=UTC),
            ),
            _image("cumulus-vx-5.16.1", datetime(2026, 1, 1, tzinfo=UTC)),
        ]
    )

    assert manager.resolve_cumulus_vx_images(["5.16.1"]) == {"5.16.1": "cumulus-vx-5.16.1"}


def test_resolve_cumulus_vx_images_uses_newest_close_match() -> None:
    manager = _manager_with_images(
        [
            _image(
                "cumulus-linux-vx-amd64-5.16.1.0007.qcow2",
                datetime(2026, 1, 1, tzinfo=UTC),
            ),
            _image(
                "cumulus-linux-vx-amd64-5.16.1.0008.qcow2",
                datetime(2026, 1, 2, tzinfo=UTC),
            ),
        ]
    )

    assert manager.resolve_cumulus_vx_images(["5.16.1"]) == {
        "5.16.1": "cumulus-linux-vx-amd64-5.16.1.0008.qcow2"
    }


def test_resolve_cumulus_vx_images_requires_match() -> None:
    manager = _manager_with_images([_image("generic/ubuntu2404", datetime(2026, 1, 1, tzinfo=UTC))])

    with pytest.raises(RuntimeError, match="cumulus-vx-5.16.1"):
        manager.resolve_cumulus_vx_images(["5.16.1"])


def test_configure_etc_hosts_adds_provider_hostname_on_existing_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    commands: list[str] = []

    monkeypatch.setattr(manager, "_ssh_cmd", lambda _host, _port: ["ssh", "worker.example"])

    def fake_run(cmd: list[str], **_kwargs: object) -> SimpleNamespace:
        commands.append(cmd[-1])
        if len(commands) == 1:
            return SimpleNamespace(stdout="192.0.2.10\n")
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(sim_manager_module.subprocess, "run", fake_run)

    assert manager.configure_etc_hosts(
        "worker.example",
        17117,
        additional_hostnames=("netbox.nvcm.air",),
    )
    assert "grep -Fqw -- nvcm.air" in commands[1]
    assert "grep -Fqw -- mcp.nvcm.air" in commands[1]
    assert "192.0.2.10 mcp.nvcm.air" in commands[1]
    assert "grep -Fqw -- netbox.nvcm.air" in commands[1]
    assert "192.0.2.10 netbox.nvcm.air" in commands[1]


def test_configure_nat_rules_enables_dhcp_relay(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    commands: list[str] = []

    def fake_ssh_cmd(host: str, port: int) -> list[str]:
        assert host == "worker.example"
        assert port == 17117
        return ["ssh", "nvcm@worker.example"]

    def fake_run(
        cmd: list[str],
        *,
        capture_output: bool,
        text: bool,
        timeout: int,
    ) -> SimpleNamespace:
        assert capture_output is True
        assert text is True
        remote_command = cmd[-1]
        commands.append(remote_command)
        if "nv-config-manager-dhcp-service" in remote_command:
            return SimpleNamespace(returncode=0, stdout="172.18.255.202\n", stderr="")
        if "nv-config-manager-ztp-service" in remote_command:
            return SimpleNamespace(returncode=0, stdout="172.18.255.201\n", stderr="")
        if "docker network inspect kind" in remote_command:
            return SimpleNamespace(returncode=0, stdout="a0016a226683\n", stderr="")
        if "docker ps" in remote_command:
            return SimpleNamespace(returncode=0, stdout="nvcm-control-plane\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(manager, "_ssh_cmd", fake_ssh_cmd)
    monkeypatch.setattr(sim_manager_module.subprocess, "run", fake_run)

    assert manager.configure_nat_rules(
        "worker.example",
        17117,
        oob_gateway="10.100.0.1",
        relay_return_networks=["10.100.0.0/16"],
        internal_iface="eth1",
    )

    assert not any(
        "-A POSTROUTING -d 172.18.0.0/16 -j MASQUERADE" in command for command in commands
    )
    assert any("-D POSTROUTING -d 172.18.0.0/16 -j MASQUERADE" in command for command in commands)
    accepts = [command for command in commands if "-I DOCKER-USER" in command]
    assert len(accepts) == 4
    assert all(
        "-d 172.18.255." in command or "--ctstate ESTABLISHED,RELATED" in command
        for command in accepts
    )
    assert any(
        "-d 172.18.255.201 -p tcp -m multiport --dports 80,443,2222" in command
        for command in accepts
    )
    assert any("-d 172.18.255.202 -p udp --dport 67" in command for command in accepts)
    assert any("-d 172.18.255.202 -p tcp --dport 80" in command for command in accepts)
    assert any(
        "-p udp --dport 67 -j SNAT --to-source 172.18.255.202" in command for command in commands
    )

    relay_config = next(command for command in commands if "/etc/default/isc-dhcp-relay" in command)
    assert 'SERVERS="172.18.255.202"' in relay_config
    assert 'INTERFACES="eth1 br-a0016a226683"' in relay_config
    assert "sudo systemctl enable isc-dhcp-relay" in commands
    assert "sudo systemctl restart isc-dhcp-relay" in commands
    assert not any("disable --now isc-dhcp-relay" in command for command in commands)


def test_print_socks_instructions_redacts_password(caplog: pytest.LogCaptureFixture) -> None:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.ssh_password = "do-not-log-this-password"

    with caplog.at_level("INFO"):
        manager.print_socks_instructions("worker.example", 17117)

    assert manager.ssh_password not in caplog.text
    assert "sshpass -p '<password>'" in caplog.text


def test_setup_nvcm_server_does_not_log_deployment_script(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    node = SimpleNamespace(name="oob-mgmt-server", state="RUNNING")
    interface = SimpleNamespace(id="interface-id", name="eth0")
    service = SimpleNamespace(
        interface=interface,
        node_port=22,
        worker_fqdn="worker.example",
        worker_port=17117,
    )
    manager.client = SimpleNamespace(
        nodes=SimpleNamespace(list=lambda **_kwargs: [node]),
        interfaces=SimpleNamespace(list=lambda **_kwargs: [interface]),
        services=SimpleNamespace(list=lambda **_kwargs: [service]),
    )
    deployment_script = "export API_PASSWORD=do-not-log-this-script"
    monkeypatch.setattr(
        manager,
        "_generate_nvcm_deploy_script",
        lambda **_kwargs: deployment_script,
    )
    monkeypatch.setattr(sim_manager_module.time, "sleep", lambda _seconds: None)

    with caplog.at_level("INFO"):
        result = manager.setup_nvcm_server(
            "simulation-id",
            NVCMServerConfig(use_existing_server="oob-mgmt-server"),
        )

    assert deployment_script not in caplog.text
    assert "content omitted from logs" in caplog.text
    assert result["deploy_script"] == deployment_script


@pytest.mark.parametrize("cleanup_timeouts", [0, 1, 2])
def test_cloud_init_success_survives_log_stream_cleanup_timeout(
    monkeypatch: pytest.MonkeyPatch,
    cleanup_timeouts: int,
) -> None:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    monkeypatch.setattr(manager, "_ssh_cmd", lambda _host, _port: ["ssh", "worker.example"])
    stream = StringIO(f"{manager._SETUP_COMPLETE_MARKER}\n")
    proc = Mock(pid=12345, stdout=stream)
    proc.wait.side_effect = [
        *[subprocess.TimeoutExpired("log stream", 5) for _ in range(cleanup_timeouts)],
        0,
    ]
    popen = Mock(return_value=proc)
    killpg = Mock()
    monkeypatch.setattr(sim_manager_module.subprocess, "Popen", popen)
    monkeypatch.setattr(
        sim_manager_module.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=0))
    )
    monkeypatch.setattr(sim_manager_module.os, "killpg", killpg)
    monkeypatch.setattr(sim_manager_module.select, "select", lambda *_args: ([stream], [], []))

    assert manager.wait_for_cloud_init("worker.example", 22) is True
    assert popen.call_args.kwargs["start_new_session"] is True
    assert killpg.call_args_list[0].args == (proc.pid, signal.SIGTERM)
    assert killpg.call_count == (1 if cleanup_timeouts == 0 else 2)
    if cleanup_timeouts:
        assert killpg.call_args_list[1].args == (proc.pid, signal.SIGKILL)
    assert stream.closed


def test_cloud_init_tail_cleanup_handles_already_exited_process_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = StringIO()
    proc = Mock(pid=12345, stdout=stream)
    monkeypatch.setattr(sim_manager_module.os, "killpg", Mock(side_effect=ProcessLookupError))

    AirSimulationManager._stop_cloud_init_tail(proc)

    proc.wait.assert_called_once_with(timeout=5)
    assert stream.closed


@pytest.mark.parametrize(
    ("scenario", "expected_success"),
    [
        ("status-timeout", True),
        ("marker-timeout", True),
        ("persistent-timeout", False),
        ("cloud-init-error", False),
        ("missing-marker", False),
    ],
)
def test_cloud_init_polling_retries_timeouts_without_logging_credentials(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    scenario: str,
    expected_success: bool,
) -> None:
    manager = AirSimulationManager.__new__(AirSimulationManager)
    password = "dummy-ssh-password"
    ssh_base = ["sshpass", "-p", password, "ssh", "worker.example"]
    monkeypatch.setattr(manager, "_ssh_cmd", lambda _host, _port: ssh_base)
    stream = StringIO()
    proc = Mock(pid=12345, stdout=stream)
    proc.wait.return_value = 0
    monkeypatch.setattr(sim_manager_module.subprocess, "Popen", Mock(return_value=proc))
    killpg = Mock()
    monkeypatch.setattr(sim_manager_module.os, "killpg", killpg)

    elapsed = [0.0]
    monkeypatch.setattr(sim_manager_module.time, "monotonic", lambda: elapsed[0])

    def select_without_log_output(*_args):
        elapsed[0] += 11
        return [], [], []

    monkeypatch.setattr(sim_manager_module.select, "select", select_without_log_output)
    attempts = {"status": 0, "marker": 0}
    poll_timeouts = []

    def run(command, **kwargs):
        if command[-1] == "true":
            return SimpleNamespace(returncode=0)
        poll_timeouts.append(kwargs["timeout"])
        is_status = command[-3:] == ["cloud-init", "status", "--long"]
        kind = "status" if is_status else "marker"
        attempts[kind] += 1
        if (
            scenario == "persistent-timeout"
            or (scenario == "status-timeout" and is_status and attempts[kind] == 1)
            or (scenario == "marker-timeout" and not is_status and attempts[kind] == 1)
        ):
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if is_status:
            status = "error" if scenario == "cloud-init-error" else "done"
            return SimpleNamespace(returncode=0, stdout=f"status: {status}", stderr="")
        return SimpleNamespace(returncode=1 if scenario == "missing-marker" else 0)

    monkeypatch.setattr(sim_manager_module.subprocess, "run", run)

    with caplog.at_level("INFO"):
        assert manager.wait_for_cloud_init("worker.example", 22, timeout=35) is expected_success

    assert password not in caplog.text
    assert "sshpass" not in caplog.text
    assert stream.closed
    killpg.assert_called_once_with(proc.pid, signal.SIGTERM)
    assert not proc.terminate.called
    assert all(0 < timeout <= 10 for timeout in poll_timeouts)
    if scenario == "persistent-timeout":
        assert attempts["status"] == 3
        assert poll_timeouts[-1] == 2
        assert "Timed out waiting for setup to complete" in caplog.text
    elif scenario == "status-timeout":
        assert attempts["status"] == 2
        assert "Cloud-init status check timed out" in caplog.text
    elif scenario == "marker-timeout":
        assert attempts["marker"] == 2
        assert "Setup marker check timed out" in caplog.text
    elif scenario == "cloud-init-error":
        assert "Cloud-init reported an error" in caplog.text
    else:
        assert "completed without the setup-complete marker" in caplog.text


def _bootstrap_deployment():
    return subprocess.CompletedProcess(
        [],
        0,
        stdout=json.dumps(
            {
                "spec": {
                    "template": {
                        "spec": {
                            "imagePullSecrets": [{"name": "registry-credentials"}],
                            "securityContext": {"runAsUser": 1000},
                            "initContainers": [
                                {
                                    "name": "temporal-setup",
                                    "image": "registry.example/bootstrap:test",
                                    "imagePullPolicy": "Always",
                                    "env": [
                                        {"name": "TEMPORAL_ADDR", "value": "custom-frontend:7443"},
                                        {"name": "TEMPORAL_NAMESPACE", "value": "custom-namespace"},
                                    ],
                                }
                            ],
                        }
                    }
                }
            }
        ),
        stderr="",
    )


def _temporal_check_manager(monkeypatch, results, deployment_response=None, cleanup_response=None):
    manager = AirSimulationManager.__new__(AirSimulationManager)
    monkeypatch.setattr(manager, "_ssh_cmd", lambda _host, _port: ["ssh", "worker.example"])
    monkeypatch.setattr(sim_manager_module.time, "sleep", lambda _seconds: None)
    commands = []
    responses = iter(results)

    def run(cmd, **kwargs):
        commands.append(cmd[-1])
        if "kubectl get deployment/" in cmd[-1]:
            return deployment_response or _bootstrap_deployment()
        if "kubectl delete pod" in cmd[-1]:
            return cleanup_response or subprocess.CompletedProcess([], 0, stdout="", stderr="")
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(sim_manager_module.subprocess, "run", run)
    return manager, commands


def _attribute_response(exclude=()):
    return subprocess.CompletedProcess(
        [],
        0,
        stdout=json.dumps(
            {
                "customAttributes": {
                    name: kind
                    for name, kind in AirSimulationManager._TEMPORAL_SEARCH_ATTRIBUTES.items()
                    if name not in exclude
                }
            }
        ),
        stderr="",
    )


def test_temporal_search_attributes_use_deployed_bootstrap_cli(monkeypatch):
    manager, commands = _temporal_check_manager(monkeypatch, [_attribute_response()])
    assert manager.ensure_temporal_search_attributes("worker.example", 17117)
    assert len(commands) == 3
    args = shlex.split(commands[1])
    assert args[args.index("--image") + 1] == "registry.example/bootstrap:test"
    assert args[args.index("--image-pull-policy") + 1] == "Always"
    assert args[args.index("--address") + 1] == "custom-frontend:7443"
    assert args[args.index("--namespace") + 1] == "custom-namespace"
    assert args[args.index("--output") + 1] == "json"
    assert "python" not in args
    assert "--rm" in args
    overrides = json.loads(args[args.index("--overrides") + 1])["spec"]
    assert overrides["imagePullSecrets"] == [{"name": "registry-credentials"}]
    assert overrides["securityContext"] == {"runAsUser": 1000}
    assert overrides["automountServiceAccountToken"] is False
    assert overrides["activeDeadlineSeconds"] == 120
    pod = args[args.index("run") + 1]
    assert pod in commands[2]
    assert "--ignore-not-found --wait=false" in commands[2]


@pytest.mark.parametrize(
    "response",
    [
        subprocess.CompletedProcess([], 127, stdout="", stderr="executable not found"),
        subprocess.CompletedProcess([], 0, stdout="not JSON", stderr=""),
        subprocess.CompletedProcess([], 0, stdout="[]", stderr=""),
        subprocess.CompletedProcess([], 0, stdout="", stderr=""),
        subprocess.TimeoutExpired("ssh", 150),
    ],
)
def test_temporal_check_errors_cleanup_without_restart_or_missing_claim(
    monkeypatch, caplog, response
):
    manager, commands = _temporal_check_manager(monkeypatch, [response, response])
    assert not manager.ensure_temporal_search_attributes("worker.example", 17117, max_attempts=2)
    assert len(commands) == 6
    assert sum("kubectl delete pod" in command for command in commands) == 2
    assert not any("rollout" in command for command in commands)
    assert "Could not check Temporal search attributes" in caplog.text
    assert "Unable to verify Temporal search attributes" in caplog.text
    assert "Missing Temporal search attributes" not in caplog.text
    assert "still missing" not in caplog.text


def test_temporal_check_preserves_remote_error_diagnostics(monkeypatch, caplog):
    response = subprocess.CompletedProcess([], 1, stdout="", stderr="permission denied")
    manager, commands = _temporal_check_manager(monkeypatch, [response])
    assert not manager.ensure_temporal_search_attributes("worker.example", 17117, max_attempts=1)
    assert "permission denied" in caplog.text
    assert "exit 1" in caplog.text


def test_temporal_check_retries_a_failed_query_without_restarting(monkeypatch):
    manager, commands = _temporal_check_manager(
        monkeypatch,
        [
            subprocess.TimeoutExpired("ssh", 150),
            _attribute_response(),
        ],
    )
    assert manager.ensure_temporal_search_attributes("worker.example", 17117, max_attempts=2)
    assert len(commands) == 6
    assert not any("rollout" in command for command in commands)


def test_temporal_check_restarts_only_for_confirmed_missing_attributes(monkeypatch, caplog):
    success = subprocess.CompletedProcess([], 0, stdout="", stderr="")
    manager, commands = _temporal_check_manager(
        monkeypatch,
        [
            _attribute_response(exclude=["ReadRoles"]),
            success,
            success,
            _attribute_response(),
        ],
    )
    assert manager.ensure_temporal_search_attributes("worker.example", 17117)
    assert len(commands) == 8
    assert "rollout restart" in commands[3]
    assert "rollout status" in commands[4]
    assert "Missing Temporal search attributes (attempt 1/3): ReadRoles" in caplog.text


@pytest.mark.parametrize("fail_rollout", [False, True])
def test_temporal_check_reports_failed_recovery(monkeypatch, caplog, fail_rollout):
    responses = [_attribute_response(exclude=["ReadRoles"])]
    if fail_rollout:
        responses.append(subprocess.CompletedProcess([], 0, stdout="", stderr=""))
    responses.append(subprocess.CompletedProcess([], 1, stdout="", stderr="rollout failed"))
    manager, commands = _temporal_check_manager(monkeypatch, responses)
    assert not manager.ensure_temporal_search_attributes("worker.example", 17117)
    assert "Could not restart Temporal worker or complete its rollout" in caplog.text
    assert "rollout failed" in caplog.text


def test_temporal_check_matches_exact_attribute_names(monkeypatch, caplog):
    response = _attribute_response(exclude=["User"])
    attributes = json.loads(response.stdout)
    attributes["customAttributes"]["UserSuffix"] = "Keyword"
    response.stdout = json.dumps(attributes)
    manager, commands = _temporal_check_manager(monkeypatch, [response])
    assert not manager.ensure_temporal_search_attributes("worker.example", 17117, max_attempts=1)
    assert "still missing after 1 attempts: User." in caplog.text
    assert len(commands) == 3


@pytest.mark.parametrize(
    "deployment_response",
    [
        subprocess.CompletedProcess([], 1, stdout="", stderr="permission denied"),
        subprocess.CompletedProcess(
            [], 0, stdout='{"spec": {"template": {"spec": {"initContainers": []}}}}', stderr=""
        ),
        subprocess.CompletedProcess([], 0, stdout="not JSON", stderr=""),
        subprocess.CompletedProcess([], 0, stdout='{"unexpected": []}', stderr=""),
    ],
)
def test_temporal_bootstrap_discovery_failures_do_not_create_pods_or_restart(
    monkeypatch, caplog, deployment_response
):
    manager, commands = _temporal_check_manager(
        monkeypatch, [], deployment_response=deployment_response
    )
    assert not manager.ensure_temporal_search_attributes("worker.example", 17117, max_attempts=1)
    assert len(commands) == 1
    assert "kubectl get deployment/" in commands[0]
    assert "Could not check Temporal search attributes" in caplog.text
    assert "still missing" not in caplog.text


def test_temporal_check_reports_cleanup_failure_without_losing_query_result(monkeypatch, caplog):
    cleanup = subprocess.CompletedProcess([], 1, stdout="", stderr="delete denied")
    manager, commands = _temporal_check_manager(
        monkeypatch, [_attribute_response()], cleanup_response=cleanup
    )
    assert manager.ensure_temporal_search_attributes("worker.example", 17117)
    assert "Could not clean up Temporal check pod" in caplog.text
    assert "delete denied" in caplog.text


def test_temporal_check_handles_an_empty_custom_attribute_map(monkeypatch, caplog):
    response = subprocess.CompletedProcess(
        [], 0, stdout='{"systemAttributes": {"WorkflowId": "Keyword"}}', stderr=""
    )
    manager, commands = _temporal_check_manager(monkeypatch, [response])
    assert not manager.ensure_temporal_search_attributes("worker.example", 17117, max_attempts=1)
    assert "Missing Temporal search attributes" in caplog.text
    assert "Unable to verify" not in caplog.text


@pytest.mark.parametrize("phase", ["discovery", "query", "cleanup", "restart", "rollout"])
def test_temporal_check_timeouts_do_not_log_ssh_credentials(monkeypatch, caplog, phase):
    success = subprocess.CompletedProcess([], 0, stdout="", stderr="")
    responses = [_attribute_response(exclude=["ReadRoles"]), success]
    if phase in {"query", "cleanup"}:
        responses = [_attribute_response()]
    manager, commands = _temporal_check_manager(monkeypatch, responses)
    password = "dummy-ssh-password-for-temporal-check"
    ssh_base = ["sshpass", "-p", password, "ssh", "worker.example"]
    monkeypatch.setattr(manager, "_ssh_cmd", lambda _host, _port: ssh_base)
    original_run = sim_manager_module.subprocess.run
    matches = {
        "discovery": "kubectl get deployment/",
        "query": "kubectl run",
        "cleanup": "kubectl delete pod",
        "restart": "kubectl rollout restart",
        "rollout": "kubectl rollout status",
    }

    def run(command, **kwargs):
        if matches[phase] in command[-1]:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return original_run(command, **kwargs)

    monkeypatch.setattr(sim_manager_module.subprocess, "run", run)
    assert manager.ensure_temporal_search_attributes(
        "worker.example",
        17117,
        max_attempts=2 if phase in {"restart", "rollout"} else 1,
    ) is (phase == "cleanup")
    assert "Remote command timed out after" in caplog.text
    assert password not in caplog.text
    assert "sshpass" not in caplog.text


@pytest.mark.parametrize("rollout_timeout", [300, 90])
def test_temporal_rollout_deadline_is_independent_of_retry_delay(monkeypatch, rollout_timeout):
    success = subprocess.CompletedProcess([], 0, stdout="", stderr="")
    manager, commands = _temporal_check_manager(
        monkeypatch,
        [
            _attribute_response(exclude=["ReadRoles"]),
            success,
            success,
            _attribute_response(),
        ],
    )
    original_run = sim_manager_module.subprocess.run
    rollout_calls = []
    sleeps = []

    def run(command, **kwargs):
        if "kubectl rollout status" in command[-1]:
            rollout_calls.append((command[-1], kwargs["timeout"]))
        return original_run(command, **kwargs)

    monkeypatch.setattr(sim_manager_module.subprocess, "run", run)
    monkeypatch.setattr(sim_manager_module.time, "sleep", sleeps.append)
    assert manager.ensure_temporal_search_attributes(
        "worker.example",
        17117,
        wait_between=2,
        rollout_timeout=rollout_timeout,
    )
    assert len(rollout_calls) == 1
    command, timeout = rollout_calls[0]
    assert f"--timeout={rollout_timeout}s" in command
    assert timeout == rollout_timeout + 15
    assert sleeps == [2]


def test_cloud_init_does_not_update_a_shared_legacy_object():
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = MagicMock()
    manager.org_id = "test-org"
    node = MagicMock()
    node.name = "oob-mgmt-server"
    legacy = MagicMock()
    legacy.name = "oob-mgmt-server-cloud-init"
    manager.client.nodes.list.return_value = [node]
    manager.client.user_configs.list.return_value = [legacy]
    manager.client.user_configs.create.return_value = SimpleNamespace(id="private-config")
    manager.client.simulations.get.return_value = SimpleNamespace(creator="test-owner")
    manager.attach_cloud_init("simulation-id", node.name, "#cloud-config")
    legacy.update.assert_not_called()
    assert (
        manager.client.user_configs.create.call_args.kwargs["name"]
        == f"nvcm-{hashlib.sha256(b'test-owner').hexdigest()[:16]}-oob-mgmt-server-simulation-id-cloud-init"
    )
    node.set_cloud_init_assignment.assert_called_once_with({"user_data": "private-config"})


def test_delete_simulation_removes_only_its_scoped_cloud_init():
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = MagicMock()
    owned = SimpleNamespace(id="owned", name="oob-mgmt-server-sim-one-cloud-init")
    legacy = SimpleNamespace(id="legacy", name="oob-mgmt-server-cloud-init")
    other = SimpleNamespace(id="other", name="oob-mgmt-server-sim-two-cloud-init")
    manager.client.user_configs.list.return_value = [owned, legacy, other]
    manager.delete_simulation("sim-one")
    manager.client.simulations.delete.assert_called_once_with("sim-one")
    manager.client.user_configs.delete.assert_called_once_with("owned")


def test_failed_simulation_delete_preserves_cloud_init():
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = MagicMock()
    manager.client.user_configs.list.return_value = [
        SimpleNamespace(id="owned", name="oob-mgmt-server-sim-one-cloud-init")
    ]
    manager.client.simulations.delete.side_effect = RuntimeError("Air unavailable")
    with pytest.raises(RuntimeError, match="Air unavailable"):
        manager.delete_simulation("sim-one")
    manager.client.user_configs.delete.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        "gone",
        "forbidden",
        "unavailable",
        "network",
        "delete-race",
        "delete-denied",
        "list-error",
        "not-created",
    ],
)
def test_new_lab_cleanup_is_owned_and_best_effort(failure):
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = MagicMock()
    manager.org_id = "test-org"
    gone = "11111111-1111-1111-1111-111111111111"
    current = "22222222-2222-2222-2222-222222222222"
    if failure != "not-created":
        manager._created_simulation_owners = {current: "test-owner"}
    owner_prefix = f"nvcm-{hashlib.sha256(b'test-owner').hexdigest()[:16]}-"
    node = SimpleNamespace(name="oob-mgmt-server", set_cloud_init_assignment=Mock())
    manager.client.nodes.list.return_value = [node]
    orphan = SimpleNamespace(
        id="orphan",
        kind="cloud-init-user-data",
        name=f"{owner_prefix}oob-mgmt-server-{gone}-cloud-init",
    )
    live = SimpleNamespace(
        id="live",
        kind="cloud-init-user-data",
        name=f"{owner_prefix}oob-mgmt-server-{current}-cloud-init",
        update=Mock(),
    )
    shared = SimpleNamespace(
        id="shared", kind="cloud-init-user-data", name="oob-mgmt-server-cloud-init"
    )
    other_owner = SimpleNamespace(
        id="other",
        kind="cloud-init-user-data",
        name=f"nvcm-OTHER-oob-mgmt-server-{gone}-cloud-init",
    )
    unmarked = SimpleNamespace(
        id="unmarked", kind="cloud-init-user-data", name=f"oob-mgmt-server-{gone}-cloud-init"
    )
    configs = [orphan, live, shared, other_owner, unmarked]
    manager.client.user_configs.list.return_value = configs
    if failure == "list-error":
        manager.client.user_configs.list.side_effect = [
            requests.ConnectionError(),
            configs,
            configs,
        ]

    def get_simulation(pk):
        if pk == current:
            return SimpleNamespace(creator="test-owner")
        assert pk == gone
        if failure == "network":
            raise requests.ConnectionError()
        status = {"forbidden": 403, "unavailable": 503}.get(failure, 404)
        raise AirError("lookup", status_code=status)

    manager.client.simulations.get.side_effect = get_simulation
    if failure in ("delete-race", "delete-denied"):
        manager.client.user_configs.delete.side_effect = AirError(
            "delete", status_code=404 if failure == "delete-race" else 403
        )
    manager.attach_cloud_init(current, node.name, "#cloud-config")
    # A second fixture host attachment must not repeat the global cleanup.
    manager.attach_cloud_init(current, node.name, "#cloud-config")
    if failure in ("gone", "delete-race", "delete-denied"):
        manager.client.user_configs.delete.assert_called_once_with("orphan")
    else:
        manager.client.user_configs.delete.assert_not_called()
    assert live.update.call_count == 2
    assert node.set_cloud_init_assignment.call_count == 2
    assert manager.client.user_configs.list.call_count == (2 if failure == "not-created" else 3)


def test_simulation_deletion_survives_userconfig_listing_failure():
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = MagicMock()
    manager.client.user_configs.list.side_effect = RuntimeError("listing unavailable")
    manager.delete_simulation("owned-sim")
    manager.client.simulations.delete.assert_called_once_with("owned-sim")
    manager.client.user_configs.delete.assert_not_called()


def test_simulation_cleanup_continues_after_one_userconfig_delete_failure():
    manager = AirSimulationManager.__new__(AirSimulationManager)
    manager.client = MagicMock()
    manager.client.user_configs.list.return_value = [
        SimpleNamespace(id=name, name=f"{name}-owned-sim-cloud-init")
        for name in ("first", "second")
    ]
    manager.client.user_configs.delete.side_effect = [RuntimeError("cleanup unavailable"), None]
    manager.delete_simulation("owned-sim")
    assert [c.args[0] for c in manager.client.user_configs.delete.call_args_list] == [
        "first",
        "second",
    ]
