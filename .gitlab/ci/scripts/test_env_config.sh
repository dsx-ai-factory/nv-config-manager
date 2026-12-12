#!/usr/bin/env bash
# Resolve an allowlisted non-production environment's deployment configuration from the
# NVCM_TEST_ENV_TARGETS CI variable (GHF: env branch/namespace/path names are
# internal details, so they live in protected GitLab variables, not in this
# public file). Prints shell exports; callers eval the output, mirroring
# image_target_env.sh.
#
# Usage: eval "$(test_env_config.sh <env>)"
#
# NVCM_TEST_ENV_TARGETS holds one record per line:
#   env|env_branch|namespace|release_name|baseline_values|state_dir|argocd_application[|shared_values]
# The optional eighth field is a shared overlay, rendered before baseline_values.
# Existing seven-field records continue to render without an overlay.
# Example:
#   test|<env-branch>|<namespace>|<release>|<baseline-values>|<state-dir>|<argocd-application>
#
# Exports: NVCM_ENV, NVCM_ENV_BRANCH, NVCM_ENV_NAMESPACE,
#          NVCM_ENV_RELEASE_NAME, NVCM_ENV_BASELINE_VALUES,
#          NVCM_ENV_STATE_DIR, NVCM_ENV_ARGOCD_APPLICATION, NVCM_ENV_SHARED_VALUES
set -euo pipefail

trim() {
  local value="$1"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  printf '%s' "$value"
  return 0
}

shell_export() {
  local name="$1"
  local value="$2"
  printf 'export %s=%q\n' "$name" "$value"
  return 0
}

requested_env="$(trim "${1:?usage: test_env_config.sh <env>}")"

# This script is the point where an environment name becomes a concrete
# branch, namespace and release name. Only environments with a record in the
# protected NVCM_TEST_ENV_TARGETS variable resolve, so that variable is the
# non-production allowlist; production is deployed by the tag-driven release
# flow, not this one. Names are checked before use because they also become
# job and environment names.
if [[ ! "$requested_env" =~ ^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$ ]]; then
  echo "Refusing to resolve invalid environment name '${requested_env}'." >&2
  exit 1
fi

records="${NVCM_TEST_ENV_TARGETS:-}"

if [[ -z "$records" ]]; then
  echo "NVCM_TEST_ENV_TARGETS is empty or unset (protected variable; only available on protected refs)." >&2
  exit 1
fi

while IFS= read -r raw_record; do
  record="$(trim "$raw_record")"
  [[ -z "$record" || "$record" == \#* ]] && continue
  # Check only the requested record, so another environment's malformed
  # record cannot stop this one from resolving.
  [[ "$(trim "${record%%|*}")" == "$requested_env" ]] || continue

  separators="${record//[!|]/}"
  if (( ${#separators} != 6 && ${#separators} != 7 )); then
    echo "NVCM_TEST_ENV_TARGETS record must contain seven fields, plus an optional shared-values field." >&2
    exit 1
  fi
  IFS='|' read -r env env_branch namespace release_name baseline_values state_dir argocd_application shared_values <<< "$record"
  env="$(trim "$env")"
  [[ "$env" == "$requested_env" ]] || continue

  env_branch="$(trim "$env_branch")"
  namespace="$(trim "$namespace")"
  release_name="$(trim "$release_name")"
  baseline_values="$(trim "$baseline_values")"
  state_dir="$(trim "$state_dir")"
  argocd_application="$(trim "${argocd_application:-}")"
  shared_values="$(trim "${shared_values:-}")"
  for field in env_branch namespace release_name baseline_values state_dir argocd_application; do
    if [[ -z "${!field}" ]]; then
      echo "NVCM_TEST_ENV_TARGETS record for '${env}' is missing field '${field}'." >&2
      exit 1
    fi
  done

  shell_export NVCM_ENV "$env"
  shell_export NVCM_ENV_BRANCH "$env_branch"
  shell_export NVCM_ENV_NAMESPACE "$namespace"
  shell_export NVCM_ENV_RELEASE_NAME "$release_name"
  shell_export NVCM_ENV_BASELINE_VALUES "$baseline_values"
  shell_export NVCM_ENV_STATE_DIR "$state_dir"
  shell_export NVCM_ENV_ARGOCD_APPLICATION "$argocd_application"
  shell_export NVCM_ENV_SHARED_VALUES "$shared_values"
  exit 0
done <<< "$records"

echo "No NVCM_TEST_ENV_TARGETS record found for environment '${requested_env}'." >&2
exit 1
