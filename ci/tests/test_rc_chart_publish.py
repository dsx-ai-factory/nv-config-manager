# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Verify RC chart promotion stays independent of secondary destinations."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".gitlab/ci/scripts"


def test_promotion_chart_waits_for_rc_images_only() -> None:
    release = yaml.safe_load((ROOT / ".gitlab/ci/release.yml").read_text())
    jobs = yaml.safe_load((ROOT / ".gitlab/ci/deploy-main-test-envs.yml").read_text())
    assert {need["job"] for need in release["helm-publish-rc-promotion"]["needs"]} == {
        "release-version",
        "update-version",
    }
    assert {need["job"] for need in jobs[".rc-promote-button"]["needs"]} == {
        "update-version",
        "helm-publish-rc-promotion",
    }
    for name in ["helm-publish-rc-promotion", "publish-images-release", "helm-publish-release"]:
        assert "$NVCM_CHART_REPO =~ " in release[name]["rules"][0]["if"]
    assert "$NVCM_CHART_REPO =~ " in jobs[".rc-promote-button"]["rules"][0]["if"]
    for name in ["publish-images-release", "helm-publish-release"]:
        assert release[name]["rules"][0]["allow_failure"] is True
        assert "allow_failure" not in release[name]["rules"][1]


@pytest.mark.parametrize(
    ("scope", "repo", "targets"),
    [
        ("promotion", "org/team", ["org/team"]),
        ("secondary", "org/team", ["other/team"]),
        ("all", "org/team", ["other/team", "org/team"]),
        ("promotion", "missing/team", []),
    ],
)
def test_chart_publish_scope(tmp_path: Path, scope: str, repo: str, targets: list[str]) -> None:
    bash = subprocess.run(
        [
            "bash",
            "-c",
            "(( BASH_VERSINFO[0] > 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] >= 3) ))",
        ],
        check=False,
    )
    if bash.returncode:
        pytest.skip("chart publishing uses Bash 4.3 or later")

    ngc = tmp_path / "ngc-cli/ngc"
    ngc.parent.mkdir()
    ngc.write_text(
        '#!/bin/sh\nfor arg; do target="$arg"; done\nprintf "%s\\n" "$target" >> "$HOME/pushes"\n'
    )
    ngc.chmod(0o700)
    yq = tmp_path / "yq"
    yq.write_text("#!/bin/sh\nprintf 'UPLOAD_COMPLETE\\n'\n")
    yq.chmod(0o700)

    run = subprocess.run(
        ["bash", str(SCRIPTS / "publish_chart_targets.sh"), "example.tgz", "1.2.3-rc.1", "example"],
        cwd=tmp_path,
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "NVCM_CHART_PUBLISH_SCOPE": scope,
            "NVCM_CHART_REPO": f"https://helm.ngc.nvidia.com/{repo}",
            "NVCM_CHART_TARGETS": "ngc|other/team|SECONDARY_KEY\nngc|org/team|PROMOTION_KEY",
            "SECONDARY_KEY": "" if scope == "promotion" else "fake-secondary",
            "PROMOTION_KEY": "" if scope == "secondary" else "fake-promotion",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    if not targets:
        assert run.returncode != 0
        assert "No NGC chart publish target matches" in run.stderr
        assert not (tmp_path / "pushes").exists()
        return
    assert run.returncode == 0, run.stdout + run.stderr
    assert (tmp_path / "pushes").read_text().splitlines() == [
        f"{target}/example:1.2.3-rc.1" for target in targets
    ]
