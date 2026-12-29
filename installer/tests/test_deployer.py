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
"""Tests for nv_config_manager_installer.deployer -- step sequencing, callbacks, and re-run detection."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from kubernetes.client.rest import ApiException

from nv_config_manager_installer.accounts import build_config_secrets_ini
from nv_config_manager_installer.deployer import (
    Deployer,
    DeployOptions,
    DeployStep,
    StepStatus,
    _get_image_digest_tag,
    _hash_content_dir,
    _kind_api_server,
    _kind_preload_images,
    _parallel_build_limit,
    _ParallelCommand,
    _poll_pod_summary,
    _RerunState,
    _run_logged_parallel,
    _unready_pod_summary_lines,
    find_project_root,
)
from nv_config_manager_installer.k8s import LOADER_POD_IMAGE, PodExecError, RolloutTarget
from nv_config_manager_installer.nautobot_jobs import NautobotJobRunner
from nv_config_manager_installer.schema import (
    ClusterConfig,
    ContentConfig,
    DCIMConfig,
    GatewayType,
    GitTokenEntry,
    ImagePullSecret,
    ImagesConfig,
    ImageSource,
    InfrastructureConfig,
    JobPath,
    JobsConfig,
    K8sSecretGroup,
    KubernetesSecretsConfig,
    NetworkSecretEntry,
    NVConfigManagerInstallConfig,
    PostDeployJob,
    RedfishConfig,
    RedfishVendorCreds,
    SecretsConfig,
    SecretsMethod,
    ServicesConfig,
    SiteConfig,
    SSOProvider,
    TemplatePath,
    ZTPStorageConfig,
    ZTPStorageType,
)

_OPERATOR_VERSIONS = """\
GATEWAY_API_VERSION=v1.4.1
ENVOY_GATEWAY_VERSION=v1.6.5
CERT_MANAGER_VERSION=v1.20.2
CNPG_OPERATOR_VERSION=0.28.0
PROMETHEUS_CRD_VERSION=v0.90.1
PROMETHEUS_OPERATOR_VERSION=84.5.0
"""

_ENVOY_GATEWAY_CRDS = """\
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: referencegrants.gateway.networking.k8s.io
spec:
  group: gateway.networking.k8s.io
---
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: envoyproxies.gateway.envoyproxy.io
spec:
  group: gateway.envoyproxy.io
"""


def _make_config() -> NVConfigManagerInstallConfig:
    return NVConfigManagerInstallConfig(
        cluster=ClusterConfig(hostname="test.local"),
        secrets=SecretsConfig(config_manager_service_username="nv-config-manager"),
        sites=[SiteConfig(name="dc01")],
    )


_TEST_KUBE_CONTEXT = "test-context"


@pytest.fixture(autouse=True)
def _stub_kube_context_helpers():
    """Stub the module-level kube-context helpers used by Deployer.run().

    Two helpers in ``nv_config_manager_installer.deployer`` reach past the K8sClient mock
    and shell out to real ``kubectl``:

    * ``kubectl_current_context()`` — the prereq step calls this to detect a
      mismatch between the Python kubernetes client's bound context and what
      kubectl reports. On a CI runner that has kubectl installed, its
      current-context would never match the mock's ``_TEST_KUBE_CONTEXT`` and
      the mismatch check would raise.
    * ``pin_kubeconfig_to_current_context()`` — Deployer.run() calls this
      first thing to materialize a single-context kubeconfig under /tmp. We
      don't want tests touching the host filesystem or invoking kubectl.
    * ``_gateway_class_helm_owner()`` — helm install checks whether an
      existing GatewayClass belongs to another Helm release. Most deployer
      tests are not exercising that cluster probe and should not require
      kubectl to be installed.

    Pin these boundaries: the context helper returns the same value the mock
    K8sClient advertises; the pinning helper is a no-op (returns None,
    deployer just logs a warning and proceeds); the GatewayClass helper
    behaves as though the resource is absent.
    """
    with (
        patch(
            "nv_config_manager_installer.deployer.kubectl_current_context",
            return_value=_TEST_KUBE_CONTEXT,
        ),
        patch(
            "nv_config_manager_installer.deployer.pin_kubeconfig_to_current_context",
            return_value=None,
        ),
        patch(
            "nv_config_manager_installer.deployer._gateway_class_helm_owner",
            return_value=None,
        ),
    ):
        yield


def _mock_k8s():
    """Create a MagicMock that satisfies the K8sClient interface."""
    k8s = MagicMock()
    k8s.check_connectivity.return_value = True
    k8s.ensure_namespace.return_value = False
    k8s.secret_exists.return_value = False
    k8s.read_secret_data.return_value = {}
    k8s.get_pvc_annotation.return_value = ""
    k8s.list_deployment_names.return_value = []
    k8s.restart_deployment_for_rollout.return_value = RolloutTarget("test-uid", 4)
    # Match what the real K8sClient sets after binding to a context. The
    # deployer's prereq + create-namespace steps now check these explicitly to
    # detect Python-vs-kubectl context drift; a bare MagicMock would surface
    # as `<MagicMock ...>` and fail the equality check.
    k8s.active_context = _TEST_KUBE_CONTEXT
    k8s.api_server = "https://test.local:6443"
    k8s.namespace_phase.return_value = "Active"
    return k8s


class RecordingCallback:
    """Test callback that records all events."""

    def __init__(self):
        self.step_updates: list[tuple[str, str]] = []
        self.logs: list[str] = []
        self.completed: list[tuple[bool, list[str]]] = []

    def on_step_update(self, step: DeployStep) -> None:
        self.step_updates.append((step.id, step.status))

    def on_log(self, message: str) -> None:
        self.logs.append(message)

    def on_complete(self, success: bool, endpoints: list[str]) -> None:
        self.completed.append((success, endpoints))


def test_project_root_defaults_to_installer_source_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unrelated repository in cwd cannot capture installer path resolution."""
    (tmp_path / "Makefile").write_text("wrapper repository\n")
    monkeypatch.chdir(tmp_path)

    assert find_project_root() == Path(__file__).resolve().parents[2]
    assert find_project_root(tmp_path) == tmp_path.resolve()


@pytest.mark.parametrize("ipv6", [False, True])
@pytest.mark.parametrize("release", ["nv-config-manager", "lab"])
def test_post_deploy_refreshes_each_enabled_dhcp_family(ipv6, release):
    config = _make_config()
    config.cluster.release_name = release
    config.services.config_store = True
    config.services.dhcp = True
    config.services.dhcp6 = ipv6
    config.content.run_after_deploy = [PostDeployJob(job="jobs.bootstrap.SiteBootstrap")]
    deployer = Deployer(config, DeployOptions(), RecordingCallback())
    deployer._k8s = _mock_k8s()
    deployer._refresh_caches()
    base = "nv-config-manager" if release == "nv-config-manager" else "lab-nv-config-manager"
    expected = [f"{base}-config-store-cache-refresh", f"{base}-dhcp-refresh"]
    if ipv6:
        expected.append(f"{base}-dhcp-v6-refresh")
    assert [
        call.args[0] for call in deployer._k8s.restart_deployment_for_rollout.call_args_list
    ] == expected
    assert [call.args[0] for call in deployer._k8s.wait_for_rollout.call_args_list] == expected


def test_cache_refresh_waits_only_for_restarted_deployments() -> None:
    config = _make_config()
    config.services.config_store = True
    config.services.dhcp = True
    config.services.dhcp6 = False
    config.content.run_after_deploy = [PostDeployJob(job="jobs.bootstrap.SiteBootstrap")]
    deployer = Deployer(config, DeployOptions(), RecordingCallback())
    k8s = _mock_k8s()
    target = RolloutTarget("dhcp-uid", 9)
    k8s.restart_deployment_for_rollout.side_effect = [ApiException(status=503), target]
    deployer._k8s = k8s

    deployer._refresh_caches()

    k8s.wait_for_rollout.assert_called_once_with(
        "nv-config-manager-dhcp-refresh",
        config.cluster.namespace,
        timeout=120,
        target=target,
    )


class TestDeployerInit:
    def test_steps_initialized(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        assert len(deployer.steps) == 19
        assert all(s.status == StepStatus.PENDING for s in deployer.steps)

    def test_step_ids_unique(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        ids = [s.id for s in deployer.steps]
        assert len(ids) == len(set(ids))

    def test_revalidates_tui_config_before_deployment(self):
        config = _make_config()
        config.services.nautobot = False
        config.services.external_nautobot_url = "https://nb.example.com"
        config.content.run_after_deploy = [PostDeployJob(job="jobs.bootstrap.SiteBootstrap")]

        with pytest.raises(ValueError, match="post-deploy jobs require a local Nautobot"):
            Deployer(config, DeployOptions())


class TestGatewayClassReuse:
    @patch(
        "nv_config_manager_installer.deployer._gateway_class_helm_owner",
        return_value=("kiwi-platform", "kiwi"),
    )
    def test_reuses_gateway_class_owned_by_another_release(self, mock_owner):
        config = _make_config()
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)

        assert deployer._should_reuse_existing_gateway_class() is True
        assert any("gateway.createGatewayClass=false" in line for line in callback.logs)
        mock_owner.assert_called_once_with()

    @patch(
        "nv_config_manager_installer.deployer._gateway_class_helm_owner",
        return_value=("nv-config-manager", "nv-config-manager"),
    )
    def test_keeps_gateway_class_when_owned_by_current_release(self, mock_owner):
        config = _make_config()
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)

        assert deployer._should_reuse_existing_gateway_class() is False
        assert callback.logs == []
        mock_owner.assert_called_once_with()

    @patch("nv_config_manager_installer.deployer._gateway_class_helm_owner", return_value=None)
    def test_keeps_gateway_class_when_absent(self, mock_owner):
        config = _make_config()
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)

        assert deployer._should_reuse_existing_gateway_class() is False
        assert callback.logs == []
        mock_owner.assert_called_once_with()

    @patch(
        "nv_config_manager_installer.deployer._gateway_class_helm_owner",
        return_value=("kiwi-platform", "kiwi"),
    )
    def test_keeps_gateway_class_when_creation_disabled_in_config(self, mock_owner):
        config = _make_config()
        config.infrastructure = InfrastructureConfig(create_gateway_class=False)
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)

        assert deployer._should_reuse_existing_gateway_class() is False
        assert callback.logs == []
        mock_owner.assert_not_called()


class TestStepSequencing:
    def test_derived_provider_hooks_wrap_helm_install(self, monkeypatch, tmp_path):
        calls: list[str] = []

        class ProviderDeployer(Deployer):
            def _run_provider_pre_helm_install(self) -> None:
                calls.append("provider-pre")

            def _helm_install(self) -> None:
                calls.append("helm")

            def _run_provider_post_helm_install(self) -> None:
                calls.append("provider-post")

        deployer = ProviderDeployer(_make_config(), DeployOptions(), RecordingCallback())
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.find_project_root", lambda _explicit: tmp_path
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.pin_kubeconfig_to_current_context", lambda: None
        )
        monkeypatch.setattr(deployer, "_validate_project_paths", lambda _root: None)
        for method_name in (
            "_check_prerequisites",
            "_detect_existing_state",
            "_build_images",
            "_load_kind",
            "_install_crds",
            "_create_namespace",
            "_create_secrets",
            "_populate_vault",
            "_setup_jobs_pvc",
            "_setup_templates_pvc",
            "_setup_ztp_pvc",
            "_generate_values",
            "_patch_gateway",
            "_restart_nautobot",
            "_restart_render_service",
            "_run_post_deploy_jobs",
            "_refresh_caches",
            "_run_integration_tests",
        ):
            monkeypatch.setattr(deployer, method_name, lambda: None)
        monkeypatch.setattr(deployer, "_collect_endpoints", lambda: [])

        assert deployer.run() is True
        assert calls == ["provider-pre", "helm", "provider-post"]

    @patch("nv_config_manager_installer.deployer.shutil.which", return_value=None)
    def test_prereqs_fail_when_kubectl_missing(self, mock_which):
        config = _make_config()
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)
        success = deployer.run()
        assert not success
        assert any(s[1] == StepStatus.FAILED for s in callback.step_updates)

    def test_prereqs_require_docker_for_load_kind(self, monkeypatch):
        def fake_which(tool):
            return None if tool == "docker" else f"/usr/bin/{tool}"

        monkeypatch.setattr("nv_config_manager_installer.deployer.shutil.which", fake_which)
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.K8sClient",
            lambda *a, **kw: _mock_k8s(),
        )

        deployer = Deployer(
            _make_config(),
            DeployOptions(load_kind=True, kind_cluster="x"),
            RecordingCallback(),
        )
        with pytest.raises(RuntimeError, match=r"docker is required for --load-kind"):
            deployer._check_prerequisites()

    def test_prereqs_require_running_docker_daemon_for_load_kind(self, monkeypatch):
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.shutil.which",
            lambda tool: f"/usr/bin/{tool}",
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.K8sClient",
            lambda *a, **kw: _mock_k8s(),
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.kubectl_current_context",
            lambda: None,
        )

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["docker", "info"]:
                return MagicMock(
                    returncode=1,
                    stdout="",
                    stderr="Cannot connect to the Docker daemon at unix:///var/run/docker.sock",
                )
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)

        deployer = Deployer(
            _make_config(),
            DeployOptions(load_kind=True, kind_cluster="x"),
            RecordingCallback(),
        )
        with pytest.raises(
            RuntimeError,
            match=r"docker daemon is required for --load-kind but is not reachable",
        ):
            deployer._check_prerequisites()

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_skip_steps_when_not_requested(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s_cls.return_value = _mock_k8s()
        mock_result = MagicMock(returncode=0, stdout="", stderr="")
        mock_run.return_value = mock_result
        mock_run_logged.return_value = mock_result
        config = _make_config()
        callback = RecordingCallback()
        options = DeployOptions()
        deployer = Deployer(config, options, callback)
        with patch.object(
            deployer, "_helm_install", lambda: deployer._skip_step("helm-install", "test")
        ):
            deployer.run()
        statuses = dict(callback.step_updates)
        assert statuses.get("build-images") == StepStatus.SKIPPED
        assert statuses.get("load-kind") == StepStatus.SKIPPED
        assert statuses.get("install-crds") == StepStatus.SKIPPED
        assert statuses.get("helm-install") == StepStatus.SKIPPED

    def test_callback_protocol(self):
        cb = RecordingCallback()
        step = DeployStep(id="test", label="Test step", status=StepStatus.RUNNING)
        cb.on_step_update(step)
        cb.on_log("test message")
        cb.on_complete(True, ["http://test/"])
        assert len(cb.step_updates) == 1
        assert len(cb.logs) == 1
        assert len(cb.completed) == 1


class TestInstallCrds:
    def test_kgateway_rejects_envoy_gateway_install(self):
        config = _make_config()
        config.infrastructure.gateway = GatewayType.KGATEWAY
        deployer = Deployer(
            config,
            DeployOptions(install_envoy_gateway=True),
            RecordingCallback(),
        )

        with pytest.raises(RuntimeError, match="install kgateway"):
            deployer._install_crds()

    def test_cert_manager_online_install_uses_matching_pin(self, tmp_path, monkeypatch):
        (tmp_path / "helm").mkdir()
        (tmp_path / "operator-versions.env").write_text(_OPERATOR_VERSIONS)
        run_commands: list[list[str]] = []
        logged_commands: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            run_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)

        deployer = Deployer(
            _make_config(),
            DeployOptions(chart_dir=str(tmp_path / "helm"), install_cert_manager=True),
            RecordingCallback(),
        )
        deployer._install_crds()

        assert any("charts.jetstack.io" in " ".join(cmd) for cmd in run_commands)
        assert any("v1.20.2/cert-manager.crds.yaml" in " ".join(cmd) for cmd in logged_commands)
        cert_cmd = next(
            cmd
            for cmd in logged_commands
            if cmd[:4] == ["helm", "upgrade", "--install", "cert-manager"]
        )
        assert cert_cmd[cert_cmd.index("--version") + 1] == "v1.20.2"

    def test_keda_online_install_leaves_upstream_images_alone(self, tmp_path, monkeypatch):
        """With no private registry, KEDA's image defaults must be left untouched.

        The chart's repository values are registry-relative ("kedacore/keda"), so
        emitting the ``image.*.registry=""`` that the private-registry path needs
        would resolve them against Docker Hub instead of ghcr.io.
        """
        (tmp_path / "helm").mkdir()
        (tmp_path / "operator-versions.env").write_text(_OPERATOR_VERSIONS)
        run_commands: list[list[str]] = []
        logged_commands: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            run_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)

        config = _make_config()
        config.infrastructure.monitoring.observability_enabled = True
        deployer = Deployer(
            config,
            DeployOptions(chart_dir=str(tmp_path / "helm")),
            RecordingCallback(),
        )
        deployer._install_crds()

        keda_cmd = next(
            cmd for cmd in logged_commands if cmd[:4] == ["helm", "upgrade", "--install", "keda"]
        )
        assert "kedacore/keda" in keda_cmd
        assert keda_cmd[keda_cmd.index("--version") + 1] == "2.20.1"
        assert any("kedacore.github.io" in " ".join(cmd) for cmd in run_commands)
        assert not any(arg.startswith("image.") for arg in keda_cmd), (
            f"KEDA install should not override images without a registry: {keda_cmd}"
        )

    def test_airgap_operator_installs_use_local_artifacts(self, tmp_path, monkeypatch):
        root = tmp_path / "bundle"
        chart_dir = root / "helm"
        charts_dir = root / "charts"
        manifests_dir = root / "manifests"
        chart_dir.mkdir(parents=True)
        charts_dir.mkdir()
        manifests_dir.mkdir()
        (root / "operator-versions.env").write_text(_OPERATOR_VERSIONS)
        (charts_dir / "cert-manager-v1.20.2.tgz").touch()
        (charts_dir / "cloudnative-pg-0.28.0.tgz").touch()
        (charts_dir / "gateway-helm-v1.6.5.tgz").touch()
        (charts_dir / "prometheus-operator-crds-28.0.1.tgz").touch()
        (charts_dir / "keda-2.20.1.tgz").touch()
        (manifests_dir / "gateway-api-v1.4.1.yaml").touch()

        run_commands: list[list[str]] = []
        logged_commands: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            run_commands.append(cmd)
            if cmd[:3] == ["helm", "show", "crds"]:
                return MagicMock(returncode=0, stdout=_ENVOY_GATEWAY_CRDS, stderr="")
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)

        config = _make_config()
        config.cluster.airgapped = True
        config.infrastructure.monitoring.observability_enabled = True
        config.images = ImagesConfig(
            source=ImageSource.REGISTRY,
            registry="registry.example.com/nv-config-manager",
        )
        deployer = Deployer(
            config,
            DeployOptions(
                chart_dir=str(chart_dir),
                install_envoy_gateway=True,
                install_cert_manager=True,
                install_cnpg_operator=True,
            ),
            RecordingCallback(),
        )
        deployer._install_crds()

        rendered_commands = [" ".join(cmd) for cmd in logged_commands]
        assert any(
            str(manifests_dir / "gateway-api-v1.4.1.yaml") in cmd for cmd in rendered_commands
        )
        assert any("envoy-gateway-crds.yaml" in cmd for cmd in rendered_commands)
        assert any(str(charts_dir / "gateway-helm-v1.6.5.tgz") in cmd for cmd in rendered_commands)
        envoy_cmd = next(
            cmd for cmd in logged_commands if cmd[:4] == ["helm", "upgrade", "--install", "eg"]
        )
        assert "--skip-crds" in envoy_cmd
        assert "--force-conflicts" not in envoy_cmd
        assert "--take-ownership" not in envoy_cmd
        assert (
            "global.images.envoyGateway.image="
            "registry.example.com/nv-config-manager/envoyproxy/gateway:v1.6.5" in envoy_cmd
        )
        assert (
            "global.images.ratelimit.image="
            "registry.example.com/nv-config-manager/envoyproxy/ratelimit:c8765e89" in envoy_cmd
        )

        cert_cmd = next(
            cmd
            for cmd in logged_commands
            if cmd[:4] == ["helm", "upgrade", "--install", "cert-manager"]
        )
        assert any(str(charts_dir / "cert-manager-v1.20.2.tgz") in cmd for cmd in rendered_commands)
        assert any("crds.enabled=true" in cmd for cmd in rendered_commands)
        assert (
            "image.repository=registry.example.com/nv-config-manager/jetstack/cert-manager-controller"
            in cert_cmd
        )
        assert "image.tag=v1.20.2" in cert_cmd
        assert (
            "webhook.image.repository=registry.example.com/nv-config-manager/"
            "jetstack/cert-manager-webhook" in cert_cmd
        )
        assert (
            "cainjector.image.repository=registry.example.com/nv-config-manager/"
            "jetstack/cert-manager-cainjector" in cert_cmd
        )
        assert (
            "startupapicheck.image.repository=registry.example.com/nv-config-manager/"
            "jetstack/cert-manager-startupapicheck" in cert_cmd
        )
        assert (
            "acmesolver.image.repository=registry.example.com/nv-config-manager/"
            "jetstack/cert-manager-acmesolver" in cert_cmd
        )

        cnpg_cmd = next(
            cmd for cmd in logged_commands if cmd[:4] == ["helm", "upgrade", "--install", "cnpg"]
        )
        assert any(
            str(charts_dir / "cloudnative-pg-0.28.0.tgz") in cmd for cmd in rendered_commands
        )
        assert (
            "image.repository=registry.example.com/nv-config-manager/cloudnative-pg/cloudnative-pg"
            in cnpg_cmd
        )
        assert "image.tag=1.29.0" in cnpg_cmd

        # KEDA comes with observability_enabled (it reconciles the ScaledObjects
        # values-observability.yaml turns on), so it has to resolve from the
        # bundle too -- and must not fall back to `helm repo add`, which has no
        # network to reach in an airgapped install.
        keda_cmd = next(
            cmd for cmd in logged_commands if cmd[:4] == ["helm", "upgrade", "--install", "keda"]
        )
        assert str(charts_dir / "keda-2.20.1.tgz") in keda_cmd
        assert "--version" not in keda_cmd
        assert not any(cmd[:3] == ["helm", "repo", "add"] for cmd in run_commands)
        # All three KEDA images must come from the private registry. The chart
        # composes registry + repository, so the registry has to be blanked too or
        # the rewritten repository would end up appended to ghcr.io.
        for value_prefix, repository in (
            ("image.keda", "kedacore/keda"),
            ("image.metricsApiServer", "kedacore/keda-metrics-apiserver"),
            ("image.webhooks", "kedacore/keda-admission-webhooks"),
        ):
            assert f"{value_prefix}.registry=" in keda_cmd
            assert (
                f"{value_prefix}.repository=registry.example.com/nv-config-manager/{repository}"
                in keda_cmd
            )
            assert f"{value_prefix}.tag=2.20.1" in keda_cmd

        prom_crds_cmd = next(
            cmd
            for cmd in logged_commands
            if cmd[:4] == ["helm", "upgrade", "--install", "nv-config-manager-prom-crds"]
        )
        assert str(charts_dir / "prometheus-operator-crds-28.0.1.tgz") in prom_crds_cmd
        assert run_commands == [
            ["helm", "show", "crds", str(charts_dir / "gateway-helm-v1.6.5.tgz")]
        ]
        assert not any("github.com/cert-manager" in cmd for cmd in rendered_commands)


class TestGatewayPatching:
    def test_kgateway_skips_envoy_host_port_patch(self):
        config = _make_config()
        config.infrastructure.gateway = GatewayType.KGATEWAY
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)

        deployer._patch_gateway()

        statuses = dict(callback.step_updates)
        assert statuses["patch-gateway"] == StepStatus.SKIPPED
        assert "GatewayParameters" in deployer._get_step("patch-gateway").output[0]


class TestDeployOptions:
    def test_defaults(self):
        opts = DeployOptions()
        assert opts.chart_dir == "deploy/helm"
        assert opts.build_images is False
        assert opts.load_kind is False
        assert opts.helm_timeout == "15m"
        assert opts.helm_debug is False
        assert opts.watch_pods is False
        assert opts.dry_run is False
        assert opts.populate_vault is True

    def test_custom_options(self):
        opts = DeployOptions(
            build_images=True,
            load_kind=True,
            kind_cluster="test-cluster",
            helm_debug=True,
            watch_pods=True,
            dry_run=True,
            populate_vault=False,
        )
        assert opts.build_images is True
        assert opts.kind_cluster == "test-cluster"
        assert opts.helm_debug is True
        assert opts.watch_pods is True
        assert opts.populate_vault is False


def test_vault_population_can_use_preprovisioned_eso_paths() -> None:
    config = _make_config()
    config.secrets = SecretsConfig(method=SecretsMethod.ESO)
    callback = RecordingCallback()
    deployer = Deployer(config, DeployOptions(populate_vault=False), callback)

    deployer._populate_vault()

    step = deployer._get_step("populate-vault")
    assert step.status == StepStatus.SKIPPED
    assert step.output == ["Vault population disabled; using pre-provisioned ESO paths"]


class TestImageBuilds:
    def test_parallel_build_limit_defaults_and_env_override(self, monkeypatch):
        monkeypatch.delenv("NVCM_DOCKER_BUILD_PARALLELISM", raising=False)
        assert _parallel_build_limit(6) >= 1
        assert _parallel_build_limit(6) <= 4

        monkeypatch.setenv("NVCM_DOCKER_BUILD_PARALLELISM", "2")
        assert _parallel_build_limit(6) == 2

        monkeypatch.setenv("NVCM_DOCKER_BUILD_PARALLELISM", "99")
        assert _parallel_build_limit(6) == 6

        monkeypatch.setenv("NVCM_DOCKER_BUILD_PARALLELISM", "not-an-int")
        assert _parallel_build_limit(6) >= 1

    def test_run_logged_parallel_prefixes_logs_and_reports_progress(self):
        step = DeployStep("build-images", "Build local images")
        callback = RecordingCallback()
        commands = [
            _ParallelCommand(
                "one",
                [
                    sys.executable,
                    "-c",
                    (
                        "import time; "
                        "print('one start', flush=True); "
                        "time.sleep(0.4); "
                        "print('one done', flush=True)"
                    ),
                ],
                timeout=5,
            ),
            _ParallelCommand(
                "two",
                [
                    sys.executable,
                    "-c",
                    (
                        "import time; "
                        "print('two start', flush=True); "
                        "time.sleep(0.4); "
                        "print('two done', flush=True)"
                    ),
                ],
                timeout=5,
            ),
        ]

        _run_logged_parallel(commands, step, callback, max_parallel=2, progress_interval=0.05)

        one_start = callback.logs.index("[one] one start")
        two_start = callback.logs.index("[two] two start")
        one_done = callback.logs.index("[one] one done")

        assert one_start < one_done
        assert two_start < one_done
        assert any(
            "[one] running" in line and "latest: one start" in line for line in callback.logs
        )
        assert any(line.startswith("[one] completed in ") for line in callback.logs)
        assert any(line.startswith("[two] completed in ") for line in callback.logs)

    def test_build_images_runs_parallel_builds_and_tags(self, monkeypatch):
        """Build and tag all project images, including the refreshed OIDC proxy."""
        parallel_calls: list[tuple[list[_ParallelCommand], int]] = []
        run_commands: list[list[str]] = []

        def fake_run_logged_parallel(commands, step, callback, *, max_parallel, **kwargs):
            parallel_calls.append((commands, max_parallel))
            for command in commands:
                callback.on_log(f"[{command.label}] completed in 0s")

        def fake_digest(image: str) -> str:
            return f"sha-{image.removeprefix('nv-config-manager-')[:8]}"

        def fake_run(cmd, **kwargs):
            run_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setenv("NVCM_DOCKER_BUILD_PARALLELISM", "2")
        monkeypatch.delenv("BUILDX_BUILDER", raising=False)
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_parallel",
            fake_run_logged_parallel,
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._get_image_digest_tag",
            fake_digest,
        )
        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)

        deployer = Deployer(
            _make_config(),
            DeployOptions(build_images=True),
            RecordingCallback(),
        )
        deployer._build_images()

        commands, max_parallel = parallel_calls[0]
        assert max_parallel == 2
        assert len(commands) == 10
        assert all(
            command.cmd[:4] == ["docker", "build", "--provenance=false", "--progress=plain"]
            for command in commands
        )
        assert all("--load" not in command.cmd for command in commands)
        assert all(command.timeout == 900 for command in commands)
        assert all(command.env and command.env["DOCKER_BUILDKIT"] == "1" for command in commands)
        assert len(run_commands) == 10
        assert all(cmd[:2] == ["docker", "tag"] for cmd in run_commands)
        assert deployer._local_image_tags["nv-config-manager-ui"].startswith("sha-")
        targets = {
            command.label: command.cmd[command.cmd.index("--target") + 1]
            for command in commands
            if "--target" in command.cmd
        }
        assert targets == {
            "nv-config-manager-temporal": "server",
            "nv-config-manager-temporal-bootstrap": "bootstrap",
            "nv-config-manager-temporal-ui": "ui",
        }

    def test_build_images_loads_buildx_container_outputs(self, monkeypatch):
        """Load Buildx container outputs before applying local image tags."""
        parallel_calls: list[list[_ParallelCommand]] = []

        def fake_run_logged_parallel(commands, step, callback, *, max_parallel, **kwargs):
            parallel_calls.append(commands)
            for command in commands:
                callback.on_log(f"[{command.label}] completed in 0s")

        monkeypatch.setenv("BUILDX_BUILDER", "ci-builder")
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_parallel",
            fake_run_logged_parallel,
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._get_image_digest_tag",
            lambda image: "",
        )

        deployer = Deployer(
            _make_config(),
            DeployOptions(build_images=True),
            RecordingCallback(),
        )
        deployer._build_images()

        commands = parallel_calls[0]
        assert len(commands) == 10
        assert all("--load" in command.cmd for command in commands)
        assert all(command.cmd[:3] == ["docker", "buildx", "build"] for command in commands)
        assert all(
            command.env and command.env["BUILDX_BUILDER"] == "ci-builder" for command in commands
        )

    def test_build_images_forwards_numpy_source_build_args_to_service_image(self, monkeypatch):
        parallel_calls: list[list[_ParallelCommand]] = []

        def fake_run_logged_parallel(commands, step, callback, *, max_parallel, **kwargs):
            parallel_calls.append(commands)
            for command in commands:
                callback.on_log(f"[{command.label}] completed in 0s")

        monkeypatch.setenv("NVCM_NUMPY_FROM_SOURCE", "true")
        monkeypatch.setenv("NVCM_NUMPY_CPU_BASELINE", "min")
        monkeypatch.setenv("NVCM_NUMPY_CPU_DISPATCH", "max")
        monkeypatch.setenv("NVCM_NUMPY_ALLOW_NOBLAS", "true")
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_parallel",
            fake_run_logged_parallel,
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._get_image_digest_tag",
            lambda image: "",
        )

        deployer = Deployer(
            _make_config(),
            DeployOptions(build_images=True),
            RecordingCallback(),
        )
        deployer._build_images()

        commands = parallel_calls[0]
        service_cmd = next(
            command.cmd for command in commands if command.label == "nv-config-manager"
        )
        nautobot_cmd = next(
            command.cmd for command in commands if command.label == "nv-config-manager-nautobot"
        )
        assert "--build-arg" in service_cmd
        assert "NVCM_NUMPY_FROM_SOURCE=true" in service_cmd
        assert "NVCM_NUMPY_CPU_BASELINE=min" in service_cmd
        assert "NVCM_NUMPY_CPU_DISPATCH=max" in service_cmd
        assert "NVCM_NUMPY_ALLOW_NOBLAS=true" in service_cmd
        assert "NVCM_NUMPY_FROM_SOURCE=true" not in nautobot_cmd


class TestKindImageLoading:
    def test_external_dcim_excludes_nautobot_from_local_images(self):
        """Omit Nautobot images when an external DCIM provider is selected."""
        config = _make_config()
        config.services.nautobot = False
        config.dcim = DCIMConfig(provider="synthetic", server="https://synthetic.example")
        deployer = Deployer(config, DeployOptions(), RecordingCallback())

        image_names = {build[0] for build in deployer._local_image_builds()}

        assert "nv-config-manager-nautobot" not in image_names
        assert len(image_names) == 9

    def test_external_dcim_does_not_load_nautobot_image(self, monkeypatch):
        """Load only the local images needed by the selected DCIM provider."""
        logged_commands: list[list[str]] = []
        config = _make_config()
        config.services.nautobot = False
        config.dcim = DCIMConfig(provider="synthetic", server="https://synthetic.example")
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged",
            lambda cmd, *_args, **_kwargs: logged_commands.append(cmd),
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._docker_server_platform",
            lambda: "linux/amd64",
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._kind_preload_images", lambda _config: []
        )
        deployer = Deployer(
            config,
            DeployOptions(load_kind=True, kind_cluster="test-cluster"),
            RecordingCallback(),
        )

        deployer._load_kind()

        loaded_images = {
            command[3]
            for command in logged_commands
            if command[:3] == ["kind", "load", "docker-image"]
        }
        assert "nv-config-manager-nautobot:local" not in loaded_images
        assert len(loaded_images) == 9

    def test_kind_preload_images_include_defaults_config_and_env(self, monkeypatch):
        """Combine default, configured, and environment-supplied Kind preload images."""
        config = _make_config()
        config.images.kind_preload_images = [
            "docker.io/library/redis:7-alpine",
            "docker.io/library/busybox:1.36",
        ]
        monkeypatch.setenv(
            "NVCM_KIND_PRELOAD_IMAGES",
            "docker.io/library/nats:2.14.9-alpine,docker.io/library/redis:7-alpine",
        )

        assert _kind_preload_images(config) == [
            "docker.io/library/busybox:1.36",
            "docker.io/library/redis:7-alpine",
            "docker.io/library/nats:2.14.9-alpine",
        ]

    def test_load_kind_tags_arch_specific_loader_image_as_canonical(self, monkeypatch):
        """Load the host-architecture helper under its canonical image tag."""
        run_commands: list[list[str]] = []
        logged_commands: list[list[str]] = []
        pipe_commands: list[tuple[list[str], list[str]]] = []

        def fake_run(cmd, **kwargs):
            run_commands.append(cmd)
            if cmd[:3] == ["docker", "version", "--format"]:
                return MagicMock(returncode=0, stdout="linux/amd64\n", stderr="")
            if cmd[:4] == ["docker", "image", "inspect", "--format"]:
                return MagicMock(returncode=0, stdout="sha256:busyboxid\n", stderr="")
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged_pipe(source_cmd, sink_cmd, step, callback, **kwargs):
            pipe_commands.append((source_cmd, sink_cmd))
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.delenv("CI", raising=False)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_pipe",
            fake_run_logged_pipe,
        )

        deployer = Deployer(
            _make_config(),
            DeployOptions(load_kind=True, kind_cluster="test-cluster"),
            RecordingCallback(),
        )
        deployer._load_kind()

        assert {
            command[3]
            for command in logged_commands
            if command[:3] == ["kind", "load", "docker-image"]
        } == {
            "nv-config-manager-nautobot:local",
            "nv-config-manager-nats-ready:local",
            "nv-config-manager:local",
            "nv-config-manager-ui:local",
            "nv-config-manager-kea:local",
            "nv-config-manager-kea-admin:local",
            "nv-config-manager-temporal:local",
            "nv-config-manager-temporal-bootstrap:local",
            "nv-config-manager-temporal-ui:local",
            "nv-config-manager-oidc-proxy:local",
        }
        assert [
            "docker",
            "version",
            "--format",
            "{{.Server.Os}}/{{.Server.Arch}}",
        ] in run_commands
        assert ["docker", "system", "prune", "-af"] not in logged_commands
        assert [
            "docker",
            "pull",
            "--platform",
            "linux/amd64",
            "docker.io/amd64/busybox:1.36",
        ] in logged_commands
        assert [
            "docker",
            "tag",
            "sha256:busyboxid",
            LOADER_POD_IMAGE,
        ] in logged_commands
        assert ["kind", "get", "nodes", "--name", "test-cluster"] in run_commands
        assert (
            ["docker", "save", "--platform", "linux/amd64", LOADER_POD_IMAGE],
            [
                "docker",
                "exec",
                "--privileged",
                "-i",
                "test-cluster-control-plane",
                "ctr",
                "--namespace=k8s.io",
                "images",
                "import",
                "--platform",
                "linux/amd64",
                "--snapshotter=overlayfs",
                "-",
            ],
        ) in pipe_commands

    def test_load_kind_loads_configured_preload_images(self, monkeypatch):
        run_commands: list[list[str]] = []
        logged_commands: list[list[str]] = []
        pipe_commands: list[tuple[list[str], list[str]]] = []

        def fake_run(cmd, **kwargs):
            run_commands.append(cmd)
            if cmd[:3] == ["docker", "version", "--format"]:
                return MagicMock(returncode=0, stdout="linux/amd64\n", stderr="")
            if cmd[:4] == ["docker", "image", "inspect", "--format"]:
                return MagicMock(returncode=0, stdout="sha256:redisid\n", stderr="")
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged_pipe(source_cmd, sink_cmd, step, callback, **kwargs):
            pipe_commands.append((source_cmd, sink_cmd))
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.delenv("NVCM_KIND_PRELOAD_IMAGES", raising=False)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)
        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_pipe",
            fake_run_logged_pipe,
        )

        monkeypatch.setenv("CI", "true")
        config = _make_config()
        config.images.kind_preload_images = ["docker.io/library/redis:7-alpine"]
        deployer = Deployer(
            config,
            DeployOptions(load_kind=True, kind_cluster="test-cluster"),
            RecordingCallback(),
        )
        deployer._load_kind()

        assert ["docker", "system", "prune", "-af"] in logged_commands
        assert [
            "docker",
            "pull",
            "--platform",
            "linux/amd64",
            "docker.io/library/redis:7-alpine",
        ] in logged_commands
        assert [
            "docker",
            "tag",
            "sha256:redisid",
            "docker.io/library/redis:7-alpine",
        ] in logged_commands
        assert (
            [
                "docker",
                "save",
                "--platform",
                "linux/amd64",
                "docker.io/library/redis:7-alpine",
            ],
            [
                "docker",
                "exec",
                "--privileged",
                "-i",
                "test-cluster-control-plane",
                "ctr",
                "--namespace=k8s.io",
                "images",
                "import",
                "--platform",
                "linux/amd64",
                "--snapshotter=overlayfs",
                "-",
            ],
        ) in pipe_commands


class TestHelmInstall:
    def test_kind_deploy_does_not_enable_helm_debug_without_flag(self, monkeypatch, tmp_path):
        logged_commands: list[list[str]] = []

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)

        config = _make_config()
        config.cluster.airgapped = True
        deployer = Deployer(
            config,
            DeployOptions(load_kind=True, chart_dir="deploy/helm"),
            RecordingCallback(),
        )
        deployer._values_file = tmp_path / "values-generated.yaml"
        deployer._values_file.write_text("global: {}\n")

        deployer._helm_install()

        helm_cmd = next(
            cmd for cmd in logged_commands if cmd[:3] == ["helm", "upgrade", "--install"]
        )
        assert "--debug" not in helm_cmd

    def test_helm_debug_can_be_enabled_without_kind(self, monkeypatch, tmp_path):
        logged_commands: list[list[str]] = []

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)

        config = _make_config()
        config.cluster.airgapped = True
        deployer = Deployer(
            config,
            DeployOptions(helm_debug=True, chart_dir="deploy/helm"),
            RecordingCallback(),
        )
        deployer._values_file = tmp_path / "values-generated.yaml"
        deployer._values_file.write_text("global: {}\n")

        deployer._helm_install()

        helm_cmd = next(
            cmd for cmd in logged_commands if cmd[:3] == ["helm", "upgrade", "--install"]
        )
        assert "--debug" in helm_cmd

    def test_helm_debug_stays_off_by_default(self, monkeypatch, tmp_path):
        logged_commands: list[list[str]] = []

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)

        config = _make_config()
        config.cluster.airgapped = True
        deployer = Deployer(config, DeployOptions(chart_dir="deploy/helm"), RecordingCallback())
        deployer._values_file = tmp_path / "values-generated.yaml"
        deployer._values_file.write_text("global: {}\n")

        deployer._helm_install()

        helm_cmd = next(
            cmd for cmd in logged_commands if cmd[:3] == ["helm", "upgrade", "--install"]
        )
        assert "--debug" not in helm_cmd

    def test_watch_pods_without_helm_debug_uses_plain_helm(self, monkeypatch, tmp_path):
        logged_commands: list[list[str]] = []
        watched_commands: list[tuple[list[str], str]] = []

        def fake_run_logged(cmd, step, callback, **kwargs):
            logged_commands.append(cmd)
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged_with_pod_summary(cmd, k8s, namespace, step, callback, **kwargs):
            watched_commands.append((cmd, namespace))
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_with_pod_summary",
            fake_run_logged_with_pod_summary,
        )

        config = _make_config()
        config.cluster.airgapped = True
        deployer = Deployer(
            config,
            DeployOptions(watch_pods=True, chart_dir="deploy/helm"),
            RecordingCallback(),
        )
        deployer._values_file = tmp_path / "values-generated.yaml"
        deployer._values_file.write_text("global: {}\n")

        deployer._helm_install()

        helm_cmd = next(
            cmd for cmd in logged_commands if cmd[:3] == ["helm", "upgrade", "--install"]
        )
        assert "--debug" not in helm_cmd
        assert watched_commands == []

    def test_helm_debug_summarizes_readiness_during_helm_install(self, monkeypatch, tmp_path):
        watched_commands: list[tuple[list[str], str]] = []

        def fake_run_logged(cmd, step, callback, **kwargs):
            return MagicMock(returncode=0, stdout="", stderr="")

        def fake_run_logged_with_pod_summary(cmd, k8s, namespace, step, callback, **kwargs):
            watched_commands.append((cmd, namespace))
            return MagicMock(returncode=0, stdout="", stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run_logged", fake_run_logged)
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run_logged_with_pod_summary",
            fake_run_logged_with_pod_summary,
        )

        config = _make_config()
        config.cluster.airgapped = True
        deployer = Deployer(
            config,
            DeployOptions(helm_debug=True, watch_pods=True, chart_dir="deploy/helm"),
            RecordingCallback(),
        )
        deployer._values_file = tmp_path / "values-generated.yaml"
        deployer._values_file.write_text("global: {}\n")

        deployer._helm_install()

        helm_cmd, namespace = watched_commands[0]
        assert helm_cmd[:3] == ["helm", "upgrade", "--install"]
        assert "--debug" in helm_cmd
        assert namespace == "nv-config-manager"

    def test_unready_pod_summary_includes_waiting_reasons(self):
        waiting_state = SimpleNamespace(
            waiting=SimpleNamespace(reason="ImagePullBackOff", message="pull access denied"),
            running=None,
            terminated=None,
        )
        running_state = SimpleNamespace(waiting=None, running=object(), terminated=None)
        pod = SimpleNamespace(
            metadata=SimpleNamespace(name="api-123"),
            status=SimpleNamespace(
                phase="Pending",
                reason=None,
                message=None,
                conditions=[
                    SimpleNamespace(type="Ready", status="False", reason=None, message=None),
                    SimpleNamespace(
                        type="PodScheduled",
                        status="False",
                        reason="Unschedulable",
                        message="0/1 nodes are available",
                    ),
                ],
                init_container_statuses=[],
                container_statuses=[
                    SimpleNamespace(
                        name="api",
                        ready=False,
                        restart_count=2,
                        state=waiting_state,
                    ),
                    SimpleNamespace(
                        name="sidecar",
                        ready=False,
                        restart_count=0,
                        state=running_state,
                    ),
                ],
            ),
        )
        k8s = SimpleNamespace(
            v1=SimpleNamespace(list_namespaced_pod=lambda namespace: SimpleNamespace(items=[pod]))
        )

        lines = _unready_pod_summary_lines(k8s, "nv-config-manager")

        assert lines[0] == "1 pod(s) not ready"
        assert "api-123 ready=0/2 phase=Pending restarts=2" in lines[1]
        assert "PodScheduled=False (Unschedulable)" in lines[1]
        assert "container api: ImagePullBackOff (pull access denied)" in lines[1]

    def test_poll_pod_summary_skips_emit_when_stop_event_set_during_list(self):
        # list_namespaced_pod() can block for seconds; if shutdown sets
        # stop_event while it's in-flight, the poller must not emit one final
        # batch after _run_logged_with_pod_summary() has already returned.
        stop_event = threading.Event()

        pod = SimpleNamespace(
            metadata=SimpleNamespace(name="api-1"),
            status=SimpleNamespace(
                phase="Pending",
                reason=None,
                message=None,
                conditions=[
                    SimpleNamespace(type="Ready", status="False", reason=None, message=None),
                ],
                init_container_statuses=[],
                container_statuses=[],
            ),
        )

        def slow_list(namespace):
            stop_event.set()
            return SimpleNamespace(items=[pod])

        k8s = SimpleNamespace(v1=SimpleNamespace(list_namespaced_pod=slow_list))
        step = DeployStep(id="test", label="test")
        callback = RecordingCallback()

        _poll_pod_summary(
            k8s,
            "ns",
            step,
            callback,
            stop_event,
            interval=0.01,
            heartbeat_interval=60.0,
        )

        assert not any(msg.startswith("[pods]") for msg in step.output)
        assert not any(msg.startswith("[pods]") for msg in callback.logs)


def _write_archive(path: Path, files: dict[str, str]) -> Path:
    """Write a gzip-compressed tar archive with the given member names and text."""
    with tarfile.open(path, "w:gz") as archive:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
    return path


class TestContentHashing:
    @pytest.mark.parametrize("hash_directory", [False, True])
    def test_hash_ignores_wall_clock(self, tmp_path: Path, hash_directory: bool):
        """Unchanged files hash identically across clock ticks for either input type."""
        job_dir = tmp_path / "my_job"
        job_dir.mkdir()
        (job_dir / "main.py").write_text("print('hello')")
        archive = _write_archive(tmp_path / "my_job.tar.gz", {"my_job/main.py": "print('hello')"})
        source = job_dir if hash_directory else archive

        with patch("time.time", return_value=1_700_000_000):
            h1 = _hash_content_dir([source])
        with patch("time.time", return_value=1_700_000_002):
            h2 = _hash_content_dir([source])

        assert h1 == h2, "Wall-clock time should not affect the content hash"

    def test_deterministic_hash(self):
        with tempfile.TemporaryDirectory() as d:
            job_dir = Path(d) / "my_job"
            job_dir.mkdir()
            (job_dir / "main.py").write_text("print('hello')")
            (job_dir / "util.py").write_text("x = 1")

            h1 = _hash_content_dir([job_dir])
            h2 = _hash_content_dir([job_dir])
            assert h1 == h2, "Same content should produce the same hash"

    def test_different_content_different_hash(self):
        with tempfile.TemporaryDirectory() as d:
            job_dir = Path(d) / "my_job"
            job_dir.mkdir()
            (job_dir / "main.py").write_text("print('v1')")

            h1 = _hash_content_dir([job_dir])
            (job_dir / "main.py").write_text("print('v2')")
            h2 = _hash_content_dir([job_dir])
            assert h1 != h2, "Changed content should produce a different hash"

    def test_ignores_patterns(self):
        with tempfile.TemporaryDirectory() as d:
            job_dir = Path(d) / "my_job"
            job_dir.mkdir()
            (job_dir / "main.py").write_text("print('hello')")

            h1 = _hash_content_dir([job_dir])
            pycache = job_dir / "__pycache__"
            pycache.mkdir()
            (pycache / "main.cpython-313.pyc").write_bytes(b"\x00\x01\x02")
            h2 = _hash_content_dir([job_dir])
            assert h1 == h2, "Ignored files should not affect the hash"

    def test_empty_paths(self):
        h = _hash_content_dir([])
        assert isinstance(h, str) and len(h) == 64

    def test_missing_path_is_an_error(self):
        with pytest.raises(FileNotFoundError, match="/nonexistent/path"):
            _hash_content_dir([Path("/nonexistent/path")])

    def test_directory_hash_format_is_stable(self, tmp_path: Path):
        """Existing PVC annotations must keep matching unchanged directory sources."""
        files = {
            "a_job/__init__.py": "",
            "a_job/nested/util.py": "x = 1",
            "b_job/main.py": "print('hello')",
        }
        for name, text in files.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        (tmp_path / "a_job" / "ignored.pyc").write_bytes(b"\x00")

        # The published format: a gzip-compressed tar of the files, ordered by source path.
        buf = io.BytesIO()
        with (
            gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=1, mtime=0) as compressed,
            tarfile.open(fileobj=compressed, mode="w") as archive,
        ):
            for name, text in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(text)
                archive.addfile(info, io.BytesIO(text.encode()))
        expected = hashlib.sha256(buf.getvalue()).hexdigest()

        assert _hash_content_dir([tmp_path / "b_job", tmp_path / "a_job"]) == expected

    def test_archive_hash_matches_the_same_directory(self, tmp_path: Path):
        """The hash describes staged files, not the bytes of the archive."""
        job_dir = tmp_path / "my_job"
        job_dir.mkdir()
        (job_dir / "main.py").write_text("print('hello')")
        archive = _write_archive(
            tmp_path / "release.tgz",
            {
                "._my_job": "macOS metadata",
                "my_job/._main.py": "macOS metadata",
                "my_job/main.py": "print('hello')",
                "my_job/__pycache__/main.pyc": "ignored",
            },
        )

        assert _hash_content_dir([archive]) == _hash_content_dir([job_dir])

    def test_reordering_overlapping_archives_changes_the_hash(self, tmp_path: Path):
        """The last archive wins on overlap, so the order is part of the content."""
        first = _write_archive(tmp_path / "a.tgz", {"my_job/main.py": "VERSION = 1"})
        second = _write_archive(tmp_path / "b.tgz", {"my_job/main.py": "VERSION = 2"})

        assert _hash_content_dir([first, second]) != _hash_content_dir([second, first])


class TestRerunState:
    def test_defaults(self):
        state = _RerunState()
        assert state.is_rerun is False
        assert state.jobs_changed is True
        assert state.templates_changed is True

    def test_deployer_has_rerun_state(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        assert deployer._rerun.is_rerun is False
        assert deployer._rerun.jobs_changed is True


@pytest.mark.parametrize(
    "returncode,stderr,expected",
    [
        (0, "", True),
        (1, "Error: release: not found\n", False),
        (1, "WARNING: kubeconfig is group-readable\nError: release: not found\n", False),
        (1, "Error: Kubernetes cluster unreachable: context deadline exceeded", None),
        (1, "Error: secrets is forbidden", None),
        (1, "Error: namespace not found", None),
    ],
)
def test_detect_existing_state_requires_a_definitive_helm_result(
    returncode: int, stderr: str, expected: bool | None
) -> None:
    """Proceed only when Helm determines whether the release exists."""
    config = _make_config()
    deployer = Deployer(config, DeployOptions(), RecordingCallback())
    deployer._k8s = _mock_k8s()
    with patch(
        "nv_config_manager_installer.deployer._run",
        return_value=SimpleNamespace(returncode=returncode, stdout="", stderr=stderr),
    ):
        if expected is None:
            with pytest.raises(RuntimeError, match="Cannot determine whether Helm release"):
                deployer._detect_existing_state()
        else:
            deployer._detect_existing_state()
            assert deployer._rerun.is_rerun is expected


class TestConditionalRestart:
    """Verify _restart_nautobot and _restart_render_service skip logic."""

    def _make_deployer(self, *, jobs=True, templates=False) -> tuple:
        content_kwargs: dict = {}
        if jobs:
            content_kwargs["jobs"] = [JobPath(path="/fake/jobs")]
        if templates:
            content_kwargs["template_plugins"] = [TemplatePath(path="/fake/tpls")]
        config = _make_config()
        config = NVConfigManagerInstallConfig(
            cluster=config.cluster,
            secrets=config.secrets,
            sites=config.sites,
            content=ContentConfig(**content_kwargs),
        )
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        deployer._k8s = _mock_k8s()
        return deployer, cb

    def test_skip_restart_nautobot_on_fresh_install(self):
        deployer, cb = self._make_deployer(jobs=True)
        deployer._rerun = _RerunState(is_rerun=False, jobs_changed=True)
        deployer._restart_nautobot()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-nautobot") == StepStatus.SKIPPED

    def test_skip_restart_nautobot_when_jobs_unchanged(self):
        deployer, cb = self._make_deployer(jobs=True)
        deployer._rerun = _RerunState(is_rerun=True, jobs_changed=False)
        deployer._restart_nautobot()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-nautobot") == StepStatus.SKIPPED

    @patch("nv_config_manager_installer.deployer._run_logged")
    def test_restart_nautobot_on_rerun_with_changed_jobs(self, mock_run_logged):
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")
        deployer, cb = self._make_deployer(jobs=True)
        deployer._rerun = _RerunState(is_rerun=True, jobs_changed=True)
        deployer._k8s.list_deployment_names.side_effect = [
            ["nv-config-manager-nautobot"],
            ["nv-config-manager-nautobot-celery", "nv-config-manager-nautobot-celery-beat"],
        ]
        deployer._restart_nautobot()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-nautobot") == StepStatus.SUCCESS
        deployer._k8s.restart_deployment_for_rollout.assert_called()

    def test_skip_restart_render_on_fresh_install(self):
        deployer, cb = self._make_deployer(templates=True)
        deployer._rerun = _RerunState(is_rerun=False, templates_changed=True)
        deployer._restart_render_service()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-render") == StepStatus.SKIPPED

    def test_skip_restart_render_when_templates_unchanged(self):
        deployer, cb = self._make_deployer(templates=True)
        deployer._rerun = _RerunState(is_rerun=True, templates_changed=False)
        deployer._restart_render_service()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-render") == StepStatus.SKIPPED

    @patch("nv_config_manager_installer.deployer._run_logged")
    def test_restart_render_on_rerun_with_changed_templates(self, mock_run_logged):
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")
        deployer, cb = self._make_deployer(templates=True)
        deployer._rerun = _RerunState(is_rerun=True, templates_changed=True)
        deployer._k8s.list_deployment_names.return_value = [
            "nv-config-manager-render-api",
            "nv-config-manager-render-consumer-nautobot",
        ]
        deployer._restart_render_service()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-render") == StepStatus.SUCCESS
        assert deployer._k8s.restart_deployment_for_rollout.call_count == 2

    def test_skip_restart_render_when_no_template_plugins(self):
        deployer, cb = self._make_deployer(templates=False)
        deployer._rerun = _RerunState(is_rerun=True, templates_changed=True)
        deployer._restart_render_service()
        statuses = dict(cb.step_updates)
        assert statuses.get("restart-render") == StepStatus.SKIPPED


class TestContentRolloutRetry:
    """Keep the PVC annotations across independent installer invocations."""

    @pytest.fixture(autouse=True)
    def _setup(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.source = tmp_path / "plugins"
        self.source.mkdir()
        (self.source / "plugin.py").write_text("VERSION = 1")
        self.config = _make_config()
        self.k8s = _mock_k8s()
        self.k8s.ensure_pvc.return_value = False
        self.k8s.list_deployment_names.side_effect = self._list_default_deployments
        self.hashes: dict[str, str] = {}
        self.k8s.get_pvc_annotation.side_effect = lambda pvc, ns, key: self.hashes.get(pvc, "")
        self.k8s.annotate_pvc.side_effect = self._annotate
        self.helm_status = SimpleNamespace(returncode=0, stderr="")
        self.helm = MagicMock()
        self.post_deploy = MagicMock()
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run",
            MagicMock(return_value=self.helm_status),
        )
        for method in (
            "_check_prerequisites",
            "_build_images",
            "_load_kind",
            "_install_crds",
            "_create_namespace",
            "_create_secrets",
            "_populate_vault",
            "_setup_ztp_pvc",
            "_generate_values",
            "_patch_gateway",
            "_refresh_caches",
            "_run_integration_tests",
            "_collect_endpoints",
        ):
            monkeypatch.setattr(Deployer, method, MagicMock())
        monkeypatch.setattr(Deployer, "_helm_install", self.helm)
        monkeypatch.setattr(Deployer, "_run_post_deploy_jobs", self.post_deploy)

    def _list_default_deployments(self, namespace: str, label_selector: str) -> list[str]:
        prefix = "app.kubernetes.io/instance=nv-config-manager,app.kubernetes.io/component"
        return {
            f"{prefix}=nautobot": ["nv-config-manager-nautobot"],
            f"{prefix} in (celery,celery-beat)": [
                "nv-config-manager-nautobot-celery",
                "nv-config-manager-nautobot-celery-beat",
            ],
            f"{prefix}=render-service": ["nv-config-manager-render-api"],
        }.get(label_selector, [])

    def _annotate(self, pvc: str, namespace: str, key: str, value: str) -> None:
        self.hashes[pvc] = value

    def _deploy(self, kind: str) -> bool:
        self.config.content = ContentConfig(
            jobs=[JobPath(path=str(self.source))] if kind in ("jobs", "both") else [],
            template_plugins=[TemplatePath(path=str(self.source))]
            if kind in ("templates", "both")
            else [],
        )
        deployer = Deployer(self.config, DeployOptions(), RecordingCallback())
        deployer._k8s = self.k8s
        return deployer.run()

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    @pytest.mark.parametrize("failure", ["helm", "restart", "timeout"])
    def test_failed_update_retries_the_same_source(self, kind: str, failure: str) -> None:
        if failure == "helm":
            self.helm.side_effect = RuntimeError("upgrade failed")
        elif failure == "restart":
            self.k8s.restart_deployment_for_rollout.side_effect = RuntimeError("restart failed")
        else:
            self.k8s.wait_for_rollout.side_effect = TimeoutError("rollout timed out")

        assert not self._deploy(kind)
        self.post_deploy.assert_not_called()
        assert not any(self.hashes.values())

        self.helm.side_effect = None
        self.k8s.restart_deployment_for_rollout.side_effect = None
        self.k8s.wait_for_rollout.side_effect = None
        self.k8s.reset_mock()
        assert self._deploy(kind)
        assert self.k8s.wait_for_rollout.called
        assert len(next(iter(self.hashes.values()))) == 64
        self.k8s.reset_mock()
        assert self._deploy(kind)
        self.k8s.copy_to_pod.assert_not_called()
        self.k8s.restart_deployment_for_rollout.assert_not_called()

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_rollback_after_interrupted_extraction_cannot_skip_old_source(self, kind: str) -> None:
        assert self._deploy(kind)
        previous = self.hashes.copy()
        (self.source / "plugin.py").write_text("VERSION = 2")
        self.k8s.exec_command.side_effect = RuntimeError("interrupted extraction")
        assert not self._deploy(kind)

        (self.source / "plugin.py").write_text("VERSION = 1")
        self.k8s.exec_command.side_effect = None
        self.k8s.reset_mock()
        assert self._deploy(kind)
        self.k8s.copy_to_pod.assert_called_once()
        assert self.k8s.wait_for_rollout.called
        assert self.hashes == previous

    def test_jobs_are_committed_independently_of_render_rollout(self) -> None:
        self.k8s.wait_for_rollout.side_effect = [None, None, None, TimeoutError("render")]
        assert not self._deploy("both")
        assert len(self.hashes["nautobot-custom-jobs"]) == 64
        assert not self.hashes.get("render-service-template-plugins")

    def test_disabled_render_does_not_restart_leftover_consumers(self) -> None:
        self.config.services.render = False
        assert self._deploy("templates")
        self.k8s.list_deployment_names.assert_not_called()
        self.k8s.restart_deployment_for_rollout.assert_not_called()

    def test_custom_release_restarts_render_and_publishes_hash(self) -> None:
        self.config.cluster.release_name = "lab"
        deployments = [
            "lab-nv-config-manager-render-api",
            "lab-nv-config-manager-render-consumer-nautobot",
        ]

        def list_deployments(namespace: str, label_selector: str) -> list[str]:
            assert namespace == self.config.cluster.namespace
            if (
                label_selector
                == "app.kubernetes.io/instance=lab,app.kubernetes.io/component=render-service"
            ):
                return deployments
            return []

        self.k8s.list_deployment_names.side_effect = list_deployments
        targets = {
            name: RolloutTarget(f"uid-{index}", index + 7) for index, name in enumerate(deployments)
        }

        def restart(name: str, namespace: str) -> RolloutTarget:
            assert namespace == self.config.cluster.namespace
            return targets[name]

        self.k8s.restart_deployment_for_rollout.side_effect = restart

        assert self._deploy("templates")
        assert [
            call.args[0] for call in self.k8s.restart_deployment_for_rollout.call_args_list
        ] == deployments
        assert [
            (call.args[0], call.args[1], call.kwargs.get("target"))
            for call in self.k8s.wait_for_rollout.call_args_list
        ] == [(name, self.config.cluster.namespace, targets[name]) for name in deployments]
        assert len(self.hashes["render-service-template-plugins"]) == 64

    def test_custom_nautobot_names_with_celery_beat_disabled(self) -> None:
        self.config.cluster.release_name = "lab"
        targets = {
            "custom-nvcm-nautobot": RolloutTarget("nautobot-uid", 3),
            "custom-nvcm-nautobot-celery": RolloutTarget("celery-uid", 5),
        }
        rollout_targets = list(targets)

        def list_deployments(namespace: str, label_selector: str) -> list[str]:
            assert namespace == self.config.cluster.namespace
            if (
                label_selector
                == "app.kubernetes.io/instance=lab,app.kubernetes.io/component=nautobot"
            ):
                return rollout_targets[:1]
            if (
                label_selector
                == "app.kubernetes.io/instance=lab,app.kubernetes.io/component in (celery,celery-beat)"
            ):
                return rollout_targets[1:]
            return []

        self.k8s.list_deployment_names.side_effect = list_deployments

        def restart(name: str, namespace: str) -> RolloutTarget:
            assert namespace == self.config.cluster.namespace
            if name not in rollout_targets:
                raise RuntimeError(f"Deployment {name} was not rendered")
            return targets[name]

        self.k8s.restart_deployment_for_rollout.side_effect = restart
        assert self._deploy("jobs")
        assert [
            (call.args[0], call.args[1], call.kwargs.get("target"))
            for call in self.k8s.wait_for_rollout.call_args_list
        ] == [(name, self.config.cluster.namespace, target) for name, target in targets.items()]
        assert len(self.hashes["nautobot-custom-jobs"]) == 64

    def test_enabled_nautobot_with_no_server_is_not_marked_applied(self) -> None:
        self.k8s.list_deployment_names.side_effect = None
        self.k8s.list_deployment_names.return_value = []
        assert not self._deploy("jobs")
        self.k8s.restart_deployment_for_rollout.assert_not_called()
        assert not self.hashes.get("nautobot-custom-jobs")

    def test_enabled_render_with_no_consumers_is_not_marked_applied(self) -> None:
        self.k8s.list_deployment_names.side_effect = None
        self.k8s.list_deployment_names.return_value = []
        assert not self._deploy("templates")
        assert not any(self.hashes.values())

    def test_fresh_install_commits_both_hashes_only_after_helm(self) -> None:
        self.helm_status.returncode = 1
        self.helm_status.stderr = "Error: release: not found\n"

        def check_before_helm() -> None:
            assert not any(self.hashes.values())

        self.helm.side_effect = check_before_helm
        assert self._deploy("both")
        self.k8s.restart_deployment_for_rollout.assert_not_called()
        assert len(self.hashes) == 2
        assert all(len(digest) == 64 for digest in self.hashes.values())

    def test_recreated_claim_restarts_render_even_if_files_are_unchanged(self) -> None:
        assert self._deploy("templates")
        self.k8s.reset_mock()
        self.k8s.ensure_pvc.return_value = True
        assert self._deploy("templates")
        self.k8s.copy_to_pod.assert_called_once()
        self.k8s.wait_for_rollout.assert_called_once()

    def test_failed_invalidation_preserves_the_old_content(self) -> None:
        self.k8s.annotate_pvc.side_effect = RuntimeError("PVC patch failed")
        assert not self._deploy("jobs")
        self.k8s.exec_command.assert_not_called()
        self.k8s.restart_deployment_for_rollout.assert_not_called()

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_invalid_source_fails_before_changing_the_cluster(self, kind: str) -> None:
        self.source = self.source.parent / "missing"
        assert not self._deploy(kind)
        self.k8s.ensure_pvc.assert_not_called()
        self.k8s.annotate_pvc.assert_not_called()
        self.k8s.exec_command.assert_not_called()
        self.helm.assert_not_called()

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_archive_replaces_content_recorded_with_a_raw_file_hash(self, kind: str) -> None:
        """A hash of the archive's own bytes does not prove its files were uploaded."""
        self.source = _write_archive(
            self.source.parent / "plugin.tar.gz", {"plugin/plugin.py": "VERSION = 1"}
        )
        buf = io.BytesIO()
        with (
            gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=1, mtime=0) as compressed,
            tarfile.open(fileobj=compressed, mode="w") as archive,
        ):
            info = tarfile.TarInfo(self.source.name)
            info.size = self.source.stat().st_size
            with self.source.open("rb") as source:
                archive.addfile(info, source)
        pvc = {"jobs": "nautobot-custom-jobs", "templates": "render-service-template-plugins"}[kind]
        self.hashes[pvc] = hashlib.sha256(buf.getvalue()).hexdigest()

        assert self._deploy(kind)
        self.k8s.copy_to_pod.assert_called_once()
        self.k8s.reset_mock()
        assert self._deploy(kind)
        self.k8s.copy_to_pod.assert_not_called()

    def test_conflicting_template_sources_fail_before_jobs_are_replaced(self) -> None:
        """A path cannot be a file in one source and a directory in another."""
        archive = _write_archive(self.source.parent / "conflict.tgz", {self.source.name: "a file"})
        self.config.content = ContentConfig(
            jobs=[JobPath(path=str(self.source))],
            template_plugins=[TemplatePath(path=str(p)) for p in (self.source, archive)],
        )
        callback = RecordingCallback()
        deployer = Deployer(self.config, DeployOptions(), callback)
        deployer._k8s = self.k8s

        assert not deployer.run()
        assert any("both a file and a directory" in line for line in callback.logs)
        self.k8s.ensure_pvc.assert_not_called()
        self.k8s.annotate_pvc.assert_not_called()
        self.k8s.exec_command.assert_not_called()

    def test_template_archive_preflight_uses_the_upload_exclusions(self) -> None:
        """Excluded tests must not fail the preflight or make a rerun look changed."""
        self.source = self.source.parent / "plugin.tar.gz"
        with tarfile.open(self.source, "w:gz") as archive:
            for name in ("plugin/main.py", "plugin/tests/test_main.py"):
                archive.addfile(tarfile.TarInfo(name))
            link = tarfile.TarInfo("plugin/tests/fixture")
            link.type = tarfile.SYMTYPE
            link.linkname = "../main.py"
            archive.addfile(link)
        uploaded: list[str] = []

        def capture(tarball: str, *_args: object) -> None:
            with tarfile.open(tarball) as archive:
                uploaded.extend(m.name for m in archive.getmembers() if m.isfile())

        self.k8s.copy_to_pod.side_effect = capture

        assert self._deploy("templates")
        assert uploaded == ["plugin/main.py"]
        self.k8s.copy_to_pod.assert_called_once()
        self.k8s.reset_mock()
        assert self._deploy("templates")
        self.k8s.copy_to_pod.assert_not_called()
        self.k8s.restart_deployment_for_rollout.assert_not_called()


class TestPvcContentUpload:
    """Verify PVC content uploads replace prior extracted content."""

    def test_jobs_upload_clears_existing_content(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        job_dir = tmp_path / "mock_topology"
        job_dir.mkdir()
        (job_dir / "__init__.py").write_text("")
        monkeypatch.chdir(Path(__file__).resolve().parents[2])

        config = _make_config()
        config.content = ContentConfig(
            jobs=[JobPath(path=str(job_dir))],
        )
        deployer = Deployer(config, DeployOptions(), RecordingCallback())
        deployer._k8s = _mock_k8s()
        deployer._rerun = _RerunState(is_rerun=True, jobs_changed=True)
        uploaded_members: list[str] = []

        def capture_tarball(source: str, *_args: object) -> None:
            with tarfile.open(source) as archive:
                uploaded_members.extend(archive.getnames())

        deployer._k8s.copy_to_pod.side_effect = capture_tarball

        deployer._setup_jobs_pvc()

        assert "__init__.py" in uploaded_members
        assert "mock_topology/__init__.py" in uploaded_members
        assert not any(name.startswith("nv_config_manager_jobs/") for name in uploaded_members)
        exec_command = deployer._k8s.exec_command.call_args.args[2]
        assert "find . -mindepth 1 -maxdepth 1 -exec rm -rf {} \\;" in exec_command[2]
        assert "tar xzf /tmp/jobs.tar.gz" in exec_command[2]

    def test_template_plugin_upload_clears_existing_content(self, tmp_path: Path):
        plugin_dir = tmp_path / "network_templates"
        plugin_dir.mkdir()
        (plugin_dir / "pyproject.toml").write_text('[project]\nname = "network-templates"\n')

        config = _make_config()
        config.content = ContentConfig(
            template_plugins=[TemplatePath(path=str(plugin_dir))],
        )
        deployer = Deployer(config, DeployOptions(), RecordingCallback())
        deployer._k8s = _mock_k8s()
        deployer._rerun = _RerunState(is_rerun=True, templates_changed=True)

        deployer._setup_templates_pvc()

        exec_command = deployer._k8s.exec_command.call_args.args[2]
        assert "find . -mindepth 1 -maxdepth 1 -exec rm -rf {} \\;" in exec_command[2]
        assert "tar xzf /tmp/plugins.tar.gz" in exec_command[2]

    @staticmethod
    def _upload(kind: str, *sources: Path) -> tuple[dict[str, str], str | None, MagicMock]:
        """Run one upload; return the archived files, the content hash and the K8s mock."""
        config = _make_config()
        k8s = _mock_k8s()
        uploaded: dict[str, str] = {}

        def capture(source: str, *_args: object) -> None:
            with tarfile.open(source) as archive:
                for member in archive.getmembers():
                    if member.isfile():
                        uploaded[member.name] = archive.extractfile(member).read().decode()

        k8s.copy_to_pod.side_effect = capture
        if kind == "jobs":
            config.content = ContentConfig(jobs=[JobPath(path=str(p)) for p in sources])
        else:
            config.content = ContentConfig(
                template_plugins=[TemplatePath(path=str(p)) for p in sources]
            )
        deployer = Deployer(config, DeployOptions(), RecordingCallback())
        deployer._k8s = k8s
        setup = deployer._setup_jobs_pvc if kind == "jobs" else deployer._setup_templates_pvc
        try:
            digest = setup()
        except (OSError, ValueError):
            # A rejected source must leave the PVC exactly as it was.
            k8s.ensure_pvc.assert_not_called()
            k8s.annotate_pvc.assert_not_called()
            k8s.exec_command.assert_not_called()
            raise
        return uploaded, digest, k8s

    @pytest.mark.parametrize("suffix", [".tar.gz", ".tgz"])
    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_archive_source_is_uploaded(self, tmp_path: Path, kind: str, suffix: str) -> None:
        archive = _write_archive(
            tmp_path / f"content{suffix}",
            {
                "my_plugin/main.py": "VERSION = 1",
                "my_plugin/__pycache__/main.py": "ignored",
                "my_plugin/.git/config": "ignored",
            },
        )

        uploaded, digest, _ = self._upload(kind, archive)

        uploaded.pop("__init__.py", None)
        assert uploaded == {"my_plugin/main.py": "VERSION = 1"}
        assert digest and len(digest) == 64

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_archive_and_directory_sources_are_combined(self, tmp_path: Path, kind: str) -> None:
        directory = tmp_path / "from_directory"
        directory.mkdir()
        (directory / "main.py").write_text("directory")
        archive = _write_archive(tmp_path / "content.tgz", {"from_archive/main.py": "archive"})

        uploaded, _, _ = self._upload(kind, directory, archive)

        assert uploaded["from_directory/main.py"] == "directory"
        assert uploaded["from_archive/main.py"] == "archive"

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_read_only_directories_are_uploaded(self, tmp_path: Path, kind: str) -> None:
        """Overlapping sources need only read access; the last one wins."""
        sources = [tmp_path / name / "plugin" for name in ("base", "site")]
        for source in sources:
            source.mkdir(parents=True)
            (source / "main.py").write_text(source.parent.name)
            (source / f"{source.parent.name}.py").write_text("")
            source.chmod(0o555)
        try:
            uploaded, digest, _ = self._upload(kind, *sources)
        finally:
            for source in sources:
                source.chmod(0o755)

        uploaded.pop("__init__.py", None)
        assert uploaded == {"plugin/main.py": "site", "plugin/base.py": "", "plugin/site.py": ""}
        assert digest

    def test_archive_package_init_replaces_the_jobs_marker(self, tmp_path: Path) -> None:
        archive = _write_archive(tmp_path / "jobs.tgz", {"__init__.py": "from .a import A"})
        uploaded, _, _ = self._upload("jobs", archive)
        assert uploaded == {"__init__.py": "from .a import A"}

    @pytest.mark.parametrize("use_archive", [False, True])
    def test_directory_cannot_replace_the_jobs_marker(
        self, tmp_path: Path, use_archive: bool
    ) -> None:
        source = tmp_path / "__init__.py"
        source.mkdir()
        (source / "job.py").write_text("")
        if use_archive:
            source = _write_archive(tmp_path / "jobs.tgz", {"__init__.py/job.py": ""})
        with pytest.raises(ValueError, match="directory named __init__.py"):
            self._upload("jobs", source)

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_hash_describes_the_uploaded_files(self, tmp_path: Path, kind: str) -> None:
        """An edit made during the upload must not be recorded as applied."""
        source = tmp_path / "plugin"
        source.mkdir()
        (source / "main.py").write_text("VERSION = 1")
        _, before, _ = self._upload(kind, source)

        def edit_source(*_args: object, **_kwargs: object) -> None:
            (source / "main.py").write_text("VERSION = 2")

        config = _make_config()
        k8s = _mock_k8s()
        k8s.wait_for_pod_ready.side_effect = edit_source
        uploaded: list[bytes] = []

        def capture(tarball: str, *_args: object) -> None:
            with tarfile.open(tarball) as archive:
                uploaded.append(archive.extractfile("plugin/main.py").read())

        k8s.copy_to_pod.side_effect = capture
        config.content = (
            ContentConfig(jobs=[JobPath(path=str(source))])
            if kind == "jobs"
            else ContentConfig(template_plugins=[TemplatePath(path=str(source))])
        )
        deployer = Deployer(config, DeployOptions(), RecordingCallback())
        deployer._k8s = k8s
        setup = deployer._setup_jobs_pvc if kind == "jobs" else deployer._setup_templates_pvc

        assert setup() == before
        assert (source / "main.py").read_text() == "VERSION = 2"
        assert uploaded == [b"VERSION = 1"]

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_missing_source_is_rejected(self, tmp_path: Path, kind: str) -> None:
        with pytest.raises(FileNotFoundError, match="does not exist"):
            self._upload(kind, tmp_path / "missing.tar.gz")

    @pytest.mark.parametrize("name", ["job.py", "content.zip", "content.tar.gz"])
    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_unsupported_file_is_rejected(self, tmp_path: Path, kind: str, name: str) -> None:
        source = tmp_path / name
        source.write_text("not an archive")
        with pytest.raises(ValueError, match="must be a directory or tar archive"):
            self._upload(kind, source)

    @pytest.mark.parametrize("member", ["../outside.py", "/outside.py", "a/../../outside.py"])
    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_unsafe_archive_path_is_rejected(self, tmp_path: Path, kind: str, member: str) -> None:
        archive = _write_archive(tmp_path / "content.tgz", {"ok/main.py": "", member: ""})
        with pytest.raises(ValueError, match="unsafe path"):
            self._upload(kind, archive)

    @pytest.mark.parametrize("link_type", [tarfile.SYMTYPE, tarfile.LNKTYPE])
    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_archive_link_is_rejected(self, tmp_path: Path, kind: str, link_type: bytes) -> None:
        archive = tmp_path / "content.tgz"
        with tarfile.open(archive, "w:gz") as contents:
            info = tarfile.TarInfo("plugin/link")
            info.type = link_type
            info.linkname = "../../outside"
            contents.addfile(info)
        with pytest.raises(ValueError, match="unsupported entry"):
            self._upload(kind, archive)

    @pytest.mark.parametrize("files", [{}, {"plugin/.git/config": "ignored"}])
    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_archive_without_content_is_rejected(
        self, tmp_path: Path, kind: str, files: dict[str, str]
    ) -> None:
        """An archive with nothing to stage would otherwise empty the PVC."""
        archive = _write_archive(tmp_path / "content.tgz", files)
        with pytest.raises(ValueError, match="no files to upload"):
            self._upload(kind, archive)

    @pytest.mark.parametrize("damage", ["later-header", "checksum", "trailer"])
    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_damaged_archive_is_rejected(self, tmp_path: Path, kind: str, damage: str) -> None:
        """tarfile alone reads these as complete, which would upload partial content."""
        archive = _write_archive(
            tmp_path / "content.tgz", {"plugin/first.py": "x = 1", "plugin/second.py": "x = 2"}
        )
        data = bytearray(gzip.decompress(archive.read_bytes()))
        if damage == "later-header":
            # Each member takes one header block and one data block.
            data[1024] ^= 0xFF
            archive.write_bytes(gzip.compress(bytes(data)))
        else:
            compressed = bytearray(archive.read_bytes())
            if damage == "checksum":
                compressed[-8] ^= 0xFF
            else:
                del compressed[-4:]
            archive.write_bytes(compressed)
        with pytest.raises(ValueError, match=r"archive .*content\.tgz"):
            self._upload(kind, archive)

    @pytest.mark.parametrize("kind", ["jobs", "templates"])
    def test_truncated_archive_is_rejected(self, tmp_path: Path, kind: str) -> None:
        text = "\n".join(str(number) for number in range(5000))
        archive = _write_archive(tmp_path / "content.tgz", {"plugin/main.py": text})
        data = archive.read_bytes()
        archive.write_bytes(data[: len(data) // 2])
        with pytest.raises(ValueError, match=r"Cannot extract archive .*content\.tgz"):
            self._upload(kind, archive)


class TestStandaloneIntegrationTests:
    @pytest.mark.parametrize("remote_failure", [False, True])
    def test_runs_in_pod_without_chart_or_repo(self, tmp_path: Path, remote_failure):
        """Run only the selected pod's suite and respect its process exit status."""
        config = _make_config()
        config.cluster.namespace = "offline"
        config.cluster.release_name = "site"
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)
        pod = SimpleNamespace(
            metadata=SimpleNamespace(name="site-ztp-pod", deletion_timestamp=None),
            status=SimpleNamespace(
                phase="Running",
                container_statuses=[SimpleNamespace(name="sftp", ready=True)],
            ),
        )
        with (
            patch("nv_config_manager_installer.deployer.K8sClient") as client,
            patch("nv_config_manager_installer.deployer.find_project_root") as find_root,
            patch.object(deployer, "run") as run,
        ):
            k8s = client.return_value
            k8s.v1.list_namespaced_pod.return_value.items = [pod]
            k8s.read_secret_data.return_value = {"api_token": "test-token"}
            if remote_failure:
                k8s.exec_command_streaming.side_effect = PodExecError("offline", "site-ztp-pod", 5)
            else:
                # A test name may contain 'error' even when every test passes.
                k8s.exec_command_streaming.return_value = iter(["test_error_response PASSED"])
            assert deployer.run_integration_tests(kubeconfig=tmp_path / "kubeconfig") is (
                not remote_failure
            )
            client.assert_called_once_with(kubeconfig=tmp_path / "kubeconfig")
            find_root.assert_not_called()
            run.assert_not_called()
            k8s.v1.list_namespaced_pod.assert_called_once_with(
                "offline", label_selector="app=site-nv-config-manager-ztp"
            )
            args = k8s.exec_command_streaming.call_args
            assert args.args[:2] == ("site-ztp-pod", "offline")
            assert args.kwargs["container"] == "sftp"
            assert "http://site-nv-config-manager-render-api:9000" in args.args[2][2]
            assert "test-token" not in args.args[2][2]
            assert json.loads(args.kwargs["stdin"]) == {"NAUTOBOT_TOKEN": "test-token"}
            if remote_failure:
                assert any("PodExecError (exit 5)" in line for line in callback.logs)

    @pytest.mark.parametrize("unsupported", ["external-dcim", "no-nautobot", "no-ztp", "azure"])
    def test_rejects_unsupported_config_before_connecting(self, unsupported):
        """Reject unsupported providers and missing services before touching the cluster."""
        config = _make_config()
        if unsupported == "external-dcim":
            config.dcim.provider = "example"
            config.dcim.server = "http://dcim.example.com"
            config.services.nautobot = False
        elif unsupported == "no-nautobot":
            config.services.nautobot = False
            config.services.external_nautobot_url = "http://nautobot.example.com"
        elif unsupported == "azure":
            config.sso.enabled = True
            config.sso.provider = SSOProvider.AZURE
        else:
            config.services.ztp = False
        deployer = Deployer(config, DeployOptions())
        with (
            patch("nv_config_manager_installer.deployer.K8sClient") as client,
            pytest.raises(ValueError),
        ):
            deployer.run_integration_tests()
        client.assert_not_called()

    def test_missing_ztp_pod_fails(self):
        """Missing ready test containers cannot produce a successful result."""
        deployer = Deployer(_make_config(), DeployOptions())
        with patch("nv_config_manager_installer.deployer.K8sClient") as client:
            client.return_value.v1.list_namespaced_pod.return_value.items = []
            assert deployer.run_integration_tests() is False
            client.return_value.exec_command_streaming.assert_not_called()

    @pytest.mark.parametrize("include_ready", [True, False])
    def test_pod_selection_skips_ineligible_pods(self, include_ready):
        """Select a later eligible pod, or return no pod when every candidate is ineligible."""

        def pod(name, *, phase="Running", deleting=False, ready=True, container="sftp"):
            """Create the pod metadata and container readiness used by selection."""
            return SimpleNamespace(
                metadata=SimpleNamespace(
                    name=name, deletion_timestamp=object() if deleting else None
                ),
                status=SimpleNamespace(
                    phase=phase,
                    container_statuses=(
                        None if ready is None else [SimpleNamespace(name=container, ready=ready)]
                    ),
                ),
            )

        candidates = [
            pod("terminating", deleting=True),
            pod("pending", phase="Pending"),
            pod("unready-sftp", ready=False),
            pod("missing-container-status", ready=None),
            pod("ready-other-container", container="http-api"),
        ]
        if include_ready:
            candidates.append(pod("ready-sftp"))
        deployer = Deployer(_make_config(), DeployOptions())
        deployer._k8s = MagicMock()
        deployer._k8s.v1.list_namespaced_pod.return_value.items = candidates

        assert deployer._find_ztp_pod("test-ns") == ("ready-sftp" if include_ready else "")
        deployer._k8s.v1.list_namespaced_pod.assert_called_once_with(
            "test-ns", label_selector="app=nv-config-manager-ztp"
        )

    def test_script_reads_credentials_from_stdin(self):
        """Generated exec arguments contain only code and non-secret connection settings."""
        deployer = Deployer(_make_config(), DeployOptions())
        script = deployer._build_test_script("offline")
        compile(script, "test-runner", "exec")
        assert "http://nv-config-manager-nautobot" in script
        assert "json.loads(sys.stdin.readline())" in script

    def test_sso_script_executes_pytest_with_stdin_credentials(self):
        """Execute the generated script to check stdin decoding and SSO arguments."""
        config = _make_config()
        config.sso.enabled = True
        deployer = Deployer(config, DeployOptions())
        script = deployer._build_test_script("offline")
        payload = {"NAUTOBOT_TOKEN": "quote'and\\newline\n", "NVCM_OIDC_ACCESS_TOKEN": "test-jwt"}
        fake_pytest = MagicMock()

        def run_pytest(args):
            assert "--sso" in args
            assert args[args.index("--nv-config-manager-namespace") + 1] == "offline"
            assert os.environ["NAUTOBOT_TOKEN"] == payload["NAUTOBOT_TOKEN"]
            assert os.environ["NVCM_OIDC_ACCESS_TOKEN"] == "test-jwt"
            return 0

        fake_pytest.main.side_effect = run_pytest
        with (
            patch("os.chdir"),
            patch.dict("os.environ"),
            patch.dict("sys.modules", {"pytest": fake_pytest}),
            patch("sys.stdin", io.StringIO(json.dumps(payload) + "\n")),
            patch("os.path.isfile", return_value=True),
            pytest.raises(SystemExit) as result,
        ):
            exec(script, {})
        assert result.value.code == 0

    @pytest.mark.parametrize("token_file", [False, True])
    def test_sso_uses_existing_secret_or_token_without_deploying(self, tmp_path: Path, token_file):
        """Resolve either credential source and clear transient credentials afterward."""
        config = _make_config()
        config.sso.enabled = True
        config.sso.client_id = "nvcm"
        config.sso.internal_issuer = "http://keycloak.keycloak.svc/realms/nmc"
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)
        path = tmp_path / "token"
        path.write_text("pre-issued-token\n")
        captured = {}

        def run_tests():
            captured.update(deployer._test_oidc_environment)
            script = deployer._build_test_script("offline")
            compile(script, "test-runner", "exec")
            assert "'--sso'" in script
            deployer._finish_step(deployer._get_step("run-tests"))

        with (
            patch("nv_config_manager_installer.deployer.K8sClient") as client,
            patch.object(deployer, "_run_integration_tests", side_effect=run_tests),
        ):
            client.return_value.read_secret_data.return_value = {"client-secret": "test-secret"}
            assert deployer.run_integration_tests(oidc_token_file=path if token_file else None)
            if token_file:
                client.return_value.read_secret_data.assert_not_called()
                assert captured == {"NVCM_OIDC_ACCESS_TOKEN": "pre-issued-token"}
            else:
                client.return_value.read_secret_data.assert_called_once_with(
                    "oidc-client-secret", config.cluster.namespace
                )
                assert captured == {
                    "NVCM_OIDC_TOKEN_URL": (
                        "http://keycloak.keycloak.svc/realms/nmc/protocol/openid-connect/token"
                    ),
                    "NVCM_OIDC_CLIENT_ID": "nvcm",
                    "NVCM_OIDC_CLIENT_SECRET": "test-secret",
                }
        assert not deployer._test_oidc_environment

    def test_sso_does_not_skip_when_credentials_supplied(self):
        """Headless credentials select real test execution rather than the TUI's SSO skip."""
        config = _make_config()
        config.sso.enabled = True
        deployer = Deployer(config, DeployOptions(run_tests=True))
        deployer._test_oidc_environment = {"NVCM_OIDC_ACCESS_TOKEN": "test-token"}
        deployer._k8s = MagicMock()
        deployer._k8s.v1.list_namespaced_pod.return_value.items = []
        deployer._run_integration_tests()
        assert deployer._get_step("run-tests").status == StepStatus.FAILED

    def test_rejects_missing_oidc_secret_fields(self):
        """An incomplete credential Secret must fail before remote execution."""
        config = _make_config()
        config.sso.enabled = True
        deployer = Deployer(config, DeployOptions())
        with patch("nv_config_manager_installer.deployer.K8sClient") as client:
            client.return_value.read_secret_data.return_value = {}
            with pytest.raises(ValueError, match="SSO tests require"):
                deployer.run_integration_tests()
            client.return_value.exec_command_streaming.assert_not_called()

    def test_sso_uses_alternate_client_secret(self):
        """An alternate Secret can supply both client identity and client secret."""
        config = _make_config()
        config.sso.enabled = True
        config.sso.issuer_url = "https://keycloak.example/realms/test"
        deployer = Deployer(config, DeployOptions())
        with (
            patch("nv_config_manager_installer.deployer.K8sClient") as client,
            patch.object(deployer, "_run_integration_tests") as run_tests,
        ):
            client.return_value.read_secret_data.return_value = {
                "client_id": "acceptance-tests",
                "client_secret": "test-secret",
            }

            def check_environment():
                assert deployer._test_oidc_environment["NVCM_OIDC_CLIENT_ID"] == "acceptance-tests"
                assert deployer._test_oidc_environment["NVCM_OIDC_CLIENT_SECRET"] == "test-secret"

            run_tests.side_effect = check_environment
            deployer.run_integration_tests(oidc_client_secret_name="acceptance-tests")
            client.return_value.read_secret_data.assert_called_once_with(
                "acceptance-tests", config.cluster.namespace
            )

    def test_stream_error_reports_safe_cause(self):
        """Report a Kubernetes HTTP status without leaking exception bodies or headers."""
        callback = RecordingCallback()
        deployer = Deployer(_make_config(), DeployOptions(run_tests=True), callback)
        deployer._k8s = MagicMock()
        deployer._k8s.read_secret_data.return_value = {"api_token": "test-token"}
        deployer._k8s.exec_command_streaming.side_effect = ApiException(
            status=403, reason="confidential-credential-value"
        )
        with patch.object(deployer, "_find_ztp_pod", return_value="ztp"):
            deployer._run_integration_tests()
        assert deployer._get_step("run-tests").status == StepStatus.FAILED
        assert any("ApiException (HTTP 403)" in line for line in callback.logs)
        assert all("confidential-credential-value" not in line for line in callback.logs)


class TestK8sClientIntegration:
    """Verify the deployer interacts with K8sClient correctly."""

    def test_check_prerequisites_initializes_k8s(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        assert deployer._k8s is None

    def test_load_kind_refuses_a_non_kind_context(self) -> None:
        deployer = Deployer(
            _make_config(), DeployOptions(load_kind=True, kind_cluster="nv-config-manager")
        )

        with pytest.raises(RuntimeError, match=r"current kube context is 'prod-eks'"):
            deployer._validate_local_cluster_target("prod-eks", "https://prod.example.com:443")

    def test_load_kind_accepts_the_matching_kind_context(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._kind_api_server",
            lambda cluster: "https://127.0.0.1:6443",
        )
        deployer = Deployer(
            _make_config(), DeployOptions(load_kind=True, kind_cluster="nv-config-manager")
        )

        deployer._validate_local_cluster_target("kind-nv-config-manager", "https://127.0.0.1:6443/")

    def test_load_kind_refuses_a_different_kind_cluster(self) -> None:
        deployer = Deployer(_make_config(), DeployOptions(load_kind=True, kind_cluster="a"))

        with pytest.raises(RuntimeError, match=r"Kind cluster 'a'"):
            deployer._validate_local_cluster_target("kind-b", "https://127.0.0.1:6443")

    def test_load_kind_refuses_a_kind_named_context_pointing_elsewhere(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._kind_api_server",
            lambda cluster: "https://127.0.0.1:6443",
        )
        deployer = Deployer(
            _make_config(), DeployOptions(load_kind=True, kind_cluster="nv-config-manager")
        )

        with pytest.raises(RuntimeError, match=r"would target different clusters"):
            deployer._validate_local_cluster_target(
                "kind-nv-config-manager", "https://prod.example.com:443"
            )

    def test_load_kind_refuses_when_kind_cannot_report_the_api_server(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._kind_api_server", lambda cluster: None
        )
        deployer = Deployer(
            _make_config(), DeployOptions(load_kind=True, kind_cluster="nv-config-manager")
        )

        with pytest.raises(RuntimeError, match=r"could not report its API server"):
            deployer._validate_local_cluster_target(
                "kind-nv-config-manager", "https://127.0.0.1:6443"
            )

    @pytest.mark.parametrize(
        ("returncode", "stdout", "expected"),
        [
            (
                0,
                "clusters:\n- cluster:\n    server: https://127.0.0.1:6443\n",
                "https://127.0.0.1:6443",
            ),
            (1, "", None),
            (0, "clusters: []\n", None),
            (0, "clusters: [\n", None),
        ],
    )
    def test_kind_api_server_reads_the_kind_kubeconfig(
        self,
        monkeypatch: pytest.MonkeyPatch,
        returncode: int,
        stdout: str,
        expected: str | None,
    ) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> MagicMock:
            calls.append(cmd)
            return MagicMock(returncode=returncode, stdout=stdout, stderr="")

        monkeypatch.setattr("nv_config_manager_installer.deployer._run", fake_run)

        assert _kind_api_server("nv-config-manager") == expected
        assert calls == [["kind", "get", "kubeconfig", "--name", "nv-config-manager"]]

    @pytest.mark.parametrize(
        ("context", "server"),
        [
            ("docker-desktop", "https://kubernetes.docker.internal:6443"),
            ("k3d-dev", "https://0.0.0.0:6443"),
            ("my-laptop", "https://127.0.0.1:6443"),
            ("my-laptop", "https://127.0.0.2:6443"),
            ("my-laptop", "https://127.255.10.1:6443"),
            ("my-laptop", "https://[::1]:6443"),
            ("my-laptop", "https://localhost:6443"),
        ],
    )
    def test_local_images_accept_a_local_cluster(
        self, monkeypatch: pytest.MonkeyPatch, context: str, server: str
    ) -> None:
        monkeypatch.delenv("NVCM_INSTALLER_ALLOW_REMOTE_CLUSTER_FOR_LOCAL_IMAGES", raising=False)
        config = _make_config()
        config.images.source = ImageSource.LOCAL
        deployer = Deployer(config, DeployOptions())

        deployer._validate_local_cluster_target(context, server)

    @pytest.mark.parametrize(
        "server",
        [
            "https://prod.example.com:443",
            "https://127.example.com:443",
            "https://128.0.0.1:6443",
            "https://192.0.2.1:6443",
        ],
    )
    def test_local_images_refuse_a_remote_cluster(
        self, monkeypatch: pytest.MonkeyPatch, server: str
    ) -> None:
        monkeypatch.delenv("NVCM_INSTALLER_ALLOW_REMOTE_CLUSTER_FOR_LOCAL_IMAGES", raising=False)
        config = _make_config()
        config.images.source = ImageSource.LOCAL
        deployer = Deployer(config, DeployOptions())

        with pytest.raises(RuntimeError, match=r"does not look like a cluster on this machine"):
            deployer._validate_local_cluster_target("prod-eks", server)

    def test_local_images_allow_a_remote_cluster_when_opted_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("NVCM_INSTALLER_ALLOW_REMOTE_CLUSTER_FOR_LOCAL_IMAGES", "1")
        config = _make_config()
        config.images.source = ImageSource.LOCAL
        deployer = Deployer(config, DeployOptions())

        deployer._validate_local_cluster_target("dev-vm", "https://dev-vm.example.com:6443")

    def test_registry_images_allow_any_cluster(self) -> None:
        deployer = Deployer(_make_config(), DeployOptions())

        deployer._validate_local_cluster_target("prod-eks", "https://prod.example.com:443")

    def test_prereqs_refuse_load_kind_against_a_remote_context(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.shutil.which",
            lambda tool: f"/usr/bin/{tool}",
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer.K8sClient",
            lambda *a, **kw: _mock_k8s(),
        )
        monkeypatch.setattr(
            "nv_config_manager_installer.deployer._run",
            lambda cmd, **kwargs: MagicMock(returncode=0, stdout="", stderr=""),
        )
        deployer = Deployer(
            _make_config(),
            DeployOptions(load_kind=True, kind_cluster="nv-config-manager"),
            RecordingCallback(),
        )

        with pytest.raises(RuntimeError, match=r"Refusing to deploy"):
            deployer._check_prerequisites()

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_namespace_creation(self, mock_which, mock_k8s_cls, mock_run, mock_run_logged):
        mock_k8s = _mock_k8s()
        mock_k8s.ensure_namespace.return_value = True
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        mock_k8s.ensure_namespace.assert_called_with("nv-config-manager")
        statuses = dict(cb.step_updates)
        assert statuses.get("create-namespace") == StepStatus.SUCCESS

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_secret_creation_uses_k8s_client(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        mock_k8s.apply_secret.assert_called()
        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert "redis-password" in secret_names
        assert "nautobot-token" in secret_names
        assert "nautobot-admin" in secret_names
        nautobot_token_call = next(
            call
            for call in mock_k8s.apply_secret.call_args_list
            if call.args[0] == "nautobot-token"
        )
        assert len(nautobot_token_call.args[2]["read-only-token"]) == 40
        assert (
            nautobot_token_call.args[2]["read-only-token"] != nautobot_token_call.args[2]["token"]
        )

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_external_dcim_creates_the_configured_token_secret(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")
        config = _make_config()
        config.dcim = DCIMConfig(
            provider="synthetic",
            server="https://synthetic.example",
            token_secret_name="synthetic-dcim-token",
            token_secret_key="access-token",
        )
        config.services = ServicesConfig(nautobot=False)

        with patch.object(Deployer, "_helm_install"):
            Deployer(config, DeployOptions(), RecordingCallback()).run()

        token_call = next(
            call
            for call in mock_k8s.apply_secret.call_args_list
            if call.args[0] == "synthetic-dcim-token"
        )
        assert token_call.args[2]["access-token"]
        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert "nautobot-admin" not in secret_names
        assert {"nats-sys", "nats-nv-config-manager", "nats-nautobot"}.issubset(secret_names)

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_create_secrets_includes_configured_nautobot_read_only_token(
        self,
        mock_which,
        mock_k8s_class,
        mock_run,
        mock_run_logged,
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_class.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.secrets = SecretsConfig(
            method=SecretsMethod.KUBERNETES,
            k8s=KubernetesSecretsConfig(
                nautobot=K8sSecretGroup(values={"readOnlyToken": "ro-token"}),
            ),
        )
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        nautobot_token_call = next(
            call
            for call in mock_k8s.apply_secret.call_args_list
            if call.args[0] == "nautobot-token"
        )
        assert nautobot_token_call.args[2]["read-only-token"] == "ro-token"

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_create_secrets_includes_ztp_s3_credentials(
        self,
        mock_which,
        mock_k8s_class,
        mock_run,
        mock_run_logged,
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_class.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.infrastructure = InfrastructureConfig(
            ztp_storage=ZTPStorageConfig(type=ZTPStorageType.S3)
        )
        config.secrets = SecretsConfig(
            method=SecretsMethod.KUBERNETES,
            k8s=KubernetesSecretsConfig(
                ztp_s3=K8sSecretGroup(
                    enabled=True,
                    values={
                        "endpoint": "https://minio.example",
                        "accessKeyId": "access",
                        "secretAccessKey": "secret",
                    },
                )
            ),
        )
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        ztp_s3_call = next(
            call
            for call in mock_k8s.apply_secret.call_args_list
            if call.args[0] == "ztp-s3-credentials"
        )
        assert ztp_s3_call.args[2] == {
            "CUSTOM_S3_ENDPOINT": "https://minio.example",
            "CUSTOM_S3_ACCESS_KEY": "access",
            "CUSTOM_S3_SECRET_KEY": "secret",
        }

    def test_api_token_retrieval(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        deployer._k8s = _mock_k8s()
        deployer._k8s.read_secret_data.return_value = {"api_token": "test-token-123"}

        token = NautobotJobRunner(
            deployer._k8s, "nv-config-manager", "nv-config-manager"
        )._get_api_token()
        assert token == "test-token-123"
        deployer._k8s.read_secret_data.assert_called_with("nautobot-admin", "nv-config-manager")

    def test_api_token_fallback_to_nautobot_token(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        deployer._k8s = _mock_k8s()
        deployer._k8s.read_secret_data.side_effect = [
            {},
            {"token": "fallback-token"},
        ]

        token = NautobotJobRunner(
            deployer._k8s, "nv-config-manager", "nv-config-manager"
        )._get_api_token()
        assert token == "fallback-token"

    def test_network_secret_updates_stale_existing_content(self):
        config = _make_config()
        config.cluster.release_name = "nv-config-manager"
        config.sites = [SiteConfig(name="test-site")]
        config.network_secrets = [
            NetworkSecretEntry(name="Root Password", secret_key="root_password"),
        ]
        deployer = Deployer(config, DeployOptions())
        deployer._k8s = _mock_k8s()
        deployer._k8s.secret_exists.return_value = True
        deployer._k8s.read_secret_data.return_value = {
            "config-secrets.ini": "[site.dc01]\nroot_password_r1 = old-root\n"
        }
        step = DeployStep("create-secrets", "Create Kubernetes secrets")

        deployer._create_network_secrets(
            step,
            {"root_password_r1": "new-root", "hash_salt": "new-salt"},
        )

        deployer._k8s.apply_file_secret.assert_called_once()
        name, namespace, data = deployer._k8s.apply_file_secret.call_args.args
        assert name == "nv-config-manager-network-secrets"
        assert namespace == "nv-config-manager"
        rendered = data["config-secrets.ini"].decode()
        assert "[site.test-site]" in rendered
        assert "root_password_r1 = new-root" in rendered
        assert "Updated: nv-config-manager-network-secrets" in step.output

    def test_network_secret_skips_when_existing_content_matches(self):
        config = _make_config()
        config.cluster.release_name = "nv-config-manager"
        config.network_secrets = [
            NetworkSecretEntry(name="Root Password", secret_key="root_password"),
        ]
        existing = build_config_secrets_ini(
            config,
            {"root_password_r1": "existing-root", "hash_salt": "existing-salt"},
        )
        deployer = Deployer(config, DeployOptions())
        deployer._k8s = _mock_k8s()
        deployer._k8s.secret_exists.return_value = True
        deployer._k8s.read_secret_data.return_value = {"config-secrets.ini": existing}
        step = DeployStep("create-secrets", "Create Kubernetes secrets")

        deployer._create_network_secrets(
            step,
            {"root_password_r1": "new-root", "hash_salt": "new-salt"},
        )

        deployer._k8s.apply_file_secret.assert_not_called()
        assert "Secret exists, skipping: nv-config-manager-network-secrets" in step.output

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_pull_secret_from_config_images(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.images = ImagesConfig(
            source=ImageSource.REGISTRY,
            pull_secret=ImagePullSecret(
                name="my-reg-cred",
                server="registry.corp.com",
                username="robot$ci",
                password="my-key",
            ),
        )
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        mock_k8s.apply_docker_registry_secret.assert_called_once_with(
            "my-reg-cred",
            "nv-config-manager",
            server="registry.corp.com",
            username="robot$ci",
            password="my-key",
        )

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_no_pull_secret_when_local_source(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.images = ImagesConfig(
            source=ImageSource.LOCAL,
            pull_secret=ImagePullSecret(password="my-key"),
        )
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        mock_k8s.apply_docker_registry_secret.assert_not_called()

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_git_token_secrets_created(self, mock_which, mock_k8s_cls, mock_run, mock_run_logged):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.git_tokens = [
            GitTokenEntry(name="prismo", token="ghp_abc123", username="bot-user"),
            GitTokenEntry(name="gitlab", token="glpat-xyz"),
        ]
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert "git-token-prismo" in secret_names
        assert "git-token-gitlab" in secret_names

        prismo_call = next(
            c for c in mock_k8s.apply_secret.call_args_list if c.args[0] == "git-token-prismo"
        )
        assert prismo_call.args[2] == {"token": "ghp_abc123", "username": "bot-user"}

        gitlab_call = next(
            c for c in mock_k8s.apply_secret.call_args_list if c.args[0] == "git-token-gitlab"
        )
        assert gitlab_call.args[2] == {"token": "glpat-xyz"}

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_no_git_token_secrets_when_empty(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert not any(n.startswith("git-token-") for n in secret_names)

    def test_jobs_pvc_uses_storage_config_and_node_selector(self, tmp_path: Path):
        config = _make_config()
        config.content = ContentConfig(
            jobs=[JobPath(path=str(tmp_path))],
            jobs_config=JobsConfig(
                storage_class="local-path",
                access_mode="ReadWriteOnce",
                node_selector={"kubernetes.io/hostname": "worker-1"},
            ),
        )
        callback = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), callback)
        deployer._k8s = _mock_k8s()

        deployer._setup_jobs_pvc()

        deployer._k8s.ensure_pvc.assert_called_once_with(
            "nautobot-custom-jobs",
            "nv-config-manager",
            access_mode="ReadWriteOnce",
            storage_class="local-path",
            allow_recreate=False,
        )
        deployer._k8s.create_loader_pod.assert_called_once_with(
            "nv-config-manager-jobs-loader",
            "nv-config-manager",
            "nautobot-custom-jobs",
            mount_path="/jobs",
            node_selector={"kubernetes.io/hostname": "worker-1"},
        )

    def test_jobs_pvc_is_skipped_without_custom_jobs(self):
        callback = RecordingCallback()
        deployer = Deployer(_make_config(), DeployOptions(), callback)
        deployer._k8s = _mock_k8s()

        deployer._setup_jobs_pvc()

        assert dict(callback.step_updates)["setup-jobs-pvc"] == StepStatus.SKIPPED
        deployer._k8s.ensure_pvc.assert_not_called()


class TestContentAddressedTags:
    def test_deployer_initializes_empty_tags(self):
        config = _make_config()
        deployer = Deployer(config, DeployOptions())
        assert deployer._local_image_tags == {}

    @patch("nv_config_manager_installer.deployer.subprocess.run")
    def test_get_image_digest_tag(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0, stdout="sha256:a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6\n"
        )
        tag = _get_image_digest_tag("nv-config-manager:local")
        assert tag == "sha-a1b2c3d4e5f6"
        mock_run.assert_called_once()

    @patch("nv_config_manager_installer.deployer.subprocess.run")
    def test_get_image_digest_tag_failure(self, mock_run):
        mock_run.side_effect = subprocess.CalledProcessError(1, "docker")
        tag = _get_image_digest_tag("nv-config-manager:local")
        assert tag == ""

    @patch("nv_config_manager_installer.deployer.subprocess.run")
    def test_get_image_digest_tag_no_docker(self, mock_run):
        mock_run.side_effect = FileNotFoundError("docker not found")
        tag = _get_image_digest_tag("nv-config-manager:local")
        assert tag == ""

    @patch("nv_config_manager_installer.deployer.subprocess.run")
    def test_get_image_digest_tag_empty_id(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="\n")
        tag = _get_image_digest_tag("nv-config-manager:local")
        assert tag == ""


class TestRedfishSecrets:
    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_redfish_creds_created_when_enabled(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.redfish = RedfishConfig(
            enabled=True,
            vendors={
                "lenovo": RedfishVendorCreds(default_user="admin"),
                "bluefield": RedfishVendorCreds(),
            },
        )
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert "redfish-creds" in secret_names
        redfish_call = next(
            c for c in mock_k8s.apply_secret.call_args_list if c.args[0] == "redfish-creds"
        )
        data = redfish_call.args[2]
        assert "lenovo-default-user" in data
        assert "bluefield-default-user" in data

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_no_redfish_creds_when_disabled(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert "redfish-creds" not in secret_names

    @patch("nv_config_manager_installer.deployer._run_logged")
    @patch("nv_config_manager_installer.deployer._run")
    @patch("nv_config_manager_installer.deployer.K8sClient")
    @patch("nv_config_manager_installer.deployer.shutil.which", return_value="/usr/bin/kubectl")
    def test_device_creds_skipped_when_temporal_disabled(
        self, mock_which, mock_k8s_cls, mock_run, mock_run_logged
    ):
        mock_k8s = _mock_k8s()
        mock_k8s_cls.return_value = mock_k8s
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")
        mock_run_logged.return_value = MagicMock(returncode=0, stdout="", stderr="")

        config = _make_config()
        config.services = ServicesConfig(temporal=False)
        cb = RecordingCallback()
        deployer = Deployer(config, DeployOptions(), cb)
        with patch.object(deployer, "_helm_install"):
            deployer.run()

        secret_names = [call.args[0] for call in mock_k8s.apply_secret.call_args_list]
        assert not any("device-creds" in n for n in secret_names)
