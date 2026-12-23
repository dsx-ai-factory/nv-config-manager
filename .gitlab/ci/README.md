# GitLab CI Variables

The GitLab pipeline is intentionally split into local includes under
`.gitlab/ci/`. Public-safe linting and tests should run in GitHub Actions.
Internal GitLab jobs keep private details behind CI/CD variables so the checked
in pipeline does not expose registry paths, scanner
credentials, scanner policy locations, deployment targets, or downstream
repository paths.

The mirror pipeline must not create Git tags or commits in the mirrored
repository. Default-branch updates run validation only: builds, tests, and
private scans. Releases happen only when an upstream semver tag is mirrored into
GitLab. Tag pipelines build and scan the tagged commit, then publish external
artifacts using `CI_COMMIT_TAG` as the version. The bundled Nautobot apps are
published to the GitLab PyPI package registry from the mirrored tag.
Release tags must be Docker-compatible semver such as `1.2.3` or
`1.2.3-rc.1`; tags with a `v` prefix or `+build` metadata are rejected by the
release pipeline.

## Job Lifecycle

Redundant pipelines use `workflow:auto_cancel:on_new_commit: interruptible`.
Secret-free pull-request builds and stateless validation jobs opt in to
`interruptible: true` so superseded work stops consuming runners. GitLab
defaults all other jobs to `interruptible: false`, which keeps release,
artifact-publishing, and test-environment deployment work protected from newer
commits. Every runner-backed job also has a job-level timeout suited to its
workload; runnerless child-pipeline trigger jobs complete immediately and do
not support the `timeout` keyword.

Configure sensitive variables as masked and protected where possible. Configure
non-secret internal names as protected variables if they should not appear in
the public repository.

## Required For Internal Build And Release

| Variable | Purpose |
| -------- | ------- |
| `NVCM_IMAGE_TARGETS` | Newline-delimited image targets, one `name\|repository_prefix\|token_variable` record per target; releases copy to every target |
| `NVCM_IMAGE_TARGET` | Image target used for builds and as the release copy source; the first `NVCM_IMAGE_TARGETS` record is used when unset |
| `NVCM_VALUES_IMAGE_TARGET` | Image target name used when publishing charts and updating downstream deployment values |
| `NVCM_IMAGE_REPOSITORY` | Legacy/default image repository prefix; when `NVCM_IMAGE_TARGETS` is set, jobs derive this from the selected image target |
| `NVCM_NGC_API_BASE` | Base registry API URL |
| `NVCM_NGC_ORG` | Registry organization used by tag existence checks |
| `NVCM_NGC_TEAM` | Registry team used by tag existence checks |
| `NVCM_CHART_TARGETS` | Newline-delimited chart targets, one `type\|repository\|token_variable\|options` record per target |
| Token variables referenced by target records | Registry credentials used for configured image and chart targets |
| `CI_PUSH_TOKEN` | Token allowed to push CI-generated commits, chart branches, and package uploads |
| `CI_PUSH_EMAIL` | Commit email used by CI-generated commits |

Image and chart target records keep each publish target on one line. Token
fields are variable names, not token values, so each target can use a
masked/protected token without embedding the secret in a list.

Example image target layout:

```text
NVCM_IMAGE_TARGETS
internal|registry.example.com/example/team|REGISTRY_TOKEN
staging|registry.example.com/staging/team|STAGING_REGISTRY_TOKEN

NVCM_IMAGE_TARGET
internal

NVCM_VALUES_IMAGE_TARGET
internal
```

Example chart target layout:

```text
NVCM_CHART_TARGETS
oci|registry.example.com/example/components|CHART_REGISTRY_TOKEN
oci|registry.example.com/staging/components|STAGING_REGISTRY_TOKEN|image_target=staging
```

Supported optional chart target options are `org`, `registry`, `username`,
`label`, and `image_target`. Set `image_target` to a name in `NVCM_IMAGE_TARGETS`
when that release chart destination must use a different image namespace. The
protected tag job passes `--release` to the chart publisher, enabling a package
with matching image repositories and release tags for each mapped destination.
The default package retained for promotion is unchanged. Legacy chart lists can
use the corresponding `NVCM_CHART_PUBLISH_IMAGE_TARGETS` list. PR promotion never
unpacks or remaps its prevalidated chart: it uploads that package verbatim,
ignoring per-target image mappings because promotion images are published only
to `NVCM_VALUES_IMAGE_TARGET`.

Builds and scans use the selected image target. After `update-version` creates
the release tags there, `publish-images-release` copies all ten project images
to the other configured image targets. Copies preserve every architecture and
the source digests, with separate credentials for each destination. Stable
releases then run `publish-latest-release` under a shared resource lock. That
job rechecks all versioned image digests before updating `latest` and
`major.minor-latest` tags, including the build source. It fetches Git tags inside
the lock: only the newest stable release updates `latest`, and only the newest
stable patch in each minor updates its alias (for example, `1.3-latest`).
Maintenance releases can advance their minor alias while `latest` stays on a
newer minor. Older retries cannot move either alias backward. RCs update neither
alias. Chart publishing waits for image copies and, for stable releases, the
latest-tag phase to succeed.
Adding a chart destination alone does not configure an image destination: add
its image target and `image_target` mapping together. Use masked, protected
service-key variables for CI publishing.

`deploy/helm/values.yaml` uses `registry.example.com/nvidia/...` placeholders
for checked-in service image repositories. Internal publishing and deployment
jobs rewrite those repositories from `NVCM_IMAGE_TARGETS` before packaging
charts or updating downstream values.

## Runner Tags And Image Overrides

| Name | Purpose |
| ---- | ------- |
| `dca` | Literal GitLab runner site/pool tag used by internal jobs |
| `linux/amd64` | Literal GitLab runner architecture tag for amd64 jobs |
| `linux/arm64` | Literal GitLab runner architecture tag for native arm64 image builds |
| `docker` | Literal GitLab runner capability tag for jobs that need Docker-capable runners |
| `NVCM_CI_IMAGE_ALPINE` | Alpine CI image |
| `NVCM_CI_IMAGE_DOCKER` | Docker CLI CI image |
| `NVCM_CI_IMAGE_DOCKER_DIND` | Docker-in-Docker service image |
| `NVCM_CI_IMAGE_GO` | Go CI image |
| `NVCM_CI_IMAGE_NODE` | Node.js CI image |
| `NVCM_CI_IMAGE_PLAYWRIGHT` | Playwright CI image |
| `NVCM_CI_IMAGE_PYTHON_311_BOOKWORM` | Python 3.11 Debian CI image |
| `NVCM_CI_IMAGE_PYTHON_313` | Python 3.13 CI image |
| `NVCM_CI_IMAGE_SONAR` | Sonar scanner image |
| `NVCM_CI_IMAGE_UBUNTU` | Ubuntu CI image |

## Internal Package Mirrors

| Variable | Purpose |
| -------- | ------- |
| `NVCM_APT_MIRROR` | Optional Ubuntu package mirror URL passed into Docker builds |
| `NVCM_APT_MIRROR_DEBIAN` | Optional Debian package mirror URL passed into Docker builds |
| `NVCM_APT_MIRROR_GPG_KEY_URL` | Optional APT mirror GPG key URL |

## Security And Quality Scans

| Variable | Purpose |
| -------- | ------- |
| `FORCE_PULSE_SCAN` | Set to `true` to force image builds and Pulse scan jobs |
| `PULSE_NSPECT_ID` | Pulse project or engagement identifier |
| `VAULT_SERVER_URL` | Vault HTTPS URL and GitLab ID token audience for Pulse |
| `VAULT_NAMESPACE` | Vault namespace containing the Pulse SSA mount and GitLab auth mount |
| `VAULT_AUTH_PATH` | GitLab JWT auth mount, without the `auth/` prefix |
| `VAULT_AUTH_ROLE` | Read-only JWT role restricted to the mirror project and protected refs |
| `NVCM_PULSE_VAULT_MOUNT` | SSA engine mount; Pulse reads its `issue/creds` endpoint |
| `NV_CONFIG_MANAGER_CONTAINER_SCAN_POLICY_TOKEN` | Token that can read the internal container scan policy file |
| `NVCM_CONTAINER_SCAN_POLICY_PROJECT` | URL-encoded GitLab project path for the internal scan policy project |
| `NVCM_CONTAINER_SCAN_POLICY_FILE` | URL-encoded internal scan policy file path |
| `NVCM_CONTAINER_SCAN_POLICY_REF` | Ref for the internal scan policy file, defaults to `main` |
| `SONAR_HOST_URL` | SonarQube URL |
| `SONAR_TOKEN` | Token authorized to analyze the SonarQube project and export its report |
| `NVCM_SONAR_PROJECT_KEY` | SonarQube project key; configure as a protected CI/CD variable |

SonarQube runs on every mirrored default-branch commit as an informational,
post-merge report. Both Sonar jobs intentionally use `allow_failure: true` and
do not gate upstream code. The default-branch Python test jobs run before every
scan so all configured coverage reports are available; the scanner skips an
analysis rather than replacing valid dashboard coverage with 0% if an expected
artifact is missing. Generated Go API clients under `bindings/go/` are excluded
from Sonar analysis.

Pulse scan jobs use the versioned Pulse `scan-images` CI/CD component. The
component scans each published image from the selected `NVCM_IMAGE_TARGETS`
repository for both `linux/amd64` and `linux/arm64`, mints a fresh SSA token at
scan time, and applies the configured internal policy file fetched from
`NVCM_CONTAINER_SCAN_POLICY_PROJECT`. The matrix also scans the exact pinned
upstream oauth2-proxy image shipped by the Helm chart on both architectures.

The runner fetches SSA `client_id` and `secret` through GitLab's native Vault
resolver before each scan and provides temporary files to the setup script.
The script reads them and exports `SSA_CLIENT_ID` and `SSA_CLIENT_SECRET` for
the scanner, replacing the component's Vault sidecar setup. There is no fallback to
stored SSA CI variables. Configure the Vault variables as protected, and grant
the JWT role only `read` on `<mount>/issue/creds`, bound to the mirror project
and protected refs. Remove the old SSA variables after a Vault-backed scan succeeds.

## Non-Production Promote Pipeline

The GitOps promote flow (`pr-build.yml` + `promote-test-envs.yml`) builds a PR
once into immutable artifacts (a versioned OCI Helm chart plus images referenced
by digest) and promotes them by committing a machine-written `deploy-state.yaml`
to the environment's branch in the downstream ArgoCD values repository. It
targets ONLY the explicitly allowlisted non-production environments;
production stays on the tag-driven release flow.

Security model: after copy-pr-bot's `/ok to test` gate, the image build runs
automatically on the unprotected `pull-request/<n>` mirror ref with no secrets
(no registry login; images are handed over as job artifacts). A push webhook
independently creates a request pipeline from the protected `main`
configuration; no credential is handed to PR-controlled YAML. The environment
buttons and credentialed promote jobs run only from that trusted configuration
and only operate on the finished artifacts. Because of that split, **every
secret CI/CD variable in this project and its groups must be flagged
Protected** - unprotected variables are visible to the untrusted
`pull-request/*` builds. Never protect `pull-request/*` refs.

The PR's own certificate audit provides early feedback. Before promotion,
`test-promote-audit-images` independently checks the image archives using the
protected main checkout. It passes no CI variables or registry credentials to
the checker; Node runs without network access or host mounts. GitLab still
provides protected variables to trusted job orchestration. The push job requires
this audit to succeed and verifies each downloaded archive against its audit
hash. Main/tag builds audit both architectures and publish multi-architecture
manifests from the exact audited digests, without resolving the tags again.

| Variable | Purpose |
| -------- | ------- |
| `NV_CONFIG_MANAGER_VALUES_PUSH_TOKEN` | Token with write access to the downstream values repository; protected + masked |
| `NVCM_VALUES_REPO_PATH` | Downstream values repository path |
| `NV_CONFIG_MANAGER_VALUES_REPO_URL` | Optional full downstream values repo override |
| `NVCM_MIRROR_API_TOKEN` | Project access token (Reporter, `read_api`) used to verify the source pipeline/job and artifact jobs; protected + masked |
| `NVCM_TEST_ENV_TARGETS` | One record per env: `env\|env_branch\|namespace\|release_name\|baseline_values\|state_dir\|argocd_application[\|shared_values]`. The optional eighth field supplies a shared overlay (see `scripts/test_env_config.sh`). Only environments with a record can be promoted, rolled back or released, so this variable is the non-production allowlist. |
| `NVCM_PR_PROMOTION_ENVS` | Space-separated environments that accept PR builds, each with an `NVCM_TEST_ENV_TARGETS` record. The request pipeline generates one **promote-to-&lt;env&gt;** button per entry, up to 100. Protected, scope `*` (the request and button pipelines have no GitLab environment). |
| `NVCM_CHART_REPO` | Helm repo URL ArgoCD reads the promoted chart from, e.g. `https://helm.ngc.nvidia.com/nvidian/cfa` (must match the `ngc` target in `NVCM_CHART_TARGETS`); written into deploy-state as `chartRepo` |
| `NVCM_ARGOCD_SERVER` | ArgoCD API base URL used by the post-deployment health gate |
| `NVCM_ARGOCD_AUTH_TOKEN` | Protected, masked, and hidden token for a read-only ArgoCD role allowed to `get` only the allowlisted Applications; disable **Expand variable reference** and confirm the saved variable remains masked |
| `NVCM_ARGOCD_APPLICATION_NAMESPACE` | Optional namespace containing the allowlisted Applications; uses the deployment default when unset |
| `NVCM_ARGOCD_PROJECT` | Required ArgoCD project containing the allowlisted Applications |
| `NVCM_ARGOCD_SYNC_TIMEOUT` / `NVCM_ARGOCD_POLL_INTERVAL` | Optional health-gate tuning in seconds; defaults to 1800 / 10. The sync timeout may be lowered but must not exceed 1800, preserving headroom under the job's 35-minute timeout; the poll interval must be greater than zero |
| `NVCM_UPSTREAM_GITHUB_REPO` | Optional override for the upstream GitHub repo checked by the stale-HEAD guard (default `dsx-ai-factory/nv-config-manager`) |
| `NVCM_GITHUB_APP_ID` | Numeric ID of the GitHub App used for the PR-open check. Protected, exact environment scope `ci/github-pr-lookup` |
| `NVCM_GITHUB_APP_INSTALLATION_ID` | Numeric ID of the App installation on the upstream organization. Protected, exact environment scope `ci/github-pr-lookup` |
| `NVCM_GITHUB_APP_PRIVATE_KEY` | GitLab **File** variable containing the App's PEM private key; its environment value is the temporary file path. Protected, exact environment scope `ci/github-pr-lookup`; disable variable expansion |

Create an organization-owned GitHub App and install it on the upstream repo with
**Pull requests: Read-only** and **Metadata: Read-only**. It needs no webhooks or
organization permissions. An App Manager generates its private key. In the
GitLab mirror project's **Settings > CI/CD > Variables**, configure the three
variables above; paste the entire PEM into the **File** variable. Multiline PEM
values generally cannot be masked, so keep the variable protected, restrict
settings access and never print it. All three variables must use the exact
`ci/github-pr-lookup` environment scope. Only `test-promote-build` declares this
environment, with `action: access` so the lookup creates no deployment. The
reserved `ci/` namespace is outside the target-name syntax accepted by the
pipeline rules for dynamic deployment, rollback and release jobs. Those jobs
must be excluded before Runner injects variables; validation inside a job's
script is too late. Do not use a scope such as `github-pr-lookup` that is also
a valid target name. Remove any existing `*`- or `github-pr-lookup`-scoped
copies, including inherited group variables: protected
refs alone would expose the signing key to unrelated build and test jobs.
Narrowing the token in the helper does not constrain a stolen signing key,
which can request the installation's full granted permissions.

Before enabling the File variable, a runner administrator must set
`debug_trace_disabled = true` in the runner's `[[runners]]` configuration and
verify it is effective. Only then assign that runner the
`nvcm-github-app-signing` tag, alongside `dca`, `linux/amd64`, and `docker`.
`test-promote-build` requires all four tags and stays pending without a matching
runner. Do not add the signing tag to an unverified shared runner or remove it
from the job to work around a pending pipeline. Runner creates File variables
before the helper starts; debug tracing can log the unmasked PEM during that
step, before `set +x` takes effect. A YAML `CI_DEBUG_TRACE: "false"` setting is
overridable and is not a substitute for runner-side enforcement. See
[Runner configuration](https://docs.gitlab.com/runner/configuration/advanced-configuration.html#the-runners-section)
and [environment scopes](https://docs.gitlab.com/ci/environments/#limit-the-environment-scope-of-a-cicd-variable).

Rotate the key by adding a new App key,
updating the File variable and validating a promotion before deleting the old key.

Each PR lookup signs a short-lived RS256 JWT and exchanges it for an installation
token, narrowed to the requested repository and read-only PR metadata. GitHub's
installation tokens expire after one hour; jobs mint a fresh token each time.
JWTs and tokens are sent to curl on stdin and never exported in dotenv artifacts.
The private key and installation token belong only in protected promotion jobs,
never the PR's untrusted build. The mirror's existing SSH deploy key continues
to fetch Git data; it cannot authenticate GitHub API calls.

With all three App variables absent, the check remains anonymous and shares
GitHub's 60-requests-per-hour budget with other jobs on the runner's IP. Once any
App variable is set, missing/invalid configuration or a failed token exchange
fails the lookup without falling back to anonymous access. The existing explicit
outage override below still applies.

For an environment with a shared overlay, Helm renders shared values first,
then the cell baseline, then human overrides and image digest parameters.
Both baseline layers are validated at the same downstream main revision and
snapshotted onto the environment branch with deployment state. Rollback restores
both layers from the requested deployment commit; release/reset refreshes both
from main. Human overrides remain untouched by promotion and rollback. Existing
seven-field records keep their current behavior; an empty eighth field also
disables the overlay. When enabling an overlay, seed its path on the environment
branch before switching the ApplicationSet. A rollback target must contain all
configured layers.

The ArgoCD token should come from a project role with only this policy:

```text
p, proj:<project>:nvcm-promoter, applications, get, <project>/<test-application>, allow
```

Add the policy line once for each allowlisted Application, substituting
the deployment's project and Application names.

The observer cannot start or terminate an ArgoCD operation. Keep its token
available only to the protected promotion pipeline; never expose it to a PR
build job. The target Application must use multiple sources and automated sync;
the observer only reports convergence and never starts the rollout itself.

Runbooks:

- **Deploy a PR**: a vetted `pull-request/<n>` mirror sync automatically starts
  the no-secrets build and a protected `main` request pipeline named for the
  PR. That pipeline generates a child pipeline with one **promote-to-&lt;env&gt;**
  button per environment in `NVCM_PR_PROMOTION_ENVS`; select one. There is no separate
  **Run pipeline** step and no variables to enter. The runnerless button creates
  a same-project child pipeline, which waits for the build if necessary. The
  request validator does not occupy a runner while the PR build runs, and the
  child is intentionally triggered without a status-mirroring strategy so a
  promotion failure does not replace the default branch's ref status. The
  small request validator still fails visibly for a malformed or superseded
  webhook event; the newer sync creates the later request pipeline. The
  protected promotion verifies
  the webhook payload, original build pipeline, PR SHA, trusted button job,
  and environment, then pushes images (capturing digests) and publishes the
  chart as
  `0.0.0-pr<n>.<sha>`, validates the render against the environment's baseline
  + overrides, commits the deploy-state, and succeeds only after ArgoCD reports
  that exact chart and env-branch commit as `Synced` and `Healthy` following a
  successful operation. The gate is read-only; if rollout does not converge,
  it reports the last observed state for investigation in ArgoCD or Kubernetes.
  Re-vet and sync a newer PR snapshot when a fresh build is needed.
  - What deploys is the *vetted snapshot*, which can lag the PR's live HEAD
    (untrusted authors re-copy only on `/ok to test`). If they differ, the run
    warns and proceeds; to deploy newer commits, re-vet them first. Set
    `NVCM_PROMOTE_REQUIRE_PR_HEAD=true` to hard-fail instead when the snapshot
    lags PR HEAD.
  - The run refuses a closed PR, and **fails closed if GitHub can't be reached**
    to confirm the PR is open. The job log shows GitHub's status, error message
    and rate-limit headers, including errors exchanging an App token. Configure
    the GitHub App variables above to avoid the shared unauthenticated rate limit. Set
    `NVCM_PROMOTE_ALLOW_UNVERIFIED_PR_STATE=true` to override during a GitHub
    outage.
- **Rollback** (run a pipeline on the default branch, as a role allowed to set
  pipeline variables): set only
  `NVCM_PROMOTE_ENV`, start `test-rollback-env`. Without
  `NVCM_ROLLBACK_TO` it lists recent deploy-states and fails; re-run with
  `NVCM_ROLLBACK_TO=<env-branch commit sha>` to restore that exact snapshot -
  chart version, digests, and the baseline values that state was rendered
  against. Both the deploy-state and the baseline snapshot are taken from that
  one commit, so the restore does not depend on the values repo's `main`.
- **Free a slot** (run a pipeline on the default branch, as above): set only
  `NVCM_PROMOTE_ENV`, start `test-release-env`. It
  resets the env's deploy-state, overrides and baseline snapshot to the
  canonicals on the values repo's `main`.

### Where the baseline lives

ArgoCD refuses a multi-source Application that references one repository at two
revisions, so the appset cannot read baseline values from the values repo's
`main` while reading overrides from the env branch. Everything it renders comes
from a single revision - the env branch.

The promote pipeline therefore **snapshots** the baseline onto the env branch,
in the same commit as `deploy-state.yaml`. `main` stays the source of truth
(humans edit it via MR); the snapshot is what deploys, and it refreshes on every
promote or release.

Two consequences worth knowing:

- A baseline change merged to the values repo's `main` does not reach an
  environment until the next promote or release copies it across.
- `deploy-state.yaml`'s `baselineRevision` is **provenance only** - it records
  which `main` SHA the snapshot came from. Nothing renders from it.

Project settings required (GitLab UI):

- Maximum artifacts size ≥ 1.5 GB (the build hands images over as artifacts).
- Pull mirroring must replicate `pull-request/*` branches.
- Only `main` and release-tag patterns protected; `pull-request/*` unprotected.
- Create a pipeline trigger token whose owner can run pipelines on protected
  `main`. Store it only in a **Push events** project webhook with URL
  `https://<gitlab>/api/v4/projects/<project-id>/ref/main/trigger/pipeline?token=<token>`.
  Select **Wildcard pattern** with `pull-request/*`; do not enable pipeline
  events. No trigger token is exposed as a CI/CD variable.
- On GitLab Self-Managed, the administrator must allow webhook requests to the
  instance's own hostname (Settings > Network > Outbound requests), or add that
  hostname to the local-request allowlist.
- Protect the GitLab environment of every `NVCM_TEST_ENV_TARGETS` record,
  including environments that take no PR builds, and grant deploy access only
  to the people or groups allowed to promote, roll back or release it.
- Set **Minimum role to use pipeline variables** to Maintainer or Owner.
  Pipeline variables outrank project variables, so anyone allowed to set them
  on a default-branch pipeline could supply their own `NVCM_PROMOTE_ENV` and
  `NVCM_TEST_ENV_TARGETS` and point rollback or release at another
  environment's branch, outside that environment's deploy access list. Do not
  select No one: rollback and release are started by setting
  `NVCM_PROMOTE_ENV` on a new pipeline.
- The **values repo** (`NVCM_VALUES_REPO_PATH`) must allow this project in its
  inbound **job token allowlist**. `test-promote-chart` reads the baseline and
  overrides with `CI_JOB_TOKEN` rather than the push token, since it only reads;
  without the allowlist entry that clone fails with an auth error. Only the
  deploy-state / rollback / release jobs use
  `NV_CONFIG_MANAGER_VALUES_PUSH_TOKEN`, and only they write.

### Adding or removing an environment

Each path reads its environments from a different place:

| Path | Environments come from |
| ---- | ---------------------- |
| PR promotion | `NVCM_PR_PROMOTION_ENVS`; each entry also needs a record |
| Rollback and release | The `NVCM_TEST_ENV_TARGETS` records |
| Main and RC promotion | The buttons in `deploy-main-test-envs.yml` and the list in `scripts/prepare_main_promotion.sh`; each also needs a record |

An environment added only to the variables therefore gets PR, rollback and
release jobs, but no main or RC button.

To add an environment, first make its ApplicationSet read the env branch, seed
the branch and configure its ArgoCD connection. Then add its record, and list
it in `NVCM_PR_PROMOTION_ENVS` if it accepts PR builds. Nothing checks
readiness before a write: the record alone enables rollback and release, and
the convergence check of a PR promotion runs only after the values push.

To stop PR promotion to an environment, remove it from
`NVCM_PR_PROMOTION_ENVS`. The promotion validator rereads the variable, so
generated buttons that already exist are then rejected. Request pipelines
created before buttons were generated have fixed buttons that do not read the
variable, so cancel those pipelines as well. Do not rely on their artifacts
expiring after 3 days: when the project keeps artifacts from the most recent
successful jobs, the latest one stays usable until a newer default-branch
pipeline succeeds.

To remove an environment, remove it from `NVCM_PR_PROMOTION_ENVS` and delete
its record, which disables rollback and release. A PR entry with an invalid
name, no record or a malformed record gets no button and is rejected by the
validator; the button generator logs a warning and the other environments are
unaffected.

A default-branch pipeline started with any `NVCM_PROMOTE_ENV` value skips the
regular build, test and scan jobs. A mistyped name therefore offers no
rollback or release job and does not rebuild or republish images.

### Deploy a main build

After a protected main push builds successfully, start `deploy-main-to-test`,
`deploy-main-to-test01`, `deploy-main-to-kiwi-qa`, or `deploy-main-to-demo01` in
that build's pipeline. No variables or release tag are needed. The child checks
its parent button and successful build jobs, publishes the packaged chart as
`0.0.0-main.<full commit SHA>`, and deploys the recorded multi-architecture image
digests. Chart and image artifacts expire after one week; use a newer build if
they have expired. A failed deployment does not change the parent build status.

Every target needs a protected environment with the existing operator ACL,
a protected `NVCM_TEST_ENV_TARGETS` record, and a seeded env branch in the values
repository. Demo uses target `demo01`; adopt its ApplicationSet into the state
flow and configure its demo-scoped ArgoCD connection before setting the protected
`NVCM_DEMO_PROMOTION_READY=true` variable to expose its main and RC buttons. The
flag gates only those two buttons; it does not gate PR promotion, rollback or
release. Scope it to all environments (`*`) so the button rules can read it.
Main promotions preserve overrides and use the
same rendering, hold, rollback, and ArgoCD convergence checks as PR promotions.
CI configuration changes also rebuild artifacts so their pipeline can offer the
buttons. Documentation-only commits continue to skip artifact builds.

### Deploy an RC tag

A protected RC tag such as `1.4.0-rc.4` offers `deploy-rc-to-test`,
`deploy-rc-to-test01`, `deploy-rc-to-kiwi-qa`, and `deploy-rc-to-demo01` after
`update-version` and `helm-publish-release` succeed. These buttons use the tag's
published chart version and recorded release-image digests. They preserve the
same values overrides and use the same render and ArgoCD convergence gates as
main promotion. Demo retains its setup readiness gate for RCs too.

The tag's commit must contain this pipeline configuration; older tags do not
acquire buttons retroactively. Chart and digest artifacts expire after one week.
Stable release tags and other prerelease names do not expose these RC buttons.

### Promotion operator retries

The child preparation job must run as the operator who started its parent
button. Another operator retrying only that child job is rejected. To take over,
start the target's parent promotion button yourself so GitLab records matching
operator provenance.

### Upstream release-tag trust

GitLab's protected tag pattern does not establish who created a mirrored tag.
Before using RC promotion, configure an active GitHub tag ruleset covering
`*.*.*` and `bindings/go/v*.*.*` that restricts creation, updates, and deletion
to repository admins or a narrowly controlled release identity. This policy
must be enforced by GitHub; a check in the tagged commit's own workflow cannot
protect against arbitrary tagged CI configuration.

The RC workflow's admin/source checks cover workflow-driven tags only. It uses
a repository write deploy key stored as `RELEASE_TAG_SSH_KEY` in the main-only
`release-tagging` environment. Allow deploy keys in the tag ruleset bypass;
this applies to every write deploy key on the repository. Keep other deploy
keys read-only and do not give `GITHUB_TOKEN` a repository-wide tag bypass.

## Offline Installer Resources

`build:installer` builds `nvcm-installer-<version>.tar.gz` and its SHA-256
sidecar automatically for every release tag, including RCs. Installer changes
also build on the default branch; other pipelines can build manually.
`test:installer-offline` verifies the checksum, bootstraps the bundled Python
and wheels with package-index access disabled, and checks the test and PVC
updater commands. `publish:installer-ngc` publishes only after those checks pass.
The archive contains one root directory with `install.sh`, the installer wheel,
vendor wheels, and runtimes for Linux and macOS on AMD64 and ARM64. It contains
no charts or container images. Charts and all ten release images use the
existing destination lists above.

Configure these variables on the internal mirror:

| Variable | Purpose |
| -------- | ------- |
| `NVCM_CI_IMAGE_NGC` | Pinned CI image containing Bash, curl, and the NGC CLI |
| `NVCM_INSTALLER_NGC_PATH` | Resource destination as `org/team` |
| `NVCM_INSTALLER_NGC_RESOURCE` | Resource name; defaults to `nvcm-installer` |
| `NVCM_INSTALLER_NGC_TOKEN_VAR` | Name of the masked/protected token variable |

The upload retains versioned filenames and includes the checksum sidecar.
The publisher reserves each version with an atomic NGC create request before
uploading. Lookup errors and reservation conflicts fail closed, including an
existing unfinished upload. A failed reservation or upload needs investigation;
the job never deletes or resumes a version from an earlier attempt. NGC CLI
4.8.2 was verified to upload into a newly reserved version and finalize it.
Existing published versions are never overwritten. Configure image and chart
destinations using the same service key where its permissions allow, with a
chart `image_target` mapping to the matching image destination. Destination
names and service keys belong in GitLab variables, never in this repository.

For a local build, run:

```bash
bash deploy/airgapped/create-installer.sh 1.2.3 /tmp/nvcm-installer-dist
bash .gitlab/ci/scripts/test_installer_bundle.sh /tmp/nvcm-installer-dist
```

The full bundle builder remains available for deployments that need local
image archives. CI no longer bundles images or uploads full bundles to S3.
