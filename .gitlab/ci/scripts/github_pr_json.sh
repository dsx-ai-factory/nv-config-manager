#!/usr/bin/env bash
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
#
# Print the GitHub API JSON for one pull request, or explain why it could not
# be read.
#
# Configure NVCM_GITHUB_APP_ID, NVCM_GITHUB_APP_INSTALLATION_ID and the masked
# variable NVCM_GITHUB_APP_PRIVATE_KEY_B64 (single-line base64 of the PEM) to
# mint a short-lived installation token. With no App configuration, requests
# remain anonymous for compatibility. The key is decoded only after tracing is
# off, into a private scratch directory removed on exit. Credentials go to curl
# on stdin, never in its process arguments.
#
# On any response other than HTTP 200, prints the status, GitHub's error
# message and rate-limit headers to stderr and exits 1.
#
# Usage: github_pr_json.sh <owner/repo> <pr-number>
set +x
set -euo pipefail
umask 077

repo="${1:?usage: github_pr_json.sh <owner/repo> <pr-number>}"
pr="${2:?usage: github_pr_json.sh <owner/repo> <pr-number>}"
if [[ ! "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ || ! "$pr" =~ ^[0-9]+$ ]]; then
    echo "Invalid GitHub repository or PR number." >&2
    exit 1
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
auth_token=""
auth="unauthenticated"

curl_config() {
    printf 'header = "Accept: application/vnd.github+json"\n'
    printf 'header = "X-GitHub-Api-Version: 2022-11-28"\n'
    if [[ -n "$auth_token" ]]; then
        printf 'header = "Authorization: Bearer %s"\n' "$auth_token"
    fi
}

request() {
    : > "$work/headers"
    : > "$work/body"
    status="$(curl_config | curl -q -sS --max-time 10 --config - \
        -X "$1" -D "$work/headers" -o "$work/body" -w '%{http_code}' \
        "https://api.github.com/$2" "${@:3}" 2>"$work/curl.err")" || status=""
}

header() {
    tr -d '\r' < "$work/headers" 2>/dev/null \
        | awk -v k="$1" 'index(tolower($0), k ":") == 1 { v = substr($0, length(k) + 2); sub(/^ +/, "", v) } END { print v }'
}

report_failure() {
    if [[ -z "$status" || "$status" == 000 ]]; then
        echo "GitHub ${1} request for ${repo}#${pr} failed (${auth}): $(head -c 300 "$work/curl.err")"
    else
        message="$(jq -r '.message // empty' "$work/body" 2>/dev/null | head -c 300 || true)"
        echo "GitHub ${1} returned HTTP ${status} for ${repo}#${pr} (${auth}): ${message:-no message}"
        if [[ "$status" == 401 && "$auth" != unauthenticated ]]; then
            echo "  GitHub rejected the credential; verify the App ID, installation ID and private key, then retry."
        fi
        remaining="$(header x-ratelimit-remaining)"
        if [[ -n "$remaining" ]]; then
            reset="$(header x-ratelimit-reset)"
            reset_at="$(date -u -d "@${reset}" '+%H:%M:%SZ' 2>/dev/null \
                || date -u -r "${reset}" '+%H:%M:%SZ' 2>/dev/null || echo "${reset:-unknown}")"
            echo "  rate limit: $(header x-ratelimit-used)/$(header x-ratelimit-limit) used, ${remaining} remaining, resets at ${reset_at}"
        fi
        retry_after="$(header retry-after)"
        [[ -z "$retry_after" ]] || echo "  retry-after: ${retry_after}s"
        if [[ "$auth" == unauthenticated && "$status" =~ ^(403|429)$ ]]; then
            echo "  Configure NVCM_GITHUB_APP_ID, NVCM_GITHUB_APP_INSTALLATION_ID and NVCM_GITHUB_APP_PRIVATE_KEY_B64 to use an authenticated rate limit."
        fi
    fi
} >&2

if [[ -n "${NVCM_GITHUB_APP_ID:-}${NVCM_GITHUB_APP_INSTALLATION_ID:-}${NVCM_GITHUB_APP_PRIVATE_KEY_B64:-}" ]]; then
    # GitLab can mask only single-line values from the base64 alphabet.
    if [[ ! "${NVCM_GITHUB_APP_ID:-}" =~ ^[0-9]+$ \
        || ! "${NVCM_GITHUB_APP_INSTALLATION_ID:-}" =~ ^[0-9]+$ \
        || ! "${NVCM_GITHUB_APP_PRIVATE_KEY_B64:-}" =~ ^[A-Za-z0-9+/]+=*$ ]]; then
        echo "GitHub App requires numeric NVCM_GITHUB_APP_ID and NVCM_GITHUB_APP_INSTALLATION_ID, and a single-line base64 NVCM_GITHUB_APP_PRIVATE_KEY_B64." >&2
        exit 1
    fi
    private_key="$work/app.pem"
    printf '%s' "$NVCM_GITHUB_APP_PRIVATE_KEY_B64" | openssl base64 -d -A > "$private_key" 2>/dev/null || true
    base64url() { openssl base64 -A | tr '+/' '-_' | tr -d '='; }
    now="$(date +%s)"
    jwt_header="$(printf '%s' '{"alg":"RS256","typ":"JWT"}' | base64url)"
    # Backdate iat for clock skew; GitHub allows at most ten minutes to expiry.
    jwt_payload="$(jq -nc --arg iss "$NVCM_GITHUB_APP_ID" \
        --argjson iat "$((now - 60))" --argjson exp "$((now + 540))" \
        '{iss: $iss, iat: $iat, exp: $exp}' | base64url)"
    unsigned_jwt="${jwt_header}.${jwt_payload}"
    if ! signature="$(printf '%s' "$unsigned_jwt" \
        | openssl dgst -sha256 -sign "$private_key" -passin pass: 2>/dev/null | base64url)"; then
        echo "Could not sign the GitHub App JWT; check NVCM_GITHUB_APP_PRIVATE_KEY_B64." >&2
        exit 1
    fi
    rm -f "$private_key"
    auth_token="${unsigned_jwt}.${signature}"
    auth="GitHub App"
    # Narrow the installation's grant to this one repository and read-only PRs.
    jq -nc --arg repo "${repo#*/}" \
        '{repositories: [$repo], permissions: {pull_requests: "read", metadata: "read"}}' > "$work/token-request"
    request POST "app/installations/${NVCM_GITHUB_APP_INSTALLATION_ID}/access_tokens" \
        -H 'Content-Type: application/json' --data-binary "@$work/token-request"
    if [[ "$status" != 201 ]]; then
        report_failure 'installation-token exchange'
        exit 1
    fi
    # Validate before putting server-provided data into curl's config syntax.
    if ! auth_token="$(jq -er '.token | select(type == "string" and test("\\A[A-Za-z0-9_.-]+\\z"))' "$work/body" 2>/dev/null)"; then
        echo "GitHub App token exchange returned no valid installation token." >&2
        exit 1
    fi
    rm -f "$work/body" "$work/token-request"
fi

request GET "repos/${repo}/pulls/${pr}"
if [[ "$status" == 200 ]]; then
    cat "$work/body"
else
    report_failure API
    exit 1
fi
