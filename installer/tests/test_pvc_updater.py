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
"""Tests for the GitOps PVC content updater."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import ANY, MagicMock, call, patch

import pytest
from kubernetes.client.rest import ApiException

from nv_config_manager_installer.k8s import K8sClient, RolloutTarget
from nv_config_manager_installer.pvc_updater import (
    CONTENT_HASH_ANNOTATION,
    JOBS_PVC_NAME,
    TEMPLATES_PVC_NAME,
    ZTP_PVC_NAME,
    PVCUpdater,
    ZTPImageSource,
    _hash_staged_content,
    _LeaseRenewer,
    _make_tarball,
    _replace_pvc_content_command,
    _replace_ztp_pvc_content_command,
    _safe_extract,
    normalize_ztp_platform,
)


def _updater(k8s: MagicMock) -> PVCUpdater:
    k8s.get_pvc_mounted_node.return_value = None
    k8s.restart_deployment_for_rollout.return_value = RolloutTarget("test-uid", 1)
    return PVCUpdater(k8s, "nv-config-manager", "nv-config-manager")


def test_hash_staged_content_frames_each_file_bytes(tmp_path: Path) -> None:
    one_file = tmp_path / "one-file"
    two_files = tmp_path / "two-files"
    one_file.mkdir()
    two_files.mkdir()

    first_content = b"first"
    second_content = b"second"
    next_file_record = len(b"b").to_bytes(8, "big") + b"b" + second_content
    (one_file / "a").write_bytes(first_content + next_file_record)
    (two_files / "a").write_bytes(first_content)
    (two_files / "b").write_bytes(second_content)

    assert _hash_staged_content(one_file) != _hash_staged_content(two_files)


def test_jobs_updates_existing_pvc_and_restarts_consumers(tmp_path: Path) -> None:
    source = tmp_path / "jobs"
    source.mkdir()
    (source / "example.py").write_text("print('job')\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.side_effect = [
        ["nv-config-manager-nautobot"],
        ["nv-config-manager-nautobot-celery"],
        ["nv-config-manager-nautobot-celery-beat"],
    ]
    targets = [RolloutTarget(f"uid-{n}", n) for n in (3, 4, 5)]
    k8s.restart_deployment_for_rollout.side_effect = targets
    staged_package_marker = ""

    def capture_package_marker(staging: Path, _tarball: Path) -> None:
        nonlocal staged_package_marker
        staged_package_marker = (staging / "__init__.py").read_text()

    with patch(
        "nv_config_manager_installer.pvc_updater._make_tarball",
        side_effect=capture_package_marker,
    ):
        changed = _updater(k8s).update_jobs([source])

    assert changed is True
    assert "Custom Nautobot jobs package" in staged_package_marker
    loader_call = k8s.create_loader_pod.call_args.args
    assert loader_call[0].startswith("nvcm-pvc-updater-jobs-")
    assert loader_call[1:] == ("nv-config-manager", JOBS_PVC_NAME, "/jobs")
    assert k8s.annotate_pvc.call_args_list == [
        call(JOBS_PVC_NAME, "nv-config-manager", CONTENT_HASH_ANNOTATION, ""),
        call(JOBS_PVC_NAME, "nv-config-manager", CONTENT_HASH_ANNOTATION, ANY),
    ]
    assert len(k8s.annotate_pvc.call_args.args[3]) == 64
    expected_deployments = [
        "nv-config-manager-nautobot",
        "nv-config-manager-nautobot-celery",
        "nv-config-manager-nautobot-celery-beat",
    ]
    assert k8s.restart_deployment_for_rollout.call_args_list == [
        call(name, "nv-config-manager") for name in expected_deployments
    ]
    assert [c.kwargs["target"] for c in k8s.wait_for_rollout.call_args_list] == targets
    command = k8s.exec_command.call_args.args[2][2]
    assert 'tar xzf /tmp/content.tar.gz -C "$staging"' in command
    assert command.index("tar xzf") < command.index("move_old_content")
    assert "rollback_new_content" in command

    invalidation_index, annotation_index = (
        index
        for index, recorded_call in enumerate(k8s.mock_calls)
        if recorded_call[0] == "annotate_pvc"
    )
    swap_index = next(
        index
        for index, recorded_call in enumerate(k8s.mock_calls)
        if recorded_call[0] == "exec_command"
    )
    rollout_index = max(
        index
        for index, recorded_call in enumerate(k8s.mock_calls)
        if recorded_call[0] == "wait_for_rollout"
    )
    assert invalidation_index < swap_index < rollout_index < annotation_index
    assert k8s.wait_for_pod_gone.call_count == 2

    loader_pod_name = loader_call[0]
    cleanup_wait_index = max(
        index
        for index, recorded_call in enumerate(k8s.mock_calls)
        if recorded_call == call.wait_for_pod_gone(loader_pod_name, "nv-config-manager")
    )
    first_restart_index = next(
        index
        for index, recorded_call in enumerate(k8s.mock_calls)
        if recorded_call
        == call.restart_deployment_for_rollout(
            "nv-config-manager-nautobot",
            "nv-config-manager",
        )
    )
    assert cleanup_wait_index < first_restart_index
    k8s.release_lease.assert_called_once()


@pytest.mark.parametrize("status", [404, 503])
def test_pvc_read_failure_after_lease_stops_before_mutation(tmp_path: Path, status: int) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = object.__new__(K8sClient)
    k8s.v1 = MagicMock()
    k8s.v1.read_namespaced_persistent_volume_claim.side_effect = [
        MagicMock(),  # Existing claim during preflight.
        ApiException(status=status),
    ]
    updater = PVCUpdater(k8s, "ns", "site")

    with (
        patch.object(k8s, "acquire_lease") as acquire,
        patch.object(k8s, "release_lease") as release,
        patch.object(k8s, "list_deployment_names") as consumers,
        pytest.raises(ApiException) as exc,
    ):
        updater.update_templates([source])

    assert exc.value.status == status
    acquire.assert_called_once()
    release.assert_called_once()
    consumers.assert_not_called()
    k8s.v1.delete_namespaced_pod.assert_not_called()
    k8s.v1.patch_namespaced_persistent_volume_claim.assert_not_called()


def test_unchanged_templates_do_not_create_loader_or_restart(tmp_path: Path) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "same-content"

    with patch(
        "nv_config_manager_installer.pvc_updater._hash_staged_content",
        return_value="same-content",
    ):
        changed = _updater(k8s).update_templates([source])

    assert changed is False
    k8s.create_loader_pod.assert_not_called()
    k8s.restart_deployment_for_rollout.assert_not_called()
    k8s.annotate_pvc.assert_not_called()


def test_loader_targets_the_node_currently_mounting_the_pvc(tmp_path: Path) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.return_value = ["nv-config-manager-render"]
    updater = _updater(k8s)
    k8s.get_pvc_mounted_node.return_value = "worker-a"

    updater.update_templates([source])

    loader_call = k8s.create_loader_pod.call_args
    assert loader_call.args[1:] == (
        "nv-config-manager",
        "render-service-template-plugins",
        "/plugins",
    )
    assert loader_call.kwargs == {"node_name": "worker-a"}


@patch("nv_config_manager_installer.pvc_updater.NautobotJobRunner")
def test_jobs_can_run_a_nautobot_job_after_the_pvc_update(
    mock_runner_class: MagicMock,
) -> None:
    k8s = MagicMock()
    runner = mock_runner_class.return_value
    runner.run.return_value = True

    completed = _updater(k8s).run_nautobot_job(
        "custom_jobs.bootstrap.SiteBootstrap",
        {"site": "site-1"},
        timeout=123,
    )

    assert completed is True
    mock_runner_class.assert_called_once_with(
        k8s,
        "nv-config-manager",
        "nv-config-manager",
        on_log=ANY,
    )
    runner.run.assert_called_once_with(
        "custom_jobs.bootstrap.SiteBootstrap",
        {"site": "site-1"},
        timeout=123,
    )


def test_missing_pvc_fails_without_attempting_to_create_it(tmp_path: Path) -> None:
    source = tmp_path / "jobs"
    source.mkdir()
    k8s = MagicMock()
    k8s.pvc_exists.return_value = False

    with pytest.raises(RuntimeError, match="does not exist"):
        _updater(k8s).update_jobs([source])

    k8s.create_loader_pod.assert_not_called()


def test_ztp_rebuilds_content_without_restarting_ztp(tmp_path: Path) -> None:
    image = tmp_path / "image.bin"
    image.write_bytes(b"firmware")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    manifest: dict[str, object] = {}

    def capture_manifest(staging: Path, _tarball: Path) -> None:
        manifest.update(json.loads((staging / "manifest.json").read_text()))

    with patch(
        "nv_config_manager_installer.pvc_updater._make_tarball", side_effect=capture_manifest
    ):
        changed = _updater(k8s).update_ztp(
            [ZTPImageSource(platform="Cumulus Linux", version="5.13.0", path=image)]
        )

    assert changed is True
    loader_call = k8s.create_loader_pod.call_args.args
    assert loader_call[0].startswith("nvcm-pvc-updater-ztp-")
    assert loader_call[1:] == ("nv-config-manager", "ztp-os-images", "/mnt/images")
    k8s.list_deployment_names.assert_not_called()
    k8s.restart_deployment_for_rollout.assert_not_called()
    assert manifest["images"] == [
        {
            "platform": "cumulus-linux",
            "version": "5.13.0",
            "filename": "image.bin",
            "path": "cumulus-linux/5.13.0/image.bin",
            "sha256": ANY,
            "tags": {"firmware-image": ""},
        }
    ]


def test_ztp_normalizes_cumulus_linux_platform_identifier() -> None:
    assert normalize_ztp_platform("Cumulus Linux") == "cumulus-linux"


def test_restarts_only_requested_release(tmp_path: Path) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    expected_selector = (
        "app.kubernetes.io/component=render-service,app.kubernetes.io/instance=nv-config-manager"
    )
    k8s.list_deployment_names.side_effect = lambda _namespace, label_selector: (
        ["nv-config-manager-render"] if label_selector == expected_selector else []
    )
    _updater(k8s).update_templates([source])

    k8s.list_deployment_names.assert_called_once_with(
        "nv-config-manager", label_selector=expected_selector
    )
    k8s.restart_deployment_for_rollout.assert_called_once_with(
        "nv-config-manager-render", "nv-config-manager"
    )


@pytest.mark.parametrize(
    ("platform", "version"),
    [
        ("../cumulus", "5.13.0"),
        ("cumulus", "../5.13.0"),
        ("cumulus/linux", "5.13.0"),
        ("cumulus", "5.13.0/evil"),
        ("cumulus", "."),
        ("cumulus;id", "5.13.0"),
    ],
)
def test_ztp_rejects_unsafe_destination_components(
    tmp_path: Path,
    platform: str,
    version: str,
) -> None:
    image = tmp_path / "image.bin"
    image.write_bytes(b"firmware")
    k8s = MagicMock()

    with pytest.raises(ValueError, match="Invalid ZTP"):
        _updater(k8s).update_ztp([ZTPImageSource(platform=platform, version=version, path=image)])

    k8s.create_loader_pod.assert_not_called()


def test_ztp_rejects_duplicate_normalized_destinations(tmp_path: Path) -> None:
    first = tmp_path / "one" / "image.bin"
    second = tmp_path / "two" / "image.bin"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    k8s = MagicMock()

    with pytest.raises(ValueError, match="Duplicate ZTP image destination"):
        _updater(k8s).update_ztp(
            [
                ZTPImageSource("Cumulus Linux", "5.13.0", first),
                ZTPImageSource("cumulus-linux", "5.13.0", second),
            ]
        )

    k8s.create_loader_pod.assert_not_called()


def test_jobs_preserve_a_source_provided_package_init(tmp_path: Path) -> None:
    package_init_source = tmp_path / "__init__.py"
    package_init_source.write_text("from .example import Example\n")
    source = tmp_path / "jobs.tar"
    with tarfile.open(source, "w") as archive:
        archive.add(package_init_source, arcname="__init__.py")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.return_value = ["nv-config-manager-nautobot"]
    package_init = ""

    def capture_package_init(staging: Path, _tarball: Path) -> None:
        nonlocal package_init
        package_init = (staging / "__init__.py").read_text()

    with patch(
        "nv_config_manager_installer.pvc_updater._make_tarball",
        side_effect=capture_package_init,
    ):
        _updater(k8s).update_jobs([source])

    assert package_init == "from .example import Example\n"


@pytest.mark.parametrize(
    ("kind", "failure"),
    [("jobs", "rollout"), ("templates", "rollout"), ("templates", "reply"), ("ztp", "reply")],
)
def test_rollback_reapplies_previous_content_after_an_interrupted_update(
    tmp_path: Path, kind: str, failure: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    payload = source / "payload.bin"
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.list_deployment_names.return_value = ["consumer"]
    pvc_name = {"jobs": JOBS_PVC_NAME, "templates": TEMPLATES_PVC_NAME, "ztp": ZTP_PVC_NAME}[kind]
    identity = (pvc_name, "nv-config-manager", CONTENT_HASH_ANNOTATION)
    annotations: dict[tuple[str, str, str], str] = {}

    def read_annotation(pvc: str, namespace: str, key: str, *, missing_ok: bool = True) -> str:
        assert (pvc, namespace, key) == identity
        assert not missing_ok
        return annotations.get(identity, "")

    def annotate(pvc: str, namespace: str, key: str, value: str) -> None:
        assert (pvc, namespace, key) == identity
        annotations[identity] = value

    k8s.get_pvc_annotation.side_effect = read_annotation
    k8s.annotate_pvc.side_effect = annotate

    def update(content: bytes) -> bool:
        payload.write_bytes(content)
        updater = _updater(k8s)
        if kind == "jobs":
            return updater.update_jobs([source])
        if kind == "templates":
            return updater.update_templates([source])
        return updater.update_ztp(
            [ZTPImageSource(platform="Cumulus Linux", version="5.13", path=payload)]
        )

    assert update(b"first")
    original_hash = annotations[identity]
    assert len(original_hash) == 64

    failed_call = k8s.wait_for_rollout if failure == "rollout" else k8s.exec_command
    failed_call.side_effect = RuntimeError("update interrupted")
    with pytest.raises(RuntimeError, match="update interrupted"):
        update(b"second")

    failed_call.side_effect = None
    assert update(b"first")
    assert annotations == {identity: original_hash}
    assert not update(b"first")
    assert k8s.exec_command.call_count == 3
    assert k8s.release_lease.call_count == 4


@pytest.mark.parametrize("observed_hash", ["old-content", ""])
def test_failed_invalidation_prevents_content_replacement(
    tmp_path: Path, observed_hash: str
) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("VERSION = 2")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    # An empty read can also mean that the annotation could not be retrieved.
    k8s.get_pvc_annotation.return_value = observed_hash
    k8s.list_deployment_names.return_value = ["consumer"]
    k8s.annotate_pvc.side_effect = RuntimeError("PVC patch failed")

    with pytest.raises(RuntimeError, match="PVC patch failed"):
        _updater(k8s).update_templates([source])

    k8s.annotate_pvc.assert_called_once_with(
        TEMPLATES_PVC_NAME, "nv-config-manager", CONTENT_HASH_ANNOTATION, ""
    )
    k8s.exec_command.assert_not_called()
    k8s.restart_deployment_for_rollout.assert_not_called()
    k8s.release_lease.assert_called_once()


def test_failed_consumer_rollout_does_not_record_content_hash(tmp_path: Path) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.return_value = ["nv-config-manager-render"]
    k8s.wait_for_rollout.side_effect = RuntimeError("rollout failed")

    with pytest.raises(RuntimeError, match="rollout failed"):
        _updater(k8s).update_templates([source])

    k8s.restart_deployment_for_rollout.assert_called_once_with(
        "nv-config-manager-render", "nv-config-manager"
    )
    k8s.annotate_pvc.assert_called_once_with(
        TEMPLATES_PVC_NAME, "nv-config-manager", CONTENT_HASH_ANNOTATION, ""
    )


def test_failed_content_swap_does_not_restart_consumers(tmp_path: Path) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.return_value = ["nv-config-manager-render"]
    updater = _updater(k8s)
    k8s.exec_command.side_effect = RuntimeError("swap failed")

    with pytest.raises(RuntimeError, match="swap failed"):
        updater.update_templates([source])

    k8s.restart_deployment_for_rollout.assert_not_called()
    k8s.annotate_pvc.assert_called_once_with(
        TEMPLATES_PVC_NAME, "nv-config-manager", CONTENT_HASH_ANNOTATION, ""
    )


def test_lease_failure_before_swap_does_not_replace_content_or_restart_consumers(
    tmp_path: Path,
) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.return_value = ["nv-config-manager-render"]
    updater = _updater(k8s)
    renewer = MagicMock()
    renewer.__enter__.return_value = renewer
    renewer.ensure_healthy.side_effect = RuntimeError("lease lost")

    with (
        patch("nv_config_manager_installer.pvc_updater._LeaseRenewer", return_value=renewer),
        pytest.raises(RuntimeError, match="lease lost"),
    ):
        updater.update_templates([source])

    k8s.exec_command.assert_not_called()
    k8s.restart_deployment_for_rollout.assert_not_called()
    k8s.annotate_pvc.assert_not_called()


@pytest.mark.parametrize("lost_after", ["invalidation", "swap"])
def test_lease_failure_prevents_checksum_commit(tmp_path: Path, lost_after: str) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.get_pvc_annotation.return_value = "old-content"
    k8s.list_deployment_names.return_value = ["nv-config-manager-render"]
    updater = _updater(k8s)
    renewer = MagicMock()
    renewer.__enter__.return_value = renewer

    def lose_lease(*_args: object) -> None:
        renewer.ensure_healthy.side_effect = RuntimeError("lease lost")

    if lost_after == "invalidation":
        k8s.annotate_pvc.side_effect = lose_lease
    else:
        k8s.exec_command.side_effect = lose_lease

    with (
        patch("nv_config_manager_installer.pvc_updater._LeaseRenewer", return_value=renewer),
        pytest.raises(RuntimeError, match="lease lost"),
    ):
        updater.update_templates([source])

    if lost_after == "invalidation":
        k8s.exec_command.assert_not_called()
    else:
        k8s.exec_command.assert_called_once()
    k8s.restart_deployment_for_rollout.assert_not_called()
    k8s.annotate_pvc.assert_called_once_with(
        TEMPLATES_PVC_NAME, "nv-config-manager", CONTENT_HASH_ANNOTATION, ""
    )


def test_lease_renewer_retries_a_transient_failure() -> None:
    k8s = MagicMock()
    k8s.renew_lease.side_effect = [OSError("temporary failure"), None]
    renewer = _LeaseRenewer(k8s, "lease", "namespace", "holder", 12)
    stop_event = MagicMock()
    stop_event.wait.side_effect = [False, False, True]
    renewer._stop_event = stop_event

    with patch(
        "nv_config_manager_installer.pvc_updater.time.monotonic",
        side_effect=[0.0, 1.0, 2.0],
    ):
        renewer._run()

    assert k8s.renew_lease.call_count == 2
    renewer.ensure_healthy()


def test_update_fails_before_loading_when_another_run_holds_the_pvc_lease(tmp_path: Path) -> None:
    source = tmp_path / "templates"
    source.mkdir()
    (source / "plugin.py").write_text("PLUGIN = True\n")
    k8s = MagicMock()
    k8s.pvc_exists.return_value = True
    k8s.acquire_lease.side_effect = RuntimeError("another update is already in progress")

    with pytest.raises(RuntimeError, match="already in progress"):
        _updater(k8s).update_templates([source])

    k8s.create_loader_pod.assert_not_called()
    k8s.release_lease.assert_not_called()


def test_rejects_tar_archive_with_path_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "unsafe.tar"
    with tarfile.open(archive, "w") as contents:
        info = tarfile.TarInfo("../outside")
        info.size = 0
        contents.addfile(info)

    with pytest.raises(ValueError, match="unsafe path"):
        _safe_extract(archive, tmp_path / "staging")


@pytest.mark.parametrize("kind", ["jobs", "templates"])
def test_archive_uses_the_same_exclusions_as_a_directory(tmp_path: Path, kind: str) -> None:
    source = tmp_path / "plugin"
    for name in ("main.py", "tests/test_main.py", "__pycache__/main.pyc", ".venv/config"):
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(name)
    # Excluded entries are never extracted, so the links in a virtualenv are harmless.
    (source / ".venv" / "python").symlink_to("/usr/bin/python3")
    archive = tmp_path / "plugin.tar.gz"
    with tarfile.open(archive, "w:gz") as contents:
        contents.add(source, arcname="plugin")

    staged: list[list[str]] = []

    def capture(staging: Path, _tarball: Path) -> None:
        staged.append(
            sorted(p.relative_to(staging).as_posix() for p in staging.rglob("*") if p.is_file())
        )

    with patch("nv_config_manager_installer.pvc_updater._make_tarball", side_effect=capture):
        for path in (source, archive):
            k8s = MagicMock()
            k8s.pvc_exists.return_value = True
            k8s.get_pvc_annotation.return_value = "old-content"
            k8s.list_deployment_names.return_value = ["consumer"]
            getattr(_updater(k8s), f"update_{kind}")([path])

    assert staged[0] == staged[1]
    assert "plugin/main.py" in staged[1]
    assert "plugin/tests/test_main.py" not in staged[1]


def test_archive_without_content_does_not_touch_the_pvc(tmp_path: Path) -> None:
    archive = tmp_path / "empty.tar.gz"
    with tarfile.open(archive, "w:gz"):
        pass
    k8s = MagicMock()

    with pytest.raises(ValueError, match="no files to upload"):
        _updater(k8s).update_templates([archive])

    assert k8s.mock_calls == []


def test_pvc_content_replacement_stages_then_replaces_live_content(tmp_path: Path) -> None:
    live = tmp_path / "jobs"
    live.mkdir()
    (live / "old.py").write_text("old\n")
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "new.py").write_text("new\n")
    tarball = tmp_path / "content.tar.gz"
    _make_tarball(staged, tarball)
    command = _replace_pvc_content_command(str(live), "").replace(
        "/tmp/content.tar.gz", str(tarball)
    )

    subprocess.run(["sh", "-c", command], check=True)

    assert not (live / "old.py").exists()
    assert (live / "new.py").read_text() == "new\n"
    assert not (live / ".nvcm-pvc-updater-staging").exists()
    assert not (live / ".nvcm-pvc-updater-backup").exists()


def test_ztp_content_replacement_publishes_manifest_last(tmp_path: Path) -> None:
    live = tmp_path / "ztp"
    old_image = live / "cumulus-linux" / "5.12.0" / "old.bin"
    old_image.parent.mkdir(parents=True)
    old_image.write_bytes(b"old")
    (live / "manifest.json").write_text(
        json.dumps({"generation": "old", "images": [{"path": "cumulus-linux/5.12.0/old.bin"}]})
    )

    staged = tmp_path / "staged"
    new_image = staged / "cumulus-linux" / "5.13.0" / "new.bin"
    new_image.parent.mkdir(parents=True)
    new_image.write_bytes(b"new")
    (staged / "manifest.json").write_text(
        json.dumps({"generation": "new", "images": [{"path": "cumulus-linux/5.13.0/new.bin"}]})
    )
    tarball = tmp_path / "content.tar.gz"
    _make_tarball(staged, tarball)
    command = _replace_ztp_pvc_content_command(str(live)).replace(
        "/tmp/content.tar.gz", str(tarball)
    )

    real_mv = shutil.which("mv")
    assert real_mv is not None
    observed = tmp_path / "manifest-last-observed"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_mv = fake_bin / "mv"
    fake_mv.write_text(
        f'''#!/bin/sh
if [ "$#" -eq 3 ] && [ "$1" = "-f" ]; then
    case "$2" in
        */manifest.json)
            test -f "$LIVE/cumulus-linux/5.13.0/new.bin" || exit 91
            grep -q '"generation": "old"' "$LIVE/manifest.json" || exit 92
            : > "$OBSERVED"
            ;;
    esac
fi
exec "{real_mv}" "$@"
'''
    )
    fake_mv.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "LIVE": str(live),
        "OBSERVED": str(observed),
    }

    subprocess.run(["sh", "-c", command], env=env, check=True)

    assert observed.exists()
    assert json.loads((live / "manifest.json").read_text())["generation"] == "new"
    assert (live / "cumulus-linux" / "5.13.0" / "new.bin").read_bytes() == b"new"
    assert not old_image.exists()
    assert not (live / ".nvcm-pvc-updater-staging").exists()
    assert not (live / ".nvcm-pvc-updater-desired").exists()


def test_pvc_content_replacement_preserves_live_content_when_validation_fails(
    tmp_path: Path,
) -> None:
    live = tmp_path / "jobs"
    live.mkdir()
    (live / "old.py").write_text("old\n")
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "new.py").write_text("new\n")
    tarball = tmp_path / "content.tar.gz"
    _make_tarball(staged, tarball)
    command = _replace_pvc_content_command(str(live), "false").replace(
        "/tmp/content.tar.gz", str(tarball)
    )

    with pytest.raises(subprocess.CalledProcessError):
        subprocess.run(["sh", "-c", command], check=True)

    assert (live / "old.py").read_text() == "old\n"
    assert not (live / "new.py").exists()


def test_pvc_content_replacement_rolls_back_when_a_move_fails(tmp_path: Path) -> None:
    live = tmp_path / "jobs"
    live.mkdir()
    (live / "old-a.py").write_text("old a\n")
    (live / "old-b.py").write_text("old b\n")
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "new.py").write_text("new\n")
    tarball = tmp_path / "content.tar.gz"
    _make_tarball(staged, tarball)
    command = _replace_pvc_content_command(str(live), "").replace(
        "/tmp/content.tar.gz", str(tarball)
    )

    real_mv = shutil.which("mv")
    assert real_mv is not None
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_mv = fake_bin / "mv"
    fake_mv.write_text(
        f'#!/bin/sh\ncase "$1" in\n  *old-b.py) exit 1 ;;\nesac\nexec "{real_mv}" "$@"\n'
    )
    fake_mv.chmod(0o755)
    env = {**os.environ, "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"}

    result = subprocess.run(["sh", "-c", command], env=env, check=False)

    assert result.returncode != 0
    assert (live / "old-a.py").read_text() == "old a\n"
    assert (live / "old-b.py").read_text() == "old b\n"
    assert not (live / "new.py").exists()
    assert not (live / ".nvcm-pvc-updater-staging").exists()
    assert not (live / ".nvcm-pvc-updater-backup").exists()
