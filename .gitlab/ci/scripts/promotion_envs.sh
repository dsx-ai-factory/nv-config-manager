#!/usr/bin/env bash
# List or check the non-production promotion environments.
#
# Environment names are internal, so they are not in this public repository.
# They come from protected CI/CD variables, which GitLab exposes only to jobs
# on protected refs (the default branch), never to pull-request build
# pipelines:
#   NVCM_TEST_ENV_TARGETS   one record per environment; its first field is
#                           the environment name (see test_env_config.sh)
#   NVCM_PR_PROMOTION_ENVS  space-separated environments that accept PR
#                           builds; each must also have a target record
#
# Usage:
#   promotion_envs.sh list [pr]        print the environments
#   promotion_envs.sh check <env> [pr] exit 0 if <env> is listed
# With "pr", only environments that accept PR builds are considered.
set -euo pipefail
# Word-split the space-separated list without expanding globs.
set -f

fail() {
    echo "ERROR: promotion environments: $*" >&2
    exit 1
}

usage() {
    echo "usage: promotion_envs.sh list [pr] | check <env> [pr]" >&2
    exit 2
}

mode="${1:-}"
case "$mode" in
    list) requested=""; scope="${2:-}" ;;
    check) requested="${2:-}"; scope="${3:-}"; [[ -n "$requested" ]] || usage ;;
    *) usage ;;
esac
[[ -z "$scope" || "$scope" == "pr" ]] || usage

[[ -n "${NVCM_TEST_ENV_TARGETS:-}" ]] \
    || fail "NVCM_TEST_ENV_TARGETS is empty or unset (protected variable; only available on protected refs)"

valid_name() {
    # Names become job names, environment names and YAML values downstream.
    [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$ ]] || fail "invalid environment name '$1'"
}

targets=()
while IFS= read -r record; do
    record="${record#"${record%%[![:space:]]*}"}"
    [[ -z "$record" || "$record" == \#* ]] && continue
    env="${record%%|*}"
    env="${env%"${env##*[![:space:]]}"}"
    valid_name "$env"
    targets+=("$env")
done <<<"$NVCM_TEST_ENV_TARGETS"

has_target() {
    local target
    for target in ${targets[@]+"${targets[@]}"}; do
        [[ "$target" == "$1" ]] && return 0
    done
    return 1
}

listed() {
    local listed_env
    for listed_env in ${envs[@]+"${envs[@]}"}; do
        [[ "$listed_env" == "$1" ]] && return 0
    done
    return 1
}

envs=()
if [[ "$scope" == "pr" ]]; then
    for env in ${NVCM_PR_PROMOTION_ENVS:-}; do
        valid_name "$env"
        listed "$env" && continue
        has_target "$env" || fail "'${env}' is in NVCM_PR_PROMOTION_ENVS but has no NVCM_TEST_ENV_TARGETS record"
        # Resolve the whole record now, so a malformed one fails before any
        # image or chart is published rather than in the chart job.
        bash "$(dirname "${BASH_SOURCE[0]}")/test_env_config.sh" "$env" >/dev/null \
            || fail "the NVCM_TEST_ENV_TARGETS record for '${env}' does not resolve"
        envs+=("$env")
    done
    # validate_promote_request.sh reads one page of 100 button bridges.
    (( ${#envs[@]} <= 100 )) || fail "NVCM_PR_PROMOTION_ENVS lists ${#envs[@]} environments; the maximum is 100"
else
    envs=(${targets[@]+"${targets[@]}"})
fi

if [[ "$mode" == "list" ]]; then
    (( ${#envs[@]} )) && printf '%s\n' "${envs[@]}"
    exit 0
fi
for env in ${envs[@]+"${envs[@]}"}; do
    [[ "$env" == "$requested" ]] && exit 0
done
fail "'${requested}' is not a${scope:+ PR} promotion environment"
