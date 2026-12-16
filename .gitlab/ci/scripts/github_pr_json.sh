#!/usr/bin/env bash
# Print the GitHub API JSON for one pull request, or explain why it could not
# be read.
#
# Unauthenticated GitHub API calls share a 60-requests-per-hour budget per
# source IP, which shared CI runners exhaust. Set NVCM_GITHUB_API_TOKEN (a
# read-only token; no repository permissions are needed for a public repo) to
# use the token's own, much larger budget. The token is passed to curl on
# stdin so it never appears in the process list or the job log.
#
# On any response other than HTTP 200, prints the status, GitHub's error
# message and rate-limit headers to stderr and exits 1.
#
# Usage: github_pr_json.sh <owner/repo> <pr-number>
set -euo pipefail

repo="${1:?usage: github_pr_json.sh <owner/repo> <pr-number>}"
pr="${2:?usage: github_pr_json.sh <owner/repo> <pr-number>}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

curl_config() {
    printf 'header = "Accept: application/vnd.github+json"\n'
    printf 'header = "X-GitHub-Api-Version: 2022-11-28"\n'
    if [[ -n "${NVCM_GITHUB_API_TOKEN:-}" ]]; then
        printf 'header = "Authorization: Bearer %s"\n' "$NVCM_GITHUB_API_TOKEN"
    fi
}

status="$(curl_config | curl -sS --max-time 10 --config - \
    -D "$work/headers" -o "$work/body" -w '%{http_code}' \
    "https://api.github.com/repos/${repo}/pulls/${pr}" 2>"$work/curl.err")" || status=""

if [[ "$status" == 200 ]]; then
    cat "$work/body"
    exit 0
fi

header() {
    tr -d '\r' < "$work/headers" 2>/dev/null \
        | awk -v k="$1" 'index(tolower($0), k ":") == 1 { v = substr($0, length(k) + 2); sub(/^ +/, "", v) } END { print v }'
}

auth="unauthenticated"
[[ -z "${NVCM_GITHUB_API_TOKEN:-}" ]] || auth="authenticated"
{
    if [[ -z "$status" || "$status" == 000 ]]; then
        echo "GitHub API request for ${repo}#${pr} failed (${auth}): $(head -c 300 "$work/curl.err")"
    else
        message="$(jq -r '.message // empty' "$work/body" 2>/dev/null | head -c 300 || true)"
        echo "GitHub API returned HTTP ${status} for ${repo}#${pr} (${auth}): ${message:-no message}"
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
            echo "  Set NVCM_GITHUB_API_TOKEN to use an authenticated rate limit."
        fi
    fi
} >&2
exit 1
