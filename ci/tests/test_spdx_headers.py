# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Exercise the header checker through its pre-commit and CI entry points."""

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from mako.template import Template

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


@pytest.mark.parametrize(
    ("relative", "missing", "licensed"),
    [
        ("page.j2", "unlicensed template\n", f"{{#\n{COPYRIGHT}\n{LICENSE}\n#}}template\n"),
        (
            "build/app.Dockerfile",
            "# syntax=docker/dockerfile:1\nFROM scratch\n",
            f"# syntax=docker/dockerfile:1\n# {COPYRIGHT}\n# {LICENSE}\nFROM scratch\n",
        ),
    ],
)
def test_staged_check_reads_index(
    tmp_path: Path, relative: str, missing: str, licensed: str
) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    local_checker = scripts / CHECKER.name
    shutil.copyfile(CHECKER, local_checker)
    path = tmp_path / relative
    path.parent.mkdir(exist_ok=True)
    path.write_text(missing, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", relative], check=True)
    path.write_text(licensed, encoding="utf-8")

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
    assert f"{relative}: expected leading" in staged.stdout
    assert working.returncode == 0
    assert "Checked SPDX headers in 1 source files" in working.stdout

    path.unlink()
    deleted = subprocess.run(
        [sys.executable, str(local_checker)], capture_output=True, text=True, check=False
    )
    assert deleted.returncode == 0
    assert "(0 findings)" in deleted.stdout


@pytest.mark.parametrize(
    ("checker_exists", "runner_name"),
    [(False, "uv"), (True, "uv"), (True, "python3"), (True, None)],
)
def test_installed_hook_uses_compatible_python(
    tmp_path: Path, checker_exists: bool, runner_name: str | None
) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    if checker_exists:
        script = tmp_path / "scripts" / CHECKER.name
        script.parent.mkdir()
        script.touch()
    for command in ("bash", "git"):
        executable = shutil.which(command)
        assert executable is not None
        (tmp_path / command).symlink_to(executable)
    if runner_name:
        runner = tmp_path / runner_name
        runner.write_text(
            '#!/bin/sh\n[ "$1" != "-c" ] || exit 0\nprintf "%s\\n" "$@" > runner-args\n',
            encoding="utf-8",
        )
        runner.chmod(0o755)
    hook = CHECKER.with_name("hooks") / "pre-commit"
    result = subprocess.run(
        ["bash", str(hook)],
        cwd=tmp_path,
        env={
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "PATH": str(tmp_path),
        },
        capture_output=True,
        check=False,
        text=True,
    )
    args = tmp_path / "runner-args"
    if runner_name is None:
        assert result.returncode == 1
        assert "SPDX header checks require uv or Python 3.9 or newer." in result.stderr
        assert not args.exists()
        return
    assert result.returncode == 0, result.stderr
    if checker_exists:
        expected = ["scripts/check_spdx_headers.py", "--staged"]
        if runner_name == "uv":
            expected = ["run", "--no-project", "python", *expected]
        assert args.read_text().splitlines() == expected
    else:
        assert not args.exists()


def test_generated_alembic_migration_passes_spdx_check() -> None:
    template = CHECKER.parents[1] / "db/migrations/script.py.mako"
    migration = Template(filename=str(template)).render(
        message="example migration",
        up_revision="123",
        down_revision=None,
        create_date=datetime(2026, 1, 1),
        imports="",
        branch_labels=None,
        depends_on=None,
        upgrades="",
        downgrades="",
        comma=str,
    )
    result = subprocess.run(
        [sys.executable, str(CHECKER), "--stdin", "db/migrations/versions/123_example.py"],
        input=migration,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert '"""example migration' in migration
