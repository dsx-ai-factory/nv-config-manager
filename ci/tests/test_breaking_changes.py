# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
"""Run the breaking-change report against small Git histories."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "check-breaking-changes.py"

NAUTOBOT_CONFIG = "components/nautobot/nautobot_config.py"
CONFIGMAP = "deploy/helm/templates/_nautobot-configmap-data.tpl"
VALUES = "deploy/helm/values.yaml"
SPEC = "docs/api-specs/render.openapi.json"

BASE_FILES = {
    NAUTOBOT_CONFIG: 'PLUGINS = [\n    "nv_config_manager",\n    "nautobot_firewall_models",\n]\n',
    CONFIGMAP: 'NAUTOBOT_PLUGINS: "nv_config_manager,nautobot_firewall_models"\n',
    VALUES: "global:\n  images:\n    ui:\n      tag: v1\n      pullPolicy: IfNotPresent\nui:\n  replicas: 1\n",
    SPEC: '{"openapi": "3.1.0", "paths": {}}\n',
}

FAKE_OASDIFF = """
import json
import os
import sys

with open(os.environ["FAKE_OASDIFF_CALL"], "w", encoding="utf-8") as handle:
    json.dump(
        {"argv": sys.argv[1:], "cwd": os.getcwd(), "config": os.environ.get("OASDIFF_CONFIG")},
        handle,
    )
with open(os.environ["FAKE_OASDIFF_OUTPUT"], encoding="utf-8") as handle:
    sys.stdout.write(handle.read())
sys.exit(int(os.environ.get("FAKE_OASDIFF_EXIT", "0")))
"""

GIT_LOCATION_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_WORK_TREE",
    }
)

Git = Callable[..., str]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = make_git(repo)
    git("init", "--quiet", "-b", "main")
    git("config", "user.name", "Breaking Test")
    git("config", "user.email", "breaking-test@example.invalid")
    write(repo, BASE_FILES)
    commit(repo, "Base")
    git("tag", "base")
    return repo


@pytest.fixture
def fake_oasdiff(tmp_path: Path) -> Callable[[object, int], dict[str, str]]:
    stub = tmp_path / "fake_oasdiff.py"
    stub.write_text(FAKE_OASDIFF, encoding="utf-8")
    output = tmp_path / "oasdiff.json"

    def configure(changes: object, exit_code: int = 0) -> dict[str, str]:
        output.write_text(json.dumps(changes), encoding="utf-8")
        return {
            "OASDIFF": shlex.join([sys.executable, str(stub)]),
            "FAKE_OASDIFF_OUTPUT": str(output),
            "FAKE_OASDIFF_EXIT": str(exit_code),
            "FAKE_OASDIFF_CALL": str(tmp_path / "oasdiff-call.json"),
        }

    return configure


def make_git(repo: Path) -> Git:
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
            cwd=repo,
            text=True,
            # Keep fixture commands in the temporary repository.
            env={k: v for k, v in os.environ.items() if k not in GIT_LOCATION_VARIABLES},
        ).strip()

    return git


def write(repo: Path, files: dict[str, str | None]) -> None:
    for name, content in files.items():
        path = repo / name
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def commit(repo: Path, message: str) -> None:
    git = make_git(repo)
    git("add", "--all")
    git("commit", "--quiet", "--allow-empty", "-m", message)


def run(
    repo: Path, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GITHUB_") and key != "OASDIFF"
    }
    environment.update(env or {})
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        env=environment,
        check=False,
    )


def test_unchanged_tree_reports_nothing(repo: Path) -> None:
    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == 0, result.stderr
    assert "No breaking changes detected." in result.stdout


@pytest.fixture
def git_only_path(tmp_path: Path) -> dict[str, str]:
    """Return a PATH that contains Git and nothing else, so no oasdiff or Go."""
    bin_dir = tmp_path / "git-only-bin"
    bin_dir.mkdir()
    git = shutil.which("git")
    assert git is not None
    (bin_dir / "git").symlink_to(git)
    return {"PATH": str(bin_dir)}


def test_unchanged_specs_do_not_need_oasdiff(repo: Path, git_only_path: dict[str, str]) -> None:
    write(repo, {VALUES: BASE_FILES[VALUES] + "added: true\n"})

    result = run(repo, "--base", "base", "--fail-on-breaking", env=git_only_path)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Note:" not in result.stdout


def test_changed_specs_without_oasdiff_are_incomplete(
    repo: Path, git_only_path: dict[str, str]
) -> None:
    write(repo, {SPEC: '{"openapi": "3.1.0", "paths": {"/v1/x": {}}}\n'})

    result = run(repo, "--base", "base", "--fail-on-breaking", env=git_only_path)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "Note: OpenAPI specifications were not compared" in result.stdout


def test_removed_app_and_values_keys_are_reported(repo: Path) -> None:
    write(
        repo,
        {
            NAUTOBOT_CONFIG: 'PLUGINS = [\n    "nv_config_manager",\n    "nautobot_new_app",\n]\n',
            CONFIGMAP: 'NAUTOBOT_PLUGINS: "nv_config_manager,nautobot_new_app"\n',
            VALUES: "global:\n  images: {}\nui:\n  replicas: 1\n  added: true\n",
        },
    )

    result = run(repo, "--base", "base")

    assert result.returncode == 0, result.stderr
    lines = [line for line in result.stdout.splitlines() if line.startswith("BREAKING")]
    assert len(lines) == 2, result.stdout
    assert any(NAUTOBOT_CONFIG in line and "`nautobot_firewall_models`" in line for line in lines)
    assert any(CONFIGMAP in line and "`nautobot_firewall_models`" in line for line in lines)
    # Helm removals are possibly breaking, only the top-most removed key is
    # reported, and additions are ignored.
    possible = [line for line in result.stdout.splitlines() if line.startswith("POSSIBLY")]
    assert len(possible) == 1, result.stdout
    assert "`global.images.ui` was removed from the defaults" in possible[0]
    assert "nautobot_new_app" not in result.stdout
    assert "ui.added" not in result.stdout


def test_fail_on_breaking_sets_the_exit_status(repo: Path) -> None:
    write(repo, {VALUES: "ui:\n  replicas: 1\n"})
    assert run(repo, "--base", "base", "--fail-on-breaking").returncode == 0

    write(repo, {CONFIGMAP: 'NAUTOBOT_PLUGINS: "nv_config_manager"\n'})
    assert run(repo, "--base", "base").returncode == 0
    result = run(repo, "--base", "base", "--fail-on-breaking")
    assert result.returncode == 1
    assert "Breaking changes were found" in result.stderr


def test_openapi_levels_and_removed_specs(
    repo: Path, fake_oasdiff: Callable[[object, int], dict[str, str]]
) -> None:
    write(
        repo,
        {
            SPEC: '{"openapi": "3.1.0", "paths": {"/v1/x": {}}}\n',
            "docs/api-specs/old.openapi.json": "{}\n",
        },
    )
    commit(repo, "Add a spec to remove")
    make_git(repo)("tag", "--force", "base")
    write(
        repo,
        {
            SPEC: '{"openapi": "3.1.0", "paths": {}}\n',
            "docs/api-specs/old.openapi.json": None,
        },
    )
    env = fake_oasdiff(
        [
            {"level": 3, "operation": "GET", "path": "/v1/x", "text": "API path removed"},
            {"level": 2, "operation": "GET", "path": "/v1/y", "text": "response may change"},
            {"level": 1, "operation": "GET", "path": "/v1/z", "text": "informational"},
        ],
        0,
    )

    (repo / ".oasdiff.yaml").write_text("err-ignore: ignore.txt\n", encoding="utf-8")
    result = run(repo, "--base", "base", env={**env, "OASDIFF_CONFIG": str(repo / "x.yaml")})

    assert result.returncode == 0, result.stderr
    assert (
        "BREAKING: OpenAPI: docs/api-specs/old.openapi.json: The API specification was removed."
        in result.stdout
    )
    assert f"BREAKING: OpenAPI: {SPEC}: `GET /v1/x`: API path removed" in result.stdout
    assert f"POSSIBLY BREAKING: OpenAPI: {SPEC}: `GET /v1/y`: response may change" in result.stdout
    assert "informational" not in result.stdout
    call = json.loads(Path(env["FAKE_OASDIFF_CALL"]).read_text(encoding="utf-8"))
    assert "--allow-external-refs=false" in call["argv"]
    assert Path(call["cwd"]).resolve() != repo.resolve()
    assert call["config"] is None


def test_oasdiff_failure_fails_only_enforced_runs(
    repo: Path, fake_oasdiff: Callable[[object, int], dict[str, str]]
) -> None:
    write(repo, {SPEC: '{"openapi": "3.1.0", "paths": {"/v1/x": {}}}\n'})
    env = fake_oasdiff("not json", 2)

    report_only = run(repo, "--base", "base", env=env)
    assert report_only.returncode == 0, report_only.stderr
    assert f"Note: oasdiff could not compare `{SPEC}`" in report_only.stdout

    enforced = run(repo, "--base", "base", "--fail-on-breaking", env=env)
    assert enforced.returncode == 2
    assert "Some comparisons did not complete" in enforced.stderr


@pytest.mark.parametrize(
    "config,configmap,removed",
    [
        (
            'PLUGINS: list[str] = [\n    "nv_config_manager",\n    "nautobot_firewall_models",\n]\n',
            "NAUTOBOT_PLUGINS: 'nv_config_manager,nautobot_firewall_models'\n",
            False,
        ),
        (
            'PLUGINS: list[str] = ["nv_config_manager"]\n',
            "NAUTOBOT_PLUGINS: 'nv_config_manager'\n",
            True,
        ),
        (
            'PLUGINS = ["nv_config_manager", "nautobot_firewall_models"]\n',
            "NAUTOBOT_PLUGINS: nv_config_manager,nautobot_firewall_models  # enabled apps\n",
            False,
        ),
    ],
)
def test_app_lists_accept_equivalent_syntax(
    repo: Path, config: str, configmap: str, removed: bool
) -> None:
    write(repo, {NAUTOBOT_CONFIG: config, CONFIGMAP: configmap})

    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == (1 if removed else 0), result.stdout + result.stderr
    assert ("`nautobot_firewall_models` was removed" in result.stdout) is removed
    assert result.stdout.count("`nautobot_firewall_models` was removed") == (2 if removed else 0)


def test_unparsable_app_list_is_incomplete_not_removed(repo: Path) -> None:
    write(repo, {CONFIGMAP: "NAUTOBOT_PLUGINS: {{ .Values.plugins }}\n"})

    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == 2
    assert "was removed" not in result.stdout
    assert f"Note: The Nautobot app list in `{CONFIGMAP}` could not be parsed." in result.stdout


def test_unparsable_baseline_app_list_is_incomplete(repo: Path, tmp_path: Path) -> None:
    write(repo, {CONFIGMAP: "NAUTOBOT_PLUGINS: {{ .Values.plugins }}\n"})
    commit(repo, "Template the app list")
    make_git(repo)("tag", "--force", "base")
    write(repo, {CONFIGMAP: 'NAUTOBOT_PLUGINS: "nv_config_manager"\n'})
    output, markdown = tmp_path / "output", tmp_path / "report.md"

    result = run(
        repo,
        "--base",
        "base",
        "--markdown",
        str(markdown),
        env={"GITHUB_OUTPUT": str(output)},
    )

    assert result.returncode == 0, result.stderr
    assert (
        f"Note: The baseline Nautobot app list in `{CONFIGMAP}` could not be parsed."
        in result.stdout
    )
    assert "Comparison incomplete" in result.stdout
    assert output.read_text(encoding="utf-8") == "findings=0\nbreaking=false\nincomplete=true\n"
    assert "### ⚠️ Breaking-change check incomplete" in markdown.read_text(encoding="utf-8")
    assert run(repo, "--base", "base", "--fail-on-breaking").returncode == 2


def test_fail_on_incomplete_allows_breaking_but_not_incomplete(repo: Path) -> None:
    write(repo, {CONFIGMAP: 'NAUTOBOT_PLUGINS: "nv_config_manager"\n'})
    breaking = run(repo, "--base", "base", "--fail-on-incomplete")
    assert breaking.returncode == 0, breaking.stdout + breaking.stderr
    assert "BREAKING: Nautobot apps" in breaking.stdout

    write(repo, {CONFIGMAP: "NAUTOBOT_PLUGINS: {{ .Values.plugins }}\n"})
    incomplete = run(repo, "--base", "base", "--fail-on-incomplete")
    assert incomplete.returncode == 2
    assert "Some comparisons did not complete" in incomplete.stderr


def test_major_release_does_not_enforce_completeness(repo: Path) -> None:
    make_git(repo)("tag", "1.4.3", "base")
    write(repo, {CONFIGMAP: "NAUTOBOT_PLUGINS: {{ .Values.plugins }}\n"})
    commit(repo, "Template the app list")

    result = run(repo, "--release", "2.0.0-rc.1", "--head", "HEAD", "--fail-on-incomplete")

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Note: The Nautobot app list in `{CONFIGMAP}` could not be parsed." in result.stdout


def test_git_location_variables_are_ignored(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    git = make_git(other)
    git("init", "--quiet", "-b", "main")
    git("config", "user.name", "Other")
    git("config", "user.email", "other@example.invalid")
    write(other, {**BASE_FILES, VALUES: "unrelated: true\n"})
    commit(other, "Other repository")
    git("tag", "base")

    result = run(repo, "--base", "base", env={"GIT_DIR": str(other / ".git")})

    assert result.returncode == 0, result.stderr
    assert "No breaking changes detected." in result.stdout


def test_merge_base_ignores_later_base_branch_changes(repo: Path) -> None:
    git = make_git(repo)
    git("switch", "--quiet", "-c", "topic")
    git("switch", "--quiet", "main")
    write(repo, {VALUES: BASE_FILES[VALUES] + "newOnMain: true\n"})
    commit(repo, "Main adds a value")
    git("switch", "--quiet", "topic")

    assert "`newOnMain` was removed" in run(repo, "--base", "main").stdout
    result = run(repo, "--base", "main", "--merge-base")
    assert result.returncode == 0, result.stderr
    assert "No breaking changes detected." in result.stdout
    assert "merge base" in result.stdout


@pytest.mark.parametrize(
    "tags,release,expected_exit,expected_text",
    [
        (["1.4.2", "1.4.3"], "1.4.4-rc.1", 1, "Compared 1.4.3 with"),
        (["1.4.3"], "1.5.0", 1, "Compared 1.4.3 with"),
        (["1.4.3"], "2.0.0-rc.1", 0, "Compared 1.4.3 with"),
        (["1.4.5"], "1.4.4-rc.1", 0, "No stable release before 1.4.4-rc.1"),
    ],
)
def test_release_compares_with_the_previous_stable_tag(
    repo: Path, tags: list[str], release: str, expected_exit: int, expected_text: str
) -> None:
    git = make_git(repo)
    for tag in tags:
        git("tag", tag, "base")
    write(repo, {CONFIGMAP: 'NAUTOBOT_PLUGINS: "nv_config_manager"\n'})
    commit(repo, "Remove an app")

    result = run(repo, "--release", release, "--head", "HEAD", "--fail-on-breaking")

    assert result.returncode == expected_exit, result.stdout + result.stderr
    assert expected_text in result.stdout


def test_github_outputs(repo: Path, tmp_path: Path) -> None:
    removed = "\n".join(f"key{index}: {index}" for index in range(12))
    write(repo, {VALUES: BASE_FILES[VALUES] + removed + "\n"})
    commit(repo, "Add many values")
    make_git(repo)("tag", "--force", "base")
    write(repo, {VALUES: BASE_FILES[VALUES]})
    summary, output, markdown = tmp_path / "summary.md", tmp_path / "output", tmp_path / "report.md"

    result = run(
        repo,
        "--base",
        "base",
        "--markdown",
        str(markdown),
        env={
            "GITHUB_ACTIONS": "true",
            "GITHUB_STEP_SUMMARY": str(summary),
            "GITHUB_OUTPUT": str(output),
        },
    )

    assert result.returncode == 0, result.stderr
    assert (
        f"::warning file={VALUES},title=Possibly breaking change::Helm values: `key0` was removed"
        in result.stdout
    )
    assert output.read_text(encoding="utf-8") == "findings=12\nbreaking=false\nincomplete=false\n"
    report = markdown.read_text(encoding="utf-8")
    assert report == summary.read_text(encoding="utf-8")
    assert report.startswith("<!-- nv-config-manager-breaking-changes -->\n")
    assert "<summary><b>Possibly breaking</b> (12)</summary>" in report


def test_long_report_fits_in_a_pr_comment(repo: Path, tmp_path: Path) -> None:
    removed = "\n".join(f"{'k' * 1000}{index}: {index}" for index in range(150))
    write(repo, {VALUES: BASE_FILES[VALUES] + removed + "\n"})
    commit(repo, "Add many long values")
    make_git(repo)("tag", "--force", "base")
    write(repo, {VALUES: BASE_FILES[VALUES]})
    markdown = tmp_path / "report.md"

    result = run(repo, "--base", "base", "--markdown", str(markdown))

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("POSSIBLY BREAKING") == 150
    report = markdown.read_text(encoding="utf-8")
    assert len(report) <= 60000
    assert "<summary><b>Possibly breaking</b> (150)</summary>" in report
    assert "100 more are listed in the job log." in report


def test_unexpected_error_is_not_reported_as_breaking(
    repo: Path, fake_oasdiff: Callable[[object, int], dict[str, str]]
) -> None:
    write(repo, {SPEC: '{"openapi": "3.1.0", "paths": {"/v1/x": {}}}\n'})

    result = run(repo, "--base", "base", "--fail-on-breaking", env=fake_oasdiff([1], 0))

    assert result.returncode == 2, result.stdout
    assert "Traceback" in result.stderr


def test_long_note_fits_in_a_pr_comment(
    repo: Path, tmp_path: Path, fake_oasdiff: Callable[[object, int], dict[str, str]]
) -> None:
    write(repo, {SPEC: '{"openapi": "3.1.0", "paths": {"/v1/x": {}}}\n'})
    markdown = tmp_path / "report.md"

    result = run(
        repo, "--base", "base", "--markdown", str(markdown), env=fake_oasdiff("x" * 70000, 2)
    )

    assert result.returncode == 0, result.stderr
    assert "x" * 70000 in result.stdout
    report = markdown.read_text(encoding="utf-8")
    assert len(report) <= 60000
    assert "truncated; the job log has the full note" in report


@pytest.mark.parametrize(
    "base_config,head_config,expected_exit,expected_text",
    [
        # A later assignment replaces the list.
        (
            None,
            BASE_FILES[NAUTOBOT_CONFIG] + 'PLUGINS = ["nv_config_manager"]\n',
            1,
            "`nautobot_firewall_models` was removed",
        ),
        # A list that is not all string literals cannot be compared.
        (
            'PLUGINS = ["nv_config_manager", "nautobot_" + "firewall_models"]\n',
            'PLUGINS = ["nv_config_manager"]\n',
            2,
            "The baseline Nautobot app list",
        ),
        (
            None,
            BASE_FILES[NAUTOBOT_CONFIG] + 'PLUGINS.remove("nautobot_firewall_models")\n',
            2,
            f"The Nautobot app list in `{NAUTOBOT_CONFIG}` could not be parsed.",
        ),
        (
            None,
            BASE_FILES[NAUTOBOT_CONFIG] + 'if True:\n    PLUGINS = ["nv_config_manager"]\n',
            2,
            f"The Nautobot app list in `{NAUTOBOT_CONFIG}` could not be parsed.",
        ),
    ],
)
def test_plugins_list_must_be_read_completely(
    repo: Path, base_config: str | None, head_config: str, expected_exit: int, expected_text: str
) -> None:
    if base_config is not None:
        write(repo, {NAUTOBOT_CONFIG: base_config})
        commit(repo, "Change the baseline app list")
        make_git(repo)("tag", "--force", "base")
    write(repo, {NAUTOBOT_CONFIG: head_config})

    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == expected_exit, result.stdout + result.stderr
    assert expected_text in result.stdout


@pytest.mark.parametrize(
    "statement",
    [
        "PLUGINS[1:] = []\n",
        "del PLUGINS[1:]\n",
        'PLUGINS[1] += "_x"\n',
        'PLUGINS, OTHER = ["nv_config_manager"], 1\n',
        'PLUGINS += ["x"]\n',
        "del PLUGINS\n",
        'def trim():\n    global PLUGINS\n    PLUGINS = ["nv_config_manager"]\n',
        'def trim():\n    PLUGINS.remove("nautobot_firewall_models")\n',
        # A comprehension target does not make the name local to the function.
        "def trim():\n    unused = [PLUGINS for PLUGINS in ()]\n    PLUGINS.clear()\n",
        # Defaults and decorators run in the enclosing scope.
        "def helper(PLUGINS=PLUGINS.clear()):\n    pass\n",
        "@PLUGINS.append\ndef helper(PLUGINS):\n    pass\n",
        "def outer():\n    PLUGINS = []\n\n    def inner():\n        global PLUGINS\n"
        "        PLUGINS = []\n",
    ],
)
def test_other_changes_to_plugins_are_incomplete(repo: Path, statement: str) -> None:
    write(repo, {NAUTOBOT_CONFIG: BASE_FILES[NAUTOBOT_CONFIG] + statement})

    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == 2, result.stdout + result.stderr
    assert f"The Nautobot app list in `{NAUTOBOT_CONFIG}` could not be parsed." in result.stdout


@pytest.mark.parametrize(
    "statement",
    [
        "def helper():\n    PLUGINS = []\n    return PLUGINS\n",
        "def helper(PLUGINS):\n    PLUGINS.clear()\n",
        "ENABLED = len(PLUGINS)\n",
    ],
)
def test_local_names_and_reads_do_not_affect_the_app_list(repo: Path, statement: str) -> None:
    write(repo, {NAUTOBOT_CONFIG: BASE_FILES[NAUTOBOT_CONFIG] + statement})

    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "No breaking changes detected." in result.stdout


def test_failed_git_read_is_an_error_not_a_missing_file(repo: Path) -> None:
    git = make_git(repo)
    blob = git("rev-parse", f"base:{SPEC}")
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    write(repo, {SPEC: '{"openapi": "3.1.0", "paths": {"/v1/x": {}}}\n'})

    result = run(repo, "--base", "base", "--fail-on-breaking")

    assert result.returncode == 2, result.stdout
    assert f"error: git show base:{SPEC} failed" in result.stderr


def test_invalid_base_is_an_error(repo: Path) -> None:
    result = run(repo, "--base", "does-not-exist")

    assert result.returncode == 2
    assert "error:" in result.stderr
