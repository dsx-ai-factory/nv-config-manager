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
"""Exercise real App JWT signing with a fake GitHub HTTP transport."""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".gitlab/ci/scripts/github_pr_json.sh"
TOKEN = "ghs_synthetic_installation_token"
type Harness = tuple[dict[str, str], Path]


def test_signing_key_is_isolated_to_lookup_job() -> None:
    """Keep App credentials off unrelated protected jobs.

    The variable's masked type and exact scope live in GitLab settings;
    repository tests cannot attest to them.
    """
    config = load_ci_config()
    lookup_jobs = {
        name
        for name, job in config.items()
        if isinstance(job, dict)
        and not name.startswith(".")
        and environment_name(resolve_job(config, name)) == "ci/github-pr-lookup"
    }
    assert lookup_jobs == {"test-promote-build"}
    job = resolve_job(config, "test-promote-build")
    assert job["environment"]["action"] == "access"


def load_ci_config() -> dict[str, Any]:
    """Merge the root pipeline and every included ``.gitlab/ci`` file."""
    config: dict[str, Any] = {}
    for path in [ROOT / ".gitlab-ci.yml", *sorted((ROOT / ".gitlab/ci").glob("*.yml"))]:
        config.update(yaml.safe_load(path.read_text()) or {})
    return config


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge like GitLab ``extends``: hashes merge, other values replace."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def resolve_job(config: dict[str, Any], name: str) -> dict[str, Any]:
    """Return a job's effective configuration after resolving ``extends``."""
    job = config[name]
    parents = job.get("extends", [])
    resolved: dict[str, Any] = {}
    for parent in [parents] if isinstance(parents, str) else parents:
        resolved = deep_merge(resolved, resolve_job(config, parent))
    return deep_merge(resolved, {k: v for k, v in job.items() if k != "extends"})


def test_resolve_job_follows_extends_and_null_overrides() -> None:
    """Catch environments inherited through ``extends`` and honor ``null``."""
    config = {
        ".base": {"environment": {"name": "ci/github-pr-lookup", "action": "access"}},
        "parent": {"extends": ".base", "script": ["a"]},
        "inherits": {"extends": "parent", "script": ["b"]},
        "drops": {"extends": "parent", "environment": None},
    }
    assert environment_name(resolve_job(config, "inherits")) == "ci/github-pr-lookup"
    assert environment_name(resolve_job(config, "drops")) is None


def environment_name(job: dict[str, Any]) -> str | None:
    """Return a job's environment name from either GitLab declaration form."""
    environment = job.get("environment")
    if isinstance(environment, dict):
        return environment.get("name")
    return environment if isinstance(environment, str) else None


def required_target_pattern(condition: str) -> str | None:
    """Return the target regex only if every successful branch requires it.

    Splits on top-level ``&&`` outside parentheses, regex literals and quoted
    strings, so ``(a || b) && target`` qualifies but ``a || (b && target)``
    does not.
    """
    # One left-to-right pass, so whichever literal starts first wins: a quoted
    # "=~ /" stays a string, and a quote inside a regex stays part of it.
    patterns: list[str] = []
    literal = re.compile(r"""=~\s*/((?:[^/\\]|\\.)*)/|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'""")
    pieces, index = [], 0
    while index < len(condition):
        match = literal.match(condition, index)
        if match and match.group(1) is not None:
            patterns.append(match.group(1))
            pieces.append(f"=~ __regex{len(patterns) - 1}__")
        elif match:
            pieces.append("__string__")
        elif condition[index] in "\"'":
            return None
        else:
            pieces.append(condition[index])
            index += 1
            continue
        index = match.end()
    masked = "".join(pieces)
    conjuncts, depth, start = [], 0, 0
    for index, char in enumerate(masked):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth == 0 and masked.startswith("||", index):
            return None
        if depth == 0 and masked.startswith("&&", index):
            conjuncts.append(masked[start:index].strip())
            start = index + 2
    conjuncts.append(masked[start:].strip())
    for conjunct in conjuncts:
        target = re.fullmatch(r"\$NVCM_PROMOTE_ENV =~ __regex(\d+)__", conjunct)
        if target:
            return patterns[int(target.group(1))]
    return None


@pytest.mark.parametrize(
    ("condition", "required"),
    [
        ('($S == "web" || $S == "api") && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/', True),
        ('$S == "web" && $NVCM_PROMOTE_ENV =~ /^(a|b)$/ && $X == null', True),
        ('($S == "web") || ($S == "api" && $NVCM_PROMOTE_ENV =~ /^[a-z0-9-]*$/)', False),
        ('$S == "web" && ($X || $NVCM_PROMOTE_ENV =~ /^[a-z]+$/)', False),
        ('$S == "web" && $NVCM_PROMOTE_ENV', False),
        ('$S == "api" && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/ && $X == "(" || $S == "web"', False),
        ("$S == 'api' && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/ && $X == ')' || $S == 'web'", False),
        ('$X == "a || b" && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/', True),
        ('$X == "=~ /" || $S == "web" && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/', False),
        ('$X == "=~ /x/" && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/', True),
        ('$S == "web" && $NVCM_PROMOTE_ENV =~ /^["a-z]+$/', True),
        ('$S == "web && $NVCM_PROMOTE_ENV =~ /^[a-z]+$/', False),
    ],
)
def test_required_target_pattern(condition: str, required: bool) -> None:
    """Accept only conditions whose every branch requires the target regex."""
    assert (required_target_pattern(condition) is not None) is required


@pytest.mark.parametrize(
    "job_name", ["test-promote-deploy-state", "test-rollback-env", "test-release-env"]
)
def test_dynamic_environments_cannot_receive_signing_key(job_name: str) -> None:
    """Reject the credential scope at pipeline creation, before secret injection."""
    jobs = yaml.safe_load((ROOT / ".gitlab/ci/promote-test-envs.yml").read_text())
    signing_scope = environment_name(jobs["test-promote-build"])
    assert signing_scope is not None
    job = jobs[job_name]
    assert environment_name(job) == "$NVCM_PROMOTE_ENV"
    assert job["rules"][-1] == {"when": "never"}
    for rule in job["rules"]:
        if rule.get("when") == "never":
            continue
        # Exercise the actual YAML regex, rather than duplicating its
        # allowed-name syntax.
        pattern = required_target_pattern(rule["if"])
        assert pattern is not None
        assert re.search(pattern, "test01") is not None
        assert re.search(pattern, "github-pr-lookup") is not None
        assert re.search(pattern, signing_scope) is None


MOCK_CURL = r"""
import json, os, pathlib, sys
args = sys.argv[1:]
headers = pathlib.Path(args[args.index('-D') + 1])
body = pathlib.Path(args[args.index('-o') + 1])
url = next(a for a in args if a.startswith('https://'))
config = sys.stdin.read()
exchange = url.endswith('/access_tokens')
record = {'args': args, 'config': config}
if exchange:
    record['request'] = json.loads(pathlib.Path(args[args.index('--data-binary') + 1][1:]).read_text())
with open(os.environ['MOCK_LOG'], 'a') as log:
    log.write(json.dumps(record) + '\n')
status = os.environ.get('MOCK_EXCHANGE_STATUS', '201') if exchange else os.environ.get('MOCK_STATUS', '200')
if status == 'down':
    sys.stderr.write('curl: (6) Could not resolve host: api.github.com\n')
    print('000', end='')
    sys.exit(6)
headers.write_text('HTTP/2 ' + status + '\r\nX-RateLimit-Limit: 60\r\nX-RateLimit-Used: 60\r\nX-RateLimit-Remaining: 0\r\nX-RateLimit-Reset: 1700000000\r\nRetry-After: 5\r\n\r\n')
if exchange and status == '201':
    response = {'token': os.environ.get('MOCK_TOKEN', 'ghs_synthetic_installation_token')}
elif status == '200':
    response = {'state': 'open', 'head': {'sha': 'abc'}}
else:
    response = {'message': 'API rate limit exceeded' if status in ('403', '429') else 'Not Found'}
body.write_text(json.dumps(response))
print(status, end='')
"""


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    """Create a fake HTTP transport and an ephemeral RSA signing key."""
    curl = tmp_path / "curl"
    curl.write_text(f"#!{sys.executable}\n{MOCK_CURL}")
    curl.chmod(0o755)
    key = tmp_path / "app.pem"
    subprocess.run(
        ["openssl", "genrsa", "-out", str(key), "2048"],
        check=True,
        capture_output=True,
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("NVCM_GITHUB_", "MOCK_"))}
    env.update(
        PATH=f"{tmp_path}:{env['PATH']}",
        MOCK_LOG=str(tmp_path / "requests.jsonl"),
        TMPDIR=str(tmp_path),
    )
    return env, key


def run_lookup(
    harness: Harness, *, app: bool = False, **overrides: str
) -> tuple[subprocess.CompletedProcess[str], list[dict[str, Any]]]:
    """Run the lookup and assert credentials stay out of output and argv.

    Args:
        harness: Isolated environment and generated private-key path.
        app: Whether to supply a complete App configuration.
        **overrides: Environment values controlling the fake GitHub responses.

    Returns:
        The completed lookup process and the captured HTTP requests.
    """
    env, key = harness
    env = env.copy()
    if app:
        env.update(
            NVCM_GITHUB_APP_ID="123",
            NVCM_GITHUB_APP_INSTALLATION_ID="456",
            NVCM_GITHUB_APP_PRIVATE_KEY_B64=base64.b64encode(key.read_bytes()).decode(),
        )
    env.update(overrides)
    encoded_key = env.get("NVCM_GITHUB_APP_PRIVATE_KEY_B64", "")
    # Exercise the helper under xtrace too: credentials must not reach logs.
    result = subprocess.run(
        ["bash", "-x", str(SCRIPT), "example/repo", "7"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    log = Path(env["MOCK_LOG"])
    requests = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    token = env.get("MOCK_TOKEN", TOKEN)
    if token:
        assert token not in result.stdout + result.stderr
    assert "PRIVATE KEY" not in result.stdout + result.stderr
    if encoded_key:
        assert encoded_key not in result.stdout + result.stderr
    for request in requests:
        if token:
            assert token not in " ".join(request["args"])
        bearer = request["config"].split("Authorization: Bearer ")[-1].split('"')[0]
        if bearer.startswith("eyJ"):
            assert bearer not in result.stdout + result.stderr
            assert bearer not in " ".join(request["args"])
    # Secret response/JWT scratch files must be removed on every exit path.
    assert not list(key.parent.glob("tmp.*"))
    return result, requests


def decode_url64(value: str) -> bytes:
    """Decode an unpadded base64url JWT segment."""
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


@pytest.mark.parametrize(
    "token", [TOKEN, "ghs_123_eyJhbGciOiJSUzI1NiJ9.eyJpc3MiOiIxMjMifQ.sig-nature_123"]
)
def test_app_signs_jwt_and_uses_scoped_installation_token(
    harness: Harness, tmp_path: Path, token: str
) -> None:
    """Verify JWT signatures, narrow grants and both installation-token formats."""
    start = int(time.time())
    result, requests = run_lookup(harness, app=True, MOCK_TOKEN=token)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["state"] == "open"
    assert len(requests) == 2
    exchange, lookup = requests
    assert exchange["args"][exchange["args"].index("-X") + 1] == "POST"
    assert "https://api.github.com/app/installations/456/access_tokens" in exchange["args"]
    assert exchange["request"] == {
        "repositories": ["repo"],
        "permissions": {"pull_requests": "read", "metadata": "read"},
    }
    jwt = exchange["config"].split("Authorization: Bearer ")[1].split('"')[0]
    header, payload, signature = jwt.split(".")
    assert json.loads(decode_url64(header)) == {"alg": "RS256", "typ": "JWT"}
    claims = json.loads(decode_url64(payload))
    assert claims["iss"] == "123"
    assert start - 60 <= claims["iat"] <= int(time.time()) - 60
    assert start + 540 <= claims["exp"] <= int(time.time()) + 540
    public_key = tmp_path / "public.pem"
    subprocess.run(
        ["openssl", "pkey", "-in", str(harness[1]), "-pubout", "-out", str(public_key)],
        check=True,
        capture_output=True,
    )
    signature_file = tmp_path / "signature"
    signature_file.write_bytes(decode_url64(signature))
    subprocess.run(
        [
            "openssl",
            "dgst",
            "-sha256",
            "-verify",
            str(public_key),
            "-signature",
            str(signature_file),
        ],
        input=f"{header}.{payload}".encode(),
        check=True,
        capture_output=True,
    )
    assert f'Authorization: Bearer {token}"' in lookup["config"]
    assert "https://api.github.com/repos/example/repo/pulls/7" in lookup["args"]


def test_unconfigured_app_preserves_anonymous_lookup(harness: Harness) -> None:
    """Preserve anonymous reads when no App variables are configured."""
    result, requests = run_lookup(harness)
    assert result.returncode == 0
    assert json.loads(result.stdout)["state"] == "open"
    assert len(requests) == 1
    assert "Authorization" not in requests[0]["config"]


@pytest.mark.parametrize("status", ["401", "403", "429", "404", "down"])
@pytest.mark.parametrize("app", [False, True])
def test_lookup_failures_explain_status_without_credentials(
    harness: Harness, status: str, app: bool
) -> None:
    """Explain HTTP and network failures without exposing credentials."""
    result, requests = run_lookup(harness, app=app, MOCK_STATUS=status)
    assert result.returncode != 0
    assert not result.stdout
    assert len(requests) == (2 if app else 1)
    assert ("Could not resolve host" if status == "down" else f"HTTP {status}") in result.stderr
    if status == "401":
        assert ("GitHub rejected the credential" in result.stderr) is app
    if status in ("403", "429"):
        assert "60/60 used, 0 remaining" in result.stderr
        assert "retry-after: 5s" in result.stderr
        assert ("Configure NVCM_GITHUB_APP_ID" in result.stderr) is not app


@pytest.mark.parametrize("status", ["401", "403", "404", "down"])
def test_exchange_failure_never_falls_back_to_anonymous(harness: Harness, status: str) -> None:
    """Stop before the PR lookup when installation-token creation fails."""
    result, requests = run_lookup(harness, app=True, MOCK_EXCHANGE_STATUS=status)
    assert result.returncode != 0
    assert not result.stdout
    assert "installation-token exchange" in result.stderr
    assert len(requests) == 1
    if status == "401":
        assert "GitHub rejected the credential" in result.stderr


@pytest.mark.parametrize(
    "token", ["", "bad\nheader", "bad\n", "bad\r", "bad token", 'bad"header', "bad\\header"]
)
def test_malformed_token_is_rejected(harness: Harness, token: str) -> None:
    """Reject token characters that could corrupt curl's header configuration."""
    result, requests = run_lookup(harness, app=True, MOCK_TOKEN=token)
    assert result.returncode != 0
    assert not result.stdout
    assert "no valid installation token" in result.stderr
    assert len(requests) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"NVCM_GITHUB_APP_ID": "123"},
        {"NVCM_GITHUB_APP_ID": "wrong"},
        {"NVCM_GITHUB_APP_INSTALLATION_ID": "456"},
        {"NVCM_GITHUB_APP_PRIVATE_KEY_B64": "c2VjcmV0"},
        {
            "NVCM_GITHUB_APP_ID": "123",
            "NVCM_GITHUB_APP_INSTALLATION_ID": "456",
            "NVCM_GITHUB_APP_PRIVATE_KEY_B64": "-----BEGIN PRIVATE KEY-----\nc2VjcmV0\n",
        },
    ],
)
def test_incomplete_configuration_fails_before_http(
    harness: Harness, overrides: dict[str, str]
) -> None:
    """Reject incomplete or invalid App configuration before any HTTP request."""
    result, requests = run_lookup(harness, **overrides)
    assert result.returncode != 0
    assert not result.stdout
    assert "GitHub App requires" in result.stderr
    assert not requests


def test_invalid_private_key_fails_before_http(harness: Harness) -> None:
    """Fail locally when the decoded key cannot sign a JWT."""
    harness[1].write_text("invalid private key")
    result, requests = run_lookup(harness, app=True)
    assert result.returncode != 0
    assert "Could not sign" in result.stderr
    assert not result.stdout
    assert not requests


def test_sourced_promote_script_finds_its_helper(tmp_path: Path) -> None:
    """Find sibling helpers when sourced with a different working directory."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    consumer = scripts / "promote_build_pipeline.sh"
    shutil.copyfile(SCRIPT.with_name("promote_build_pipeline.sh"), consumer)
    (scripts / "github_pr_json.sh").write_text('echo \'{"state":"closed"}\'\n')
    sha = "a" * 40
    git = tmp_path / "git"
    git.write_text(f"#!/bin/sh\nprintf '%s\\n' '{sha}'\n")
    git.chmod(0o755)
    env = os.environ | {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "NVCM_PROMOTE_PR": "7",
        "NVCM_PROMOTE_PR_SHA": sha,
        "NVCM_PROMOTE_BUILD_PIPELINE_ID": "123",
        "NVCM_PROMOTE_ENV": "test",
        "NVCM_MIRROR_API_TOKEN": "synthetic-gitlab-token",
        "CI_API_V4_URL": "https://gitlab.example/api/v4",
        "CI_PROJECT_ID": "123",
        "CI_REPOSITORY_URL": "https://gitlab.example/repo.git",
    }
    result = subprocess.run(
        ["bash", "-c", 'source "$1"', "--", str(consumer)],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert "is 'closed', not open" in result.stderr
    assert "No such file" not in result.stderr
