# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Exercise the header checker through its pre-commit and CI entry points."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).resolve().parents[2] / "scripts/check_spdx_headers.py"
COPYRIGHT = (
    "SPDX-FileCopyrightText: Copyright (c) 2026 "
    "NVIDIA CORPORATION & AFFILIATES. All rights reserved."
)
LICENSE = "SPDX-License-Identifier: Apache-2.0"


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("scripts/tool", f"#!/bin/sh\n# {COPYRIGHT}\n# {LICENSE}\nprintf hello\n"),
        ("build/app.Dockerfile", f"# syntax=docker/dockerfile:1\n# {COPYRIGHT}\n# {LICENSE}\n"),
        ("docs/test.mdx", f"---\ntitle: Test\n---\n\n{{/*\n{COPYRIGHT}\n{LICENSE}\n*/}}\n"),
        ("page.j2", f"{{#\n{COPYRIGHT}\n{LICENSE}\n#}}output"),
        ("components/app/templates/view.html", f"{{# {COPYRIGHT} #}}{{# {LICENSE} #}}"),
        (
            "components/app/templates/page.html",
            f'{{% extends "base.html" %}}\n{{% comment %}}\n{COPYRIGHT}\n{LICENSE}\n'
            "{% endcomment %}\n{% block body %}Content{% endblock %}",
        ),
        (
            "components/app/templates/partial.html",
            f"{{% comment %}}\n{COPYRIGHT}\n{LICENSE}\n{{% endcomment %}}\n<div>Content</div>",
        ),
        (
            "deploy/helm/templates/view.yaml",
            f"{{{{/*\n{COPYRIGHT}\n{LICENSE}\n*/ -}}}}\napiVersion: v1",
        ),
        (
            "deploy/helm/templates/view.yaml",
            f"{{{{/*\n{COPYRIGHT}\n{LICENSE}\n*/}}}}apiVersion: v1",
        ),
    ],
)
def test_accepts_source_comments(path: str, text: str) -> None:
    result = subprocess.run(
        [sys.executable, str(CHECKER), "--stdin", path], input=text, text=True, check=False
    )
    assert result.returncode == 0


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("docs/test.mdx", f"---\ntitle: Test\n---\n# Heading\n{{/*\n{COPYRIGHT}\n{LICENSE}\n*/}}"),
        ("page.j2", f"{{#\n{COPYRIGHT}\n{LICENSE}\n"),
        ("deploy/helm/templates/view.yaml", f"# {COPYRIGHT}\n# {LICENSE}\napiVersion: v1"),
        (
            "deploy/helm/templates/view.yaml",
            f"{{{{/*\n{COPYRIGHT}\n{LICENSE}\n*/-}}}}\napiVersion: v1",
        ),
        ("bindings/go/config-store/manual.go", "package configstore\n"),
    ],
)
def test_rejects_nonleading_or_invalid_comments(path: str, text: str) -> None:
    result = subprocess.run(
        [sys.executable, str(CHECKER), "--stdin", path], input=text, text=True, check=False
    )
    assert result.returncode == 1


def test_staged_check_reads_index(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    local_checker = scripts / CHECKER.name
    shutil.copyfile(CHECKER, local_checker)
    path = tmp_path / "page.j2"
    path.write_text("unlicensed template\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "page.j2"], check=True)
    path.write_text(f"{{#\n{COPYRIGHT}\n{LICENSE}\n#}}template\n", encoding="utf-8")

    staged = subprocess.run(
        [sys.executable, str(local_checker), "--staged"],
        capture_output=True,
        text=True,
        check=False,
    )
    working = subprocess.run(
        [sys.executable, str(local_checker)], capture_output=True, text=True, check=False
    )
    assert staged.returncode == 1
    assert "page.j2: expected leading" in staged.stdout
    assert working.returncode == 0
