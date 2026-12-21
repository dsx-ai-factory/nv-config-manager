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
"""Tests for nv_config_manager_installer.cli -- Click command validation."""

from __future__ import annotations

import tempfile
import tomllib
from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner

from nv_config_manager_installer.cli import _collect_validation_errors, _run_pvc_updater, main
from nv_config_manager_installer.schema import (
    ClusterConfig,
    ContentConfig,
    NVConfigManagerInstallConfig,
    ServicesConfig,
    SiteConfig,
)


class TestValidateCommand:
    def test_validate_valid_config(self):
        config = NVConfigManagerInstallConfig(
            cluster=ClusterConfig(hostname="test.example.com"),
            sites=[SiteConfig(name="dc01")],
        )

        with tempfile.NamedTemporaryFile(suffix=".yaml", delete=False, mode="w") as f:
            path = Path(f.name)
            config.to_yaml(path)

        try:
            runner = CliRunner()
            result = runner.invoke(main, ["validate", str(path)])
            assert result.exit_code == 0
            assert "valid" in result.output.lower()
        finally:
            path.unlink(missing_ok=True)

    def test_validate_missing_hostname(self):
        config = NVConfigManagerInstallConfig(
            sites=[SiteConfig(name="dc01")],
        )

        with tempfile.NamedTemporaryFile(suffix=".yaml", delete=False, mode="w") as f:
            path = Path(f.name)
            config.to_yaml(path)

        try:
            runner = CliRunner()
            result = runner.invoke(main, ["validate", str(path)])
            assert result.exit_code != 0
            assert "hostname" in result.output.lower()
        finally:
            path.unlink(missing_ok=True)

    def test_validate_missing_sites(self):
        config = NVConfigManagerInstallConfig(
            cluster=ClusterConfig(hostname="test.example.com"),
        )

        with tempfile.NamedTemporaryFile(suffix=".yaml", delete=False, mode="w") as f:
            path = Path(f.name)
            config.to_yaml(path)

        try:
            runner = CliRunner()
            result = runner.invoke(main, ["validate", str(path)])
            assert result.exit_code != 0
            assert "site" in result.output.lower()
        finally:
            path.unlink(missing_ok=True)

    def test_version(self):
        runner = CliRunner()
        result = runner.invoke(main, ["--version"], prog_name="nv-config-manager-installer")
        assert result.exit_code == 0
        assert "nv-config-manager-installer" in result.output

    def test_short_alias_script_is_registered(self):
        pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
        data = tomllib.loads(pyproject.read_text())
        scripts = data["project"]["scripts"]
        assert scripts["nvcm-installer"] == scripts["nv-config-manager-installer"]

    def test_generate_values_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["generate-values", "--help"])
        assert result.exit_code == 0
        assert "--chart-dir" in result.output

    @pytest.mark.parametrize(
        "apply_flags", [[], ["--build-images", "--load-kind", "--recreate-secrets"]]
    )
    def test_deploy_dry_run_generates_values_without_a_kubernetes_client(
        self, tmp_path: Path, apply_flags: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Render the values file without entering the deployment pipeline."""
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
        config = NVConfigManagerInstallConfig(
            cluster=ClusterConfig(hostname="test.example.com"),
            sites=[SiteConfig(name="dc01")],
        )
        config_path = tmp_path / "install.yaml"
        config.to_yaml(config_path)
        (tmp_path / "chart").mkdir()
        with (
            patch("nv_config_manager_installer.deployer.pin_kubeconfig_to_current_context") as pin,
            patch("nv_config_manager_installer.deployer.K8sClient") as k8s,
            patch("nv_config_manager_installer.deployer._run_logged") as run_logged,
            patch("nv_config_manager_installer.deployer._run") as run,
            patch("nv_config_manager_installer.deployer.generate_helm_values") as values,
        ):
            result = CliRunner().invoke(
                main,
                [
                    "deploy",
                    str(config_path),
                    "--dry-run",
                    "--project-root",
                    str(tmp_path),
                    "--chart-dir",
                    "chart",
                    *apply_flags,
                ],
            )
        assert result.exit_code == 0, result.output
        assert "Values generation completed successfully" in result.output
        values.assert_called_once()
        values_file = values.call_args.args[2]
        assert values_file.parent == tmp_path
        assert values_file.is_file()
        assert values.call_args.kwargs["chart_dir"] == "chart"
        assert str(values_file) in result.output
        pin.assert_not_called()
        k8s.assert_not_called()
        run_logged.assert_not_called()
        run.assert_not_called()

    def test_air_sim_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["air-sim", "--help"])
        assert result.exit_code == 0
        assert "init" in result.output
        assert "deploy" in result.output

    def test_air_sim_deploy_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["air-sim", "deploy", "--help"])
        assert result.exit_code == 0
        assert "--config" in result.output

    def test_external_nautobot_rejects_post_deploy_jobs(self):
        config = NVConfigManagerInstallConfig()
        config.services = ServicesConfig(
            nautobot=False,
            external_nautobot_url="https://nb.example.com",
        )
        config.content = ContentConfig(run_after_deploy=[{"job": "jobs.bootstrap.SiteBootstrap"}])

        errors = _collect_validation_errors(config)

        assert any("post-deploy jobs require a local Nautobot" in error for error in errors)


class TestInitCommand:
    def test_init_rejects_unsupported_ztp_platform(self, tmp_path: Path):
        config_path = tmp_path / "installer.yaml"
        config_path.write_text(
            """infrastructure:
  ztp_storage:
    os_images:
      - platform: sonic
        version: 4.0.0
        path: /images/sonic.bin
"""
        )

        result = CliRunner().invoke(main, ["init", "--config", str(config_path)])

        assert result.exit_code != 0
        assert "Unsupported ZTP platform 'sonic'" in result.output


class TestIntegrationTestCommand:
    @pytest.mark.parametrize("sso", [False, True])
    def test_runs_without_install_config(self, tmp_path: Path, sso):
        """Explicit target and optional SSO flags work without any installer config."""
        kubeconfig = tmp_path / "kubeconfig"
        kubeconfig.touch()
        args = [
            "test",
            "--namespace",
            "acceptance",
            "--release-name",
            "site",
            "--kubeconfig",
            str(kubeconfig),
        ]
        if sso:
            args += [
                "--sso",
                "--oidc-client-id",
                "acceptance-tests",
                "--oidc-issuer-url",
                "http://keycloak.identity.svc/realms/test",
            ]
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            result = CliRunner().invoke(main, args)
        assert result.exit_code == 0, result.output
        config = deployer.call_args.args[0]
        assert config.cluster.namespace == "acceptance"
        assert config.cluster.release_name == "site"
        assert config.sso.enabled is sso
        if sso:
            assert config.sso.client_id == "acceptance-tests"
            assert config.sso.issuer_url == "http://keycloak.identity.svc/realms/test"
        deployer.return_value.run_integration_tests.assert_called_once_with(
            kubeconfig=kubeconfig, oidc_client_secret_name=None, oidc_token_file=None
        )
        deployer.return_value.run.assert_not_called()

    @pytest.mark.parametrize("args", [[], ["--namespace", "site"], ["--release-name", "site"]])
    def test_requires_explicit_target_without_config(self, args):
        """A config-free invocation must identify both namespace and release."""
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            result = CliRunner().invoke(main, ["test", *args])
        assert result.exit_code == 2
        assert "both --namespace and --release-name" in result.output
        deployer.assert_not_called()

    def test_flags_override_config_without_rewriting_it(self, tmp_path: Path):
        """CLI overrides take precedence, including over a stored internal issuer."""
        config_path = tmp_path / "install.yaml"
        config = NVConfigManagerInstallConfig()
        config.sso.enabled = True
        config.sso.internal_issuer = "http://old-keycloak/realms/test"
        config.to_yaml(config_path)
        original = config_path.read_text()
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            result = CliRunner().invoke(
                main,
                [
                    "test",
                    str(config_path),
                    "--namespace",
                    "acceptance",
                    "--release-name",
                    "site",
                    "--oidc-client-id",
                    "acceptance-tests",
                    "--oidc-issuer-url",
                    "https://new-keycloak/realms/test",
                ],
            )
        assert result.exit_code == 0, result.output
        effective = deployer.call_args.args[0]
        assert effective.cluster.namespace == "acceptance"
        assert effective.cluster.release_name == "site"
        assert effective.sso.client_id == "acceptance-tests"
        assert effective.sso.issuer_url == "https://new-keycloak/realms/test"
        assert effective.sso.internal_issuer == ""
        assert config_path.read_text() == original

    def test_rejects_oidc_settings_without_sso(self):
        """Do not silently ignore issuer or client settings with authentication disabled."""
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            result = CliRunner().invoke(
                main,
                [
                    "test",
                    "--namespace",
                    "site",
                    "--release-name",
                    "site",
                    "--oidc-client-id",
                    "test",
                ],
            )
        assert result.exit_code == 1
        assert "OIDC settings require --sso" in result.output
        deployer.assert_not_called()

    @pytest.mark.parametrize("success", [True, False])
    def test_runs_tests_without_deployment(self, tmp_path: Path, success):
        """Map test success to the exit status without invoking deployment."""
        config_path = tmp_path / "install.yaml"
        NVConfigManagerInstallConfig().to_yaml(config_path)
        kubeconfig = tmp_path / "kubeconfig"
        kubeconfig.touch()
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            deployer.return_value.run_integration_tests.return_value = success
            result = CliRunner().invoke(
                main, ["test", str(config_path), "--kubeconfig", str(kubeconfig)]
            )
        assert result.exit_code == (0 if success else 1)
        deployer.return_value.run_integration_tests.assert_called_once_with(
            kubeconfig=kubeconfig, oidc_client_secret_name=None, oidc_token_file=None
        )
        deployer.return_value.run.assert_not_called()

    def test_reports_setup_failure(self, tmp_path: Path):
        """A setup exception becomes a failing CLI diagnostic."""
        config_path = tmp_path / "install.yaml"
        NVConfigManagerInstallConfig().to_yaml(config_path)
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            deployer.return_value.run_integration_tests.side_effect = RuntimeError("no kubeconfig")
            result = CliRunner().invoke(main, ["test", str(config_path)])
        assert result.exit_code == 1
        assert "no kubeconfig" in result.output

    def test_passes_oidc_credential_options(self, tmp_path: Path):
        """Pass a protected token-file path through to the standalone runner."""
        config_path = tmp_path / "install.yaml"
        NVConfigManagerInstallConfig().to_yaml(config_path)
        token_path = tmp_path / "token"
        token_path.write_text("test-token")
        with patch("nv_config_manager_installer.cli.Deployer") as deployer:
            result = CliRunner().invoke(
                main, ["test", str(config_path), "--oidc-token-file", str(token_path)]
            )
            assert result.exit_code == 0
            assert deployer.return_value.run_integration_tests.call_args.kwargs == {
                "kubeconfig": None,
                "oidc_token_file": token_path,
                "oidc_client_secret_name": None,
            }


class TestDeployCommand:
    def test_deploy_missing_config(self):
        runner = CliRunner()
        result = runner.invoke(main, ["deploy", "/nonexistent/config.yaml"])
        assert result.exit_code != 0

    def test_deploy_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["deploy", "--help"])
        assert result.exit_code == 0
        assert "--chart-dir" in result.output
        assert "--build-images" in result.output
        assert "--load-kind" in result.output
        assert "--dry-run" in result.output
        assert "--helm-timeout" in result.output
        assert "--helm-debug" in result.output
        assert "--watch-pods" in result.output
        assert "--no-watch-pods" in result.output
        assert "--vault-token-file" in result.output
        assert "--skip-vault-population" in result.output


class TestPVCUpdaterCommand:
    def test_pvc_updater_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["pvc-updater", "--help"])
        assert result.exit_code == 0
        assert "jobs" in result.output
        assert "templates" in result.output
        assert "ztp" in result.output

    def test_pvc_updater_ztp_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["pvc-updater", "ztp", "--help"])
        assert result.exit_code == 0
        assert "--image" in result.output
        assert "--kubeconfig" in result.output
        assert "KUBECONFIG" in result.output
        assert "--namespace" in result.output
        assert "--release-name" not in result.output
        assert "--rollout-timeout" not in result.output

    @patch("nv_config_manager_installer.cli._run_pvc_updater")
    def test_pvc_updater_passes_explicit_kubeconfig(
        self,
        mock_run_pvc_updater,
        tmp_path: Path,
    ):
        source = tmp_path / "templates"
        source.mkdir()
        kubeconfig = tmp_path / "config"
        kubeconfig.write_text("apiVersion: v1\n")
        runner = CliRunner()

        result = runner.invoke(
            main,
            [
                "pvc-updater",
                "templates",
                "--source",
                str(source),
                "--namespace",
                "nv-config-manager",
                "--release-name",
                "nv-config-manager",
                "--kubeconfig",
                str(kubeconfig),
            ],
        )

        assert result.exit_code == 0
        assert mock_run_pvc_updater.call_args.kwargs["kubeconfig"] == kubeconfig

    def test_pvc_updater_jobs_help_lists_job_execution_options(self):
        runner = CliRunner()
        result = runner.invoke(main, ["pvc-updater", "jobs", "--help"])
        assert result.exit_code == 0
        assert "--run-job" in result.output
        assert "--job-input" in result.output

    def test_pvc_updater_jobs_rejects_non_object_job_input(self, tmp_path: Path):
        source = tmp_path / "jobs"
        source.mkdir()
        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "pvc-updater",
                "jobs",
                "--source",
                str(source),
                "--run-job",
                "custom_jobs.bootstrap.SiteBootstrap",
                "--job-input",
                "[]",
                "--namespace",
                "nv-config-manager",
                "--release-name",
                "nv-config-manager",
            ],
        )
        assert result.exit_code != 0
        assert "must be a JSON object" in result.output

    @patch("nv_config_manager_installer.cli._run_pvc_updater")
    def test_pvc_updater_jobs_passes_requested_job_to_updater(
        self,
        mock_run_pvc_updater,
        tmp_path: Path,
    ):
        source = tmp_path / "jobs"
        source.mkdir()
        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "pvc-updater",
                "jobs",
                "--source",
                str(source),
                "--run-job",
                "custom_jobs.bootstrap.SiteBootstrap",
                "--job-input",
                '{"site":"site-1"}',
                "--namespace",
                "nv-config-manager",
                "--release-name",
                "nv-config-manager",
            ],
        )
        assert result.exit_code == 0
        after_update = mock_run_pvc_updater.call_args.kwargs["after_update"]
        updater = MagicMock()
        updater.run_nautobot_job.return_value = True
        assert after_update(updater) is True
        updater.run_nautobot_job.assert_called_once_with(
            "custom_jobs.bootstrap.SiteBootstrap",
            {"site": "site-1"},
            timeout=1_800,
        )

    @patch("nv_config_manager_installer.cli._run_pvc_updater")
    def test_pvc_updater_runs_existing_job_without_content_source(
        self,
        mock_run_pvc_updater,
    ):
        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "pvc-updater",
                "jobs",
                "--run-job",
                "nv_config_manager_jobs.bootstrap.load_bootstrap_data.LoadBootstrapData",
                "--job-input",
                "{}",
                "--namespace",
                "nv-config-manager",
                "--release-name",
                "nv-config-manager",
            ],
        )

        assert result.exit_code == 0
        assert mock_run_pvc_updater.call_args.kwargs["update"] is None
        after_update = mock_run_pvc_updater.call_args.kwargs["after_update"]
        updater = MagicMock()
        updater.run_nautobot_job.return_value = True
        assert after_update(updater) is True
        updater.run_nautobot_job.assert_called_once_with(
            "nv_config_manager_jobs.bootstrap.load_bootstrap_data.LoadBootstrapData",
            {},
            timeout=1_800,
        )

    def test_pvc_updater_jobs_requires_content_source_or_job(self):
        runner = CliRunner()
        result = runner.invoke(
            main,
            [
                "pvc-updater",
                "jobs",
                "--namespace",
                "nv-config-manager",
                "--release-name",
                "nv-config-manager",
            ],
        )

        assert result.exit_code != 0
        assert "--source or --run-job" in result.output

    @patch(
        "nv_config_manager_installer.cli.K8sClient",
        side_effect=RuntimeError("Unable to load kubeconfig"),
    )
    def test_pvc_updater_wraps_kubernetes_client_initialization(self, _mock_k8s):
        with pytest.raises(click.ClickException, match="Unable to load kubeconfig"):
            _run_pvc_updater(
                namespace="nv-config-manager",
                release_name="nv-config-manager",
                rollout_timeout=60,
                update=lambda _updater: False,
            )

    @patch("nv_config_manager_installer.cli.K8sClient")
    def test_pvc_updater_wraps_connectivity_failure(self, mock_k8s):
        mock_k8s.return_value.check_connectivity.return_value = False

        with pytest.raises(click.ClickException, match="Unable to connect"):
            _run_pvc_updater(
                namespace="nv-config-manager",
                release_name="nv-config-manager",
                rollout_timeout=60,
                update=lambda _updater: False,
            )

    @patch("nv_config_manager_installer.cli.K8sClient")
    def test_pvc_updater_initializes_client_with_kubeconfig(self, mock_k8s, tmp_path: Path):
        kubeconfig = tmp_path / "config"
        mock_k8s.return_value.check_connectivity.return_value = True

        _run_pvc_updater(
            namespace="nv-config-manager",
            release_name="nv-config-manager",
            rollout_timeout=60,
            update=lambda _updater: False,
            kubeconfig=kubeconfig,
        )

        mock_k8s.assert_called_once_with(kubeconfig=kubeconfig)
