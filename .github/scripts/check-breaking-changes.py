#!/usr/bin/env python3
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
"""Report changes that can break API clients or existing deployments.

The check compares a base Git revision with a head revision (or the working
tree) and reports:

- breaking OpenAPI changes in ``docs/api-specs`` (using oasdiff),
- Nautobot apps removed from the bundled image or the chart's enabled apps,
- Helm chart values keys removed from ``deploy/helm/values.yaml`` (possibly
  breaking, because Helm still passes overrides for keys without a default).

It only reports by default. ``--fail-on-breaking`` fails on breaking findings
and on comparisons that could not run; ``--fail-on-incomplete`` fails only on
comparisons that could not run. ``--release`` compares a release version with the
previous stable tag and only fails when that version is not a major release.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

OASDIFF_MODULE = "github.com/oasdiff/oasdiff@v1.42.0"
SPEC_DIR = "docs/api-specs"
NAUTOBOT_CONFIG = "components/nautobot/nautobot_config.py"
NAUTOBOT_CONFIGMAP = "deploy/helm/templates/_nautobot-configmap-data.tpl"
HELM_VALUES = "deploy/helm/values.yaml"
COMMENT_MARKER = "<!-- nv-config-manager-breaking-changes -->"
RELEASE_POLICY = "RELEASE.md#branches-versions-and-authority"
STABLE_TAG = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
RELEASE_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-rc\.\d+)?$")
OASDIFF_ERR = 3
OASDIFF_WARN = 2
COLLAPSE_AFTER_ROWS = 10
MAX_TABLE_ROWS = 100
# GitHub rejects issue comments over 65,536 characters.
MAX_MARKDOWN_CHARS = 60000
MAX_NOTE_CHARS = 1000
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
CONFIGMAP_PLUGINS = re.compile(
    r"""^\s*NAUTOBOT_PLUGINS:\s*(?:"([^"]*)"|'([^']*)'|([\w.-]+(?:\s*,\s*[\w.-]+)*))\s*(?:#.*)?$""",
    re.MULTILINE,
)

Version = tuple[int, int, int]


class CheckError(Exception):
    """An input or Git error that prevents the comparison."""


@dataclass(frozen=True)
class Finding:
    """One reported change."""

    area: str
    path: str
    message: str
    breaking: bool = True


@dataclass
class Report:
    """The result of a comparison."""

    base_label: str
    head_label: str
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def breaking(self) -> list[Finding]:
        return [finding for finding in self.findings if finding.breaking]

    @property
    def possible(self) -> list[Finding]:
        return [finding for finding in self.findings if not finding.breaking]


class Tree:
    """Read files from a Git revision, or from the working tree when rev is None."""

    def __init__(self, root: Path, rev: str | None) -> None:
        self.root = root
        self.rev = rev

    def read(self, path: str) -> str | None:
        if self.rev is None:
            file = self.root / path
            return file.read_text(encoding="utf-8") if file.is_file() else None
        result = subprocess.run(
            ["git", "show", f"{self.rev}:{path}"],
            cwd=self.root,
            env=git_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            return result.stdout
        # Only a path that the revision does not contain is a missing file; any
        # other failure must not look like a removal or an unchanged file.
        if not git(self.root, "ls-tree", "--name-only", self.rev, "--", path):
            return None
        raise CheckError(f"git show {self.rev}:{path} failed: {result.stderr.strip()}")

    def list_specs(self) -> list[str]:
        if self.rev is None:
            return sorted(
                f"{SPEC_DIR}/{file.name}" for file in (self.root / SPEC_DIR).glob("*.json")
            )
        output = git(self.root, "ls-tree", "--name-only", self.rev, f"{SPEC_DIR}/")
        return sorted(line for line in output.splitlines() if line.endswith(".json"))


def git_env() -> dict[str, str]:
    """Return the environment without variables that point Git at another repository."""
    return {key: value for key, value in os.environ.items() if key not in GIT_LOCATION_VARIABLES}


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, env=git_env(), capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise CheckError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def oasdiff_command() -> list[str] | None:
    """Return the oasdiff command: $OASDIFF, oasdiff on PATH, or go run."""
    if configured := os.environ.get("OASDIFF"):
        return shlex.split(configured)
    if shutil.which("oasdiff"):
        return ["oasdiff"]
    if shutil.which("go"):
        return ["go", "run", OASDIFF_MODULE]
    return None


def oasdiff_env() -> dict[str, str]:
    """Return the environment for oasdiff, without a config file override."""
    return {key: value for key, value in os.environ.items() if key != "OASDIFF_CONFIG"}


def check_openapi(base: Tree, head: Tree, report: Report) -> None:
    base_specs = base.list_specs()
    head_specs = set(head.list_specs())
    for path in base_specs:
        if path not in head_specs:
            report.findings.append(Finding("OpenAPI", path, "The API specification was removed."))

    changed: list[tuple[str, str, str]] = []
    for path in base_specs:
        if path not in head_specs:
            continue
        base_text, head_text = base.read(path), head.read(path)
        if base_text is not None and head_text is not None and base_text != head_text:
            changed.append((path, base_text, head_text))
    if not changed:
        return
    command = oasdiff_command()
    if command is None:
        report.notes.append(
            "OpenAPI specifications were not compared: install oasdiff or Go, or set OASDIFF."
        )
        return

    with tempfile.TemporaryDirectory(prefix="breaking-changes-") as scratch:
        for path, base_text, head_text in changed:
            base_file = Path(scratch, "base.json")
            head_file = Path(scratch, "head.json")
            base_file.write_text(base_text, encoding="utf-8")
            head_file.write_text(head_text, encoding="utf-8")
            # Run from the scratch directory so oasdiff cannot pick up a .oasdiff.*
            # config from the checkout, and do not follow external $refs.
            result = subprocess.run(
                [
                    *command,
                    "breaking",
                    str(base_file),
                    str(head_file),
                    "--format",
                    "json",
                    "--allow-external-refs=false",
                ],
                cwd=scratch,
                env=oasdiff_env(),
                capture_output=True,
                text=True,
                check=False,
            )
            try:
                changes = json.loads(result.stdout or "[]") or []
            except json.JSONDecodeError:
                changes = None
            if result.returncode != 0 or not isinstance(changes, list):
                detail = (result.stderr or result.stdout).strip().splitlines()
                report.notes.append(
                    f"oasdiff could not compare `{path}`" + (f": {detail[-1]}" if detail else ".")
                )
                continue
            for change in changes:
                level = change.get("level", 0)
                if level < OASDIFF_WARN:
                    continue
                operation = " ".join(
                    part for part in (change.get("operation"), change.get("path")) if part
                )
                text = change.get("text") or change.get("id") or "Breaking change"
                message = f"`{operation}`: {text}" if operation else str(text)
                report.findings.append(
                    Finding("OpenAPI", path, message, breaking=level >= OASDIFF_ERR)
                )


FUNCTION_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def is_plugins(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "PLUGINS"


def writes_plugins(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Name)
        and node.id == "PLUGINS"
        and isinstance(node.ctx, (ast.Store, ast.Del))
    )


def binds_plugins_locally(function: ast.AST) -> bool:
    """Return whether PLUGINS is a local name in the function, not the module's list."""
    if isinstance(function, ast.Lambda):
        body: list[ast.AST] = [function.body]
    else:
        assert isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        body = list(function.body)
    arguments = function.args
    names = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    names += [argument for argument in (arguments.vararg, arguments.kwarg) if argument]
    bound = any(argument.arg == "PLUGINS" for argument in names)
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Global) and "PLUGINS" in node.names:
            return False
        if isinstance(node, ast.comprehension):
            # A comprehension's targets are local to the comprehension itself.
            pending.extend([node.iter, *node.ifs])
            continue
        if writes_plugins(node):
            bound = True
        if not isinstance(node, (*FUNCTION_SCOPES, ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))
    return bound


def changes_plugins(node: ast.AST) -> bool:
    """Return whether the code rebinds or mutates the module-level PLUGINS."""
    if isinstance(node, FUNCTION_SCOPES) and binds_plugins_locally(node):
        # The body uses a local PLUGINS, but decorators, defaults and annotations
        # run in the enclosing scope, and a nested function can declare it global.
        outer: list[ast.AST] = [node.args, *getattr(node, "decorator_list", [])]
        returns = getattr(node, "returns", None)
        if returns is not None:
            outer.append(returns)
        return any(changes_plugins(part) for part in outer) or any(
            isinstance(inner, ast.Global) and "PLUGINS" in inner.names for inner in ast.walk(node)
        )
    if writes_plugins(node):
        return True
    if isinstance(node, ast.Attribute) and is_plugins(node.value):
        return True  # A method call such as PLUGINS.remove(...).
    if (
        isinstance(node, ast.Subscript)
        and is_plugins(node.value)
        and isinstance(node.ctx, (ast.Store, ast.Del))
    ):
        return True
    return any(changes_plugins(child) for child in ast.iter_child_nodes(node))


def plugin_list(source: str | None) -> list[str] | None:
    """Return the apps in the module-level PLUGINS list.

    Returns None when the final value cannot be read from the source: a list
    with an element that is not a string literal, or PLUGINS changed in any way
    other than a plain module-level assignment of a list.
    """
    if source is None:
        return None
    try:
        module = ast.parse(source)
    except SyntaxError:
        return None
    plugins: list[str] | None = None
    for node in module.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            target, value = None, None
        if target is None or value is None or not is_plugins(target):
            if changes_plugins(node):
                return None
            continue
        if not isinstance(value, (ast.List, ast.Tuple)):
            return None
        plugins = []
        for element in value.elts:
            if not (isinstance(element, ast.Constant) and isinstance(element.value, str)):
                return None
            plugins.append(element.value)
    return plugins


def configmap_plugins(source: str | None) -> list[str] | None:
    """Return the apps listed in the chart's NAUTOBOT_PLUGINS setting."""
    if source is None:
        return None
    match = CONFIGMAP_PLUGINS.search(source)
    if match is None:
        return None
    value = next(group for group in match.groups() if group is not None)
    return [name.strip() for name in value.split(",") if name.strip()]


def check_nautobot_apps(base: Tree, head: Tree, report: Report) -> None:
    sources = (
        (NAUTOBOT_CONFIG, plugin_list, "the bundled Nautobot image"),
        (NAUTOBOT_CONFIGMAP, configmap_plugins, "the chart's enabled Nautobot apps"),
    )
    for path, parse, where in sources:
        base_text = base.read(path)
        if base_text is None:
            continue
        before = parse(base_text)
        if before is None:
            report.notes.append(f"The baseline Nautobot app list in `{path}` could not be parsed.")
            continue
        head_text = head.read(path)
        after = parse(head_text)
        if head_text is not None and after is None:
            report.notes.append(f"The Nautobot app list in `{path}` could not be parsed.")
            continue
        remaining = set(after or [])
        for name in before:
            if name not in remaining:
                report.findings.append(
                    Finding(
                        "Nautobot apps",
                        path,
                        f"`{name}` was removed from {where}. Existing data and "
                        "integrations that use the app stop working.",
                    )
                )


def key_paths(node: Any, prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Yield every mapping key path, without descending into lists."""
    if isinstance(node, dict):
        for key, value in node.items():
            path = (*prefix, str(key))
            yield path
            yield from key_paths(value, path)


def check_helm_values(base: Tree, head: Tree, report: Report) -> None:
    before_text = base.read(HELM_VALUES)
    if before_text is None:
        return
    after_text = head.read(HELM_VALUES)
    try:
        before = set(key_paths(yaml.safe_load(before_text)))
        after = set(key_paths(yaml.safe_load(after_text or "")))
    except yaml.YAMLError as error:
        report.notes.append(f"`{HELM_VALUES}` could not be parsed: {error}")
        return
    removed = before - after
    for path in sorted(removed):
        if any(path[:length] in removed for length in range(1, len(path))):
            continue
        report.findings.append(
            Finding(
                "Helm values",
                HELM_VALUES,
                f"`{'.'.join(path)}` was removed from the defaults. Check that the "
                "chart still honors overrides that set it.",
                # Helm still passes overrides for keys without a default, so a
                # removal only breaks deployments if the templates stop reading it.
                breaking=False,
            )
        )


def compare(root: Path, base_rev: str, head_rev: str | None, report: Report) -> Report:
    base, head = Tree(root, base_rev), Tree(root, head_rev)
    check_openapi(base, head, report)
    check_nautobot_apps(base, head, report)
    check_helm_values(base, head, report)
    return report


def parse_version(value: str, pattern: re.Pattern[str]) -> Version | None:
    match = pattern.match(value)
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def previous_release(root: Path, version: Version) -> str | None:
    """Return the highest stable tag below version."""
    candidates: list[tuple[Version, str]] = []
    for tag in git(root, "tag", "--list").splitlines():
        parsed = parse_version(tag, STABLE_TAG)
        if parsed is not None and parsed < version:
            candidates.append((parsed, tag))
    return max(candidates)[1] if candidates else None


def escape_annotation(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def table(title: str, findings: list[Finding], max_rows: int = MAX_TABLE_ROWS) -> list[str]:
    """Render findings as a table, collapsed and truncated when the list is long."""
    shown = findings[:max_rows]
    rows = ["| Area | File | Change |", "| --- | --- | --- |"]
    rows += [
        f"| {finding.area} | `{finding.path}` | {finding.message.replace('|', '\\|')} |"
        for finding in shown
    ]
    if len(findings) > len(shown):
        rows += ["", f"{len(findings) - len(shown)} more are listed in the job log."]
    if len(findings) <= COLLAPSE_AFTER_ROWS:
        return [f"**{title}**", "", *rows]
    return [
        "<details>",
        f"<summary><b>{title}</b> ({len(findings)})</summary>",
        "",
        *rows,
        "",
        "</details>",
    ]


def release_policy_link() -> str:
    """Link the versioning policy; PR comments need an absolute URL."""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repository = os.environ.get("GITHUB_REPOSITORY")
    if not repository:
        return "RELEASE.md"
    return f"[RELEASE.md]({server}/{repository}/blob/main/{RELEASE_POLICY})"


def shorten_note(note: str) -> str:
    if len(note) <= MAX_NOTE_CHARS:
        return note
    return f"{note[:MAX_NOTE_CHARS]}… (truncated; the job log has the full note)"


def render_markdown(report: Report, policy: str | None, enforcing: bool = False) -> str:
    """Render the report, showing fewer table rows until it fits in a PR comment."""
    max_rows = MAX_TABLE_ROWS
    markdown = render_markdown_rows(report, policy, enforcing, max_rows)
    while len(markdown) > MAX_MARKDOWN_CHARS and max_rows > 0:
        max_rows //= 2
        markdown = render_markdown_rows(report, policy, enforcing, max_rows)
    if len(markdown) > MAX_MARKDOWN_CHARS:
        ending = "\n\nThe report was truncated; the job log has the full report.\n"
        markdown = markdown[: MAX_MARKDOWN_CHARS - len(ending)] + ending
    return markdown


def render_markdown_rows(report: Report, policy: str | None, enforcing: bool, max_rows: int) -> str:
    lines = [COMMENT_MARKER]
    if report.findings:
        lines += [
            "### ⚠️ Possible breaking changes",
            "",
            f"Compared `{report.base_label}` with `{report.head_label}`.",
        ]
        if report.breaking:
            lines += ["", *table("Breaking", report.breaking, max_rows)]
        if report.possible:
            lines += ["", *table("Possibly breaking", report.possible, max_rows)]
        lines += [
            "",
            "Incompatible API or configuration changes need a major version "
            f"({release_policy_link()}). If the change is intended, describe the "
            "migration in `CHANGELOG.md`; otherwise keep the old behavior available."
            + ("" if enforcing else " This check only warns."),
        ]
    elif report.notes:
        lines += [
            "### ⚠️ Breaking-change check incomplete",
            "",
            f"Compared `{report.base_label}` with `{report.head_label}`. Some "
            "comparisons did not run, so breaking changes may be missing; see the notes.",
        ]
    else:
        lines += [
            "### ✅ No breaking changes detected",
            "",
            f"Compared `{report.base_label}` with `{report.head_label}`.",
        ]
    if policy:
        lines += ["", policy]
    if report.notes:
        lines += ["", "Notes:", "", *(f"- {shorten_note(note)}" for note in report.notes)]
    return "\n".join(lines) + "\n"


def render_text(report: Report) -> str:
    lines = [f"Compared {report.base_label} with {report.head_label}."]
    for finding in report.findings:
        kind = "BREAKING" if finding.breaking else "POSSIBLY BREAKING"
        lines.append(f"{kind}: {finding.area}: {finding.path}: {finding.message}")
    if not report.findings:
        lines.append(
            "Comparison incomplete; see the notes."
            if report.notes
            else "No breaking changes detected."
        )
    lines += [f"Note: {note}" for note in report.notes]
    return "\n".join(lines)


def publish_github(report: Report, markdown: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for finding in report.findings:
            title = "Breaking change" if finding.breaking else "Possibly breaking change"
            print(
                f"::warning file={finding.path},title={title}::"
                f"{escape_annotation(finding.area + ': ' + finding.message)}"
            )
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(markdown)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"findings={len(report.findings)}\n")
            handle.write(f"breaking={'true' if report.breaking else 'false'}\n")
            handle.write(f"incomplete={'true' if report.notes else 'false'}\n")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--base", help="Base revision, for example origin/main.")
    source.add_argument(
        "--release",
        metavar="VERSION",
        help="Release version (X.Y.Z or X.Y.Z-rc.N); compare with the previous stable tag.",
    )
    parser.add_argument("--head", help="Head revision. Defaults to the working tree.")
    parser.add_argument(
        "--merge-base",
        action="store_true",
        help="Compare with the merge base of --base and the head.",
    )
    parser.add_argument(
        "--fail-on-breaking",
        action="store_true",
        help=(
            "Exit 1 on breaking findings and 2 on incomplete comparisons. "
            "With --release, only for non-major releases."
        ),
    )
    parser.add_argument(
        "--fail-on-incomplete",
        action="store_true",
        help=(
            "Exit 2 on incomplete comparisons, even when breaking changes are allowed. "
            "With --release, only for non-major releases."
        ),
    )
    parser.add_argument("--markdown", type=Path, help="Also write the Markdown report here.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Repository root.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    root: Path = args.repo
    head_rev: str | None = args.head
    head_label = head_rev or "working tree"
    policy: str | None = None
    enforce = args.fail_on_breaking
    enforce_complete = args.fail_on_breaking or args.fail_on_incomplete

    try:
        if head_rev is not None:
            head_rev = git(root, "rev-parse", "--verify", f"{head_rev}^{{commit}}")
        if args.release:
            version = parse_version(args.release, RELEASE_VERSION)
            if version is None:
                raise CheckError(f"--release must be X.Y.Z or X.Y.Z-rc.N, not {args.release!r}.")
            base_rev = previous_release(root, version)
            if base_rev is None:
                print(f"No stable release before {args.release}; nothing to compare.")
                return 0
            base_label = base_rev
            base_major = parse_version(base_rev, STABLE_TAG)
            if base_major is not None and version[0] > base_major[0]:
                enforce = enforce_complete = False
                policy = f"{args.release} is a major release, so breaking changes are allowed."
            else:
                policy = (
                    f"{args.release} is not a major release, so it must stay compatible "
                    f"with {base_rev}."
                )
        else:
            base_rev = args.base
            base_label = base_rev
            git(root, "rev-parse", "--verify", f"{base_rev}^{{commit}}")
            if args.merge_base:
                base_rev = git(root, "merge-base", base_rev, head_rev or "HEAD")
                base_label = f"{args.base} (merge base {base_rev[:12]})"

        report = compare(root, base_rev, head_rev, Report(base_label, head_label))
    except CheckError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    markdown = render_markdown(report, policy, enforcing=enforce)
    print(render_text(report))
    if args.markdown:
        args.markdown.write_text(markdown, encoding="utf-8")
    publish_github(report, markdown)

    if enforce and report.breaking:
        print(
            "Breaking changes were found. Confirm they are intended and allowed "
            "for this release before overriding this check.",
            file=sys.stderr,
        )
        return 1
    if enforce_complete and report.notes:
        # A comparison that did not run cannot show that the release is compatible.
        print("Some comparisons did not complete; see the notes above.", file=sys.stderr)
        return 2
    return 0


def run() -> int:
    """Run main, reporting an unexpected error as a comparison that could not run.

    Exit status 1 means breaking changes were found, so a crash must not use it.
    """
    try:
        return main()
    except Exception:
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(run())
