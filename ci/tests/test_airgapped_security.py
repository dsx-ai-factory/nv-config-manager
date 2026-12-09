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
"""Airgapped downloads enforce host tooling and verify Python before extraction."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

_POLICY = Path(__file__).resolve().parents[2] / "deploy/helm/files/python-tooling.sh"
_SCRIPT = Path(__file__).resolve().parents[2] / "deploy/airgapped/create-airgapped.sh"
_RUNTIME_HASHES = _SCRIPT.with_name("python-runtimes.sha256")


def _shell_function(name: str) -> str:
    return (
        name
        + "() {"
        + (_SCRIPT.read_text() + _SCRIPT.with_name("installer-packaging.sh").read_text())
        .split(name + "() {", 1)[1]
        .split("\n}\n", 1)[0]
        + "\n}\n"
    )


def _download_python(
    tmp_path: Path, triple: str, failure: str = ""
) -> tuple[subprocess.CompletedProcess[str], Path]:
    archive = tmp_path / "fixture.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(
            "python/README" if failure == "missing-binary" else "python/bin/python3"
        )
        payload = b"#!/bin/sh\nexit 0\n"
        info.size = len(payload)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(payload))
    if failure == "invalid-archive":
        archive.write_bytes(b"not a tar archive")
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    if failure == "checksum":
        archive.write_bytes(b"tampered archive")
    filename = next(
        line.split()[1]
        for line in _RUNTIME_HASHES.read_text().splitlines()
        if not line.startswith("#") and f"-{triple}-" in line
    )
    (tmp_path / "python-runtimes.sha256").write_text(
        "" if failure == "missing-checksum" else f"{checksum}  {filename}\n"
    )
    driver = r"""
set -eu
log_info() { :; }
log_success() { :; }
log_error() { echo "$*" >&2; }
curl() {
    printf '%s\n' "$4" > "$PYTHON_TEST_URL"
    [ "$PYTHON_TEST_FAILURE" != download ] || return 22
    cp "$PYTHON_TEST_ARCHIVE" "$3"
}
tar() {
    touch "$PYTHON_TEST_EXTRACTED"
    command tar "$@"
}
"""
    destination = tmp_path / "installer"
    destination.mkdir()
    result = subprocess.run(
        [
            "bash",
            "-c",
            driver
            + _shell_function("download_installer_python")
            + '\ndownload_installer_python "$1" "$2"\n',
            "test",
            str(destination),
            triple,
        ],
        env={
            **os.environ,
            "SCRIPT_DIR": str(tmp_path),
            "PYTHON_TEST_ARCHIVE": str(archive),
            "PYTHON_TEST_URL": str(tmp_path / "url"),
            "PYTHON_TEST_EXTRACTED": str(tmp_path / "extracted"),
            "PYTHON_TEST_FAILURE": failure,
        },
        capture_output=True,
        text=True,
    )
    return result, destination


@pytest.mark.parametrize(
    "triple",
    [
        "x86_64-unknown-linux-gnu",
        "aarch64-unknown-linux-gnu",
        "x86_64-apple-darwin",
        "aarch64-apple-darwin",
    ],
)
@pytest.mark.parametrize("corrupt", [False, True])
def test_python_checksum_is_verified_before_extraction(
    tmp_path: Path, triple: str, corrupt: bool
) -> None:
    result, destination = _download_python(tmp_path, triple, "checksum" if corrupt else "")
    assert (tmp_path / "url").read_text().strip() == (
        "https://github.com/astral-sh/python-build-standalone/releases/download/20261026/"
        f"cpython-3.13.18+20261026-{triple}-install_only_stripped.tar.gz"
    )
    if corrupt:
        assert result.returncode != 0
        assert "Python checksum verification failed" in result.stderr
        assert not (tmp_path / "extracted").exists()
        assert not (destination / "python" / triple).exists()
    else:
        assert result.returncode == 0, result.stderr
        binary = destination / "python" / triple / "python/bin/python3"
        assert binary.read_bytes() == b"#!/bin/sh\nexit 0\n"
        assert os.access(binary, os.X_OK)
    assert not list(destination.glob(".python-*"))


@pytest.mark.parametrize(
    "failure", ["missing-checksum", "download", "invalid-archive", "missing-binary"]
)
def test_python_download_fails_closed(tmp_path: Path, failure: str) -> None:
    triple = "x86_64-unknown-linux-gnu"
    result, destination = _download_python(tmp_path, triple, failure)
    assert result.returncode != 0
    assert not (destination / "python" / triple).exists()
    assert not list(destination.glob(".python-*"))
    if failure in {"missing-checksum", "download"}:
        assert not (tmp_path / "extracted").exists()
    if failure == "missing-checksum":
        assert not (tmp_path / "url").exists()


def test_pip_download_keeps_project_version_enforcement(tmp_path: Path) -> None:
    log = tmp_path / "uv-calls"
    driver = r"""
set -eu
uv() { printf '%s\n' "$*" > "$UV_TEST_CALLS"; }
"""
    driver += _POLICY.read_text() + "\n" + _shell_function("pip_download")
    result = subprocess.run(
        ["bash", "-c", driver + "\npip_download fixture.whl\n"],
        env={**os.environ, "REPO_ROOT": str(tmp_path), "UV_TEST_CALLS": str(log)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    pip_requirement = next(
        line.split("=", 1)[1].strip("'")
        for line in _POLICY.read_text().splitlines()
        if line.startswith("NVCM_PIP_REQUIREMENT=")
    )
    assert log.read_text().splitlines() == [
        f"run --project {tmp_path}/installer --no-sync --with {pip_requirement} python -m pip download fixture.whl"
    ]


@pytest.mark.parametrize(
    ("script", "example"),
    [
        (_SCRIPT, "--skopeo-binary PATH"),
        (
            _SCRIPT.parent / "manifests/load-airgapped-images.sh",
            "--ssh --ssh-user admin --ssh-key ~/.ssh/id_rsa",
        ),
    ],
)
def test_airgapped_help_uses_usage_block(script: Path, example: str) -> None:
    result = subprocess.run(
        ["bash", str(script), "--help"], check=True, capture_output=True, text=True
    )
    assert example in result.stdout
    assert "Usage:" in result.stdout
    assert "SPDX-" not in result.stdout
    assert "help:begin" not in result.stdout


def test_bundle_uses_upstream_skopeo_license(tmp_path: Path) -> None:
    binary = tmp_path / "skopeo"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    command = (
        """
set -eu
log_success() { :; }
log_warn() { :; }
log_error() { printf '%s\n' "$*" >&2; }
"""
        + _shell_function("copy_skopeo_tool")
        + "copy_skopeo_tool\n"
    )
    subprocess.run(
        ["bash", "-c", command],
        env={
            **os.environ,
            "BUILD_DIR": str(tmp_path / "bundle"),
            "INCLUDE_SKOPEO": "true",
            "REPO_ROOT": str(_SCRIPT.parents[2]),
            "SCRIPT_DIR": str(_SCRIPT.parent),
            "SKOPEO_BINARY": str(binary),
        },
        check=True,
    )
    output = tmp_path / "bundle/tools/skopeo/LICENSE.Apache-2.0.txt"
    assert output.read_bytes() == (_SCRIPT.parent / "notices/skopeo.txt").read_bytes()
    assert b"NVIDIA CORPORATION" not in output.read_bytes()
