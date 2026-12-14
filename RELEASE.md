# Release Process

NVIDIA Config Manager is in Developer Preview. Releases are readiness-based,
without a fixed calendar. Maintainers coordinate scope and release notes in
[CHANGELOG.md](CHANGELOG.md) and project issues.

## Branches, Versions, and Authority

Development targets `main`; contributors use topic branches and pull requests.
The protected `pull-request/*` branches are created by copy-pr-bot for approved CI.
Do not use them as development branches.

Platform tags use `X.Y.Z` for stable releases and `X.Y.Z-rc.N` for candidates.
Go bindings additionally use `bindings/go/vX.Y.Z` (including the RC suffix for
candidates). Apply Semantic Versioning: incompatible public API or configuration
changes require a major version; compatible features a minor version; compatible
fixes a patch. Document migration steps for breaking changes before promotion.

Tagging jobs require both the original operator and anyone rerunning the job
to be repository admins. Review the release commit, CI results, migration notes,
and changelog before promotion.

Tagging uses a repository write deploy key stored as `RELEASE_TAG_SSH_KEY` in the
`release-tagging` environment, restricted to `main`. The release tag ruleset
must allow repository admins and deploy keys to bypass its restrictions.

## Release Steps

Run both tagging workflows from `main`; their inputs select the source.

1. Merge reviewed changes and release notes into `main`.
1. Run **Create RC Tag** with `source_ref=main`. Keep
   `require_public_ci_success=true`. The workflow checks main ancestry and creates
   the platform and Go binding tags atomically. For a maintenance RC, use
   `source_ref=release/X.Y.Z` to tag that protected branch's tip.
   The workflow also compares the candidate with the previous stable tag. It
   fails when a non-major RC contains breaking OpenAPI changes or removed
   Nautobot apps, or when a comparison cannot complete. Removed Helm values keys
   are listed as possibly breaking and do not fail the run. If the changes are
   intended and the release notes document the migration, start a new
   **Create RC Tag** run with `allow_breaking_changes_commit` set to the full SHA
   of the reviewed commit, which the failed run reports. Rerunning the failed
   run reuses its inputs. The override applies only when the source still
   resolves to that commit, so a branch that moved since the review fails until
   the new commit is reviewed. For a non-major RC, comparisons that could not
   complete fail the run even with the override. No input bypasses an
   incomplete comparison: fix its cause, or, when the check itself can no longer
   read a file (for example, an app list in a new format, in the candidate or
   in the previous stable tag), update `.github/scripts/check-breaking-changes.py`
   on `main` first. A major RC only reports
   findings and incomplete comparisons, and the workflow tags without pausing
   for review. Before starting a major RC, run the check against the commit you
   will tag and review its findings and notes. Replace `X.Y.Z-rc.N` with the
   candidate tag, and use `origin/release/X.Y.Z` instead of `origin/main` for a
   maintenance RC:

   ```bash
   git fetch --tags origin
   COMMIT="$(git rev-parse origin/main)"
   uv run python .github/scripts/check-breaking-changes.py --release X.Y.Z-rc.N --head "$COMMIT"
   ```

   The check picks its baseline from your local tags, and the workflow picks
   its own from the remote's tags when the run starts. Before you start the
   run, confirm that the tag in the preflight's `Compared ... with` line is the
   highest stable tag on the remote below your candidate:

   ```bash
   git ls-remote --tags --refs origin | sed 's#.*refs/tags/##' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' | sort -V
   ```

   If it is not, for example because of a tag that exists only locally, fix
   your tags and repeat the preflight. A stable release published after this
   check still changes the workflow's baseline, so also compare the
   `Compared ... with` line in the workflow log.

   Then start the run with `rc_tag` set to the same `X.Y.Z-rc.N`, so the
   workflow does not compute a different version, and with
   `allow_breaking_changes_commit` set to `$COMMIT`, so it fails if the source
   resolves to any other commit. Set `source_ref` to `$COMMIT`, not `main`; a
   maintenance RC must use `source_ref=release/X.Y.Z`. For a major RC the
   override only pins the commit. On a non-major RC it also lets breaking
   findings pass, so set it there only after the review described above.
1. Validate the candidate using the project's release qualification process.
1. Run **Promote Release** for the validated candidate. The workflow promotes the
   same commit and publishes a GitHub Release using its changelog section. The
   commit must remain reachable from `main` or the matching `release/X.Y.Z` branch.
1. Verify the source tag, Go module tag, and GitHub release notes before announcing
   availability.

The implementations are [create-rc-tag.yml](.github/workflows/create-rc-tag.yml)
and [promote-release.yml](.github/workflows/promote-release.yml). Create public
tags and release notes through these workflows; local tags are for development only.

## Distribution Channels

| Artifact | Channel and behavior |
| --- | --- |
| Source and release notes | [GitHub Releases](https://github.com/dsx-ai-factory/nv-config-manager/releases); RCs are Git tags |
| Go bindings | Versioned Git module tags; see [bindings/go/README.md](bindings/go/README.md) |
| Container images | No public container registry distribution at this time; build locally from source |
| Helm chart | No public packaged-chart distribution at this time; use the chart source under `deploy/helm/` |
| Air-gap bundles | No public prebuilt bundle distribution at this time; build from source using the documented tooling |
| Python extensions | Git or sibling checkout as listed in [README.md](README.md#separately-installable-components); no public package-index distribution at this time |

Use the [installer guide](installer/README.md) and
[air-gap deployment guide](docs/install/install-airgapped.mdx) for installation.

## Verification and Support

Current tagging workflows create annotated, unsigned Git tags. They do not provide
GPG/SSH tag signatures. Do not describe these releases as cryptographically signed.

[SECURITY.md](SECURITY.md#supported-versions) is the supported-version policy.
Report vulnerabilities through NVIDIA PSIRT. Maintainers must review that table
when promoting a new release and state bug-fix and security backport decisions in
the release notes; do not infer support from the existence of an old tag.
