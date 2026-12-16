#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
test_dir="$(mktemp -d)"
trap 'rm -rf "$test_dir"' EXIT
script="$repo_root/.gitlab/ci/scripts/github_pr_json.sh"
export MOCK_LOG="$test_dir/curl.log"

# Records argv and the stdin config, then answers like api.github.com for the
# MOCK_STATUS scenario.
curl() {
    local headers='' body='' previous='' arg
    for arg in "$@"; do
        [[ "$previous" != -D ]] || headers="$arg"
        [[ "$previous" != -o ]] || body="$arg"
        previous="$arg"
    done
    printf 'ARGV %s\n' "$*" >> "$MOCK_LOG"
    sed 's/^/STDIN /' >> "$MOCK_LOG"
    case "$MOCK_STATUS" in
        200)
            printf 'HTTP/2 200\r\n\r\n' > "$headers"
            echo '{"state":"open","head":{"sha":"abc"}}' > "$body"
            printf 200 ;;
        403)
            printf 'HTTP/2 403\r\nX-RateLimit-Limit: 60\r\nX-RateLimit-Used: 60\r\nX-RateLimit-Remaining: 0\r\nX-RateLimit-Reset: 1700000000\r\n\r\n' > "$headers"
            echo '{"message":"API rate limit exceeded for 192.0.2.1."}' > "$body"
            printf 403 ;;
        404)
            printf 'HTTP/2 404\r\n\r\n' > "$headers"
            echo '{"message":"Not Found"}' > "$body"
            printf 404 ;;
        down)
            echo 'curl: (6) Could not resolve host: api.github.com' >&2
            printf 000
            return 6 ;;
    esac
}
export -f curl

absent() {
    if grep -q "$@"; then echo "Unexpected match: $*" >&2; exit 1; fi
}

expect_fail() {
    if bash "$script" example/repo 7 > "$test_dir/out" 2> "$test_dir/err"; then
        echo "Expected failure for $MOCK_STATUS" >&2; exit 1
    fi
    [[ ! -s "$test_dir/out" ]] || { echo "Printed a body on failure for $MOCK_STATUS" >&2; exit 1; }
}

# Success prints the PR JSON, unauthenticated by default.
unset NVCM_GITHUB_API_TOKEN
export MOCK_STATUS=200
[[ "$(bash "$script" example/repo 7 | jq -r .state)" == open ]]
grep -q 'api.github.com/repos/example/repo/pulls/7' "$MOCK_LOG"
absent -i authorization "$MOCK_LOG"

# With a token, it is sent as a header on stdin, never in argv or output.
: > "$MOCK_LOG"
export NVCM_GITHUB_API_TOKEN=test-token-value
bash "$script" example/repo 7 > /dev/null
grep -q '^STDIN header = "Authorization: Bearer test-token-value"' "$MOCK_LOG"
grep '^ARGV' "$MOCK_LOG" > "$test_dir/argv"
absent test-token-value "$test_dir/argv"

# Rate limiting reports the status, GitHub's message and the limit headers.
unset NVCM_GITHUB_API_TOKEN
export MOCK_STATUS=403
expect_fail
grep -q 'HTTP 403 for example/repo#7 (unauthenticated): API rate limit exceeded' "$test_dir/err"
grep -q 'rate limit: 60/60 used, 0 remaining' "$test_dir/err"
grep -q 'Set NVCM_GITHUB_API_TOKEN' "$test_dir/err"

export NVCM_GITHUB_API_TOKEN=test-token-value
expect_fail
grep -q '(authenticated)' "$test_dir/err"
absent test-token-value "$test_dir/err"
absent 'Set NVCM_GITHUB_API_TOKEN' "$test_dir/err"
unset NVCM_GITHUB_API_TOKEN

export MOCK_STATUS=404
expect_fail
grep -q 'HTTP 404 for example/repo#7 (unauthenticated): Not Found' "$test_dir/err"

export MOCK_STATUS=down
expect_fail
grep -q 'failed (unauthenticated): curl: (6) Could not resolve host' "$test_dir/err"

printf 'GitHub PR lookup checks passed (success, token handling, rate limit, not found, unreachable).\n'
