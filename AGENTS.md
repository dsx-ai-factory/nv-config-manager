# Agent Instructions

## Scope and Credentials

Agents may inspect the repository, propose and implement focused code or
documentation changes, and run relevant local validation for the requested task.
Preserve unrelated work and report what changed, checks run, and remaining gaps.

Publishing releases, deploying to shared environments, changing repository
permissions, rewriting shared Git history, and accessing production data are
outside routine code-editing scope. Obtain explicit authorization for those
operations. Never bypass review, signing, or CI approval controls.

Never commit credentials, tokens, private keys, production configuration, or
customer data. Use placeholders in examples and the existing secret injection
mechanisms. Do not print credentials in logs or copy them into prompts, issues,
or test artifacts. Report suspected exposure privately using [SECURITY.md](SECURITY.md);
rotation and history remediation require coordination with the credential owner.

## Application configuration policy

The shared INI is the canonical source of application configuration. Strongly
avoid adding environment variables for feature flags, endpoints, listeners,
timeouts, intervals, state paths, or other configuration details. Do not add a
new environment override merely to wire a container or Helm template; use the
INI and its existing configuration loader instead.

Environment inputs are a last resort for runtime metadata or integration inputs
that cannot reasonably live in the INI, such as Kubernetes pod addresses and the
INI file location. Explain and document a concrete need for any exception.
Update all applicable INI generators, the sample INI, docs, and tests together.

Preserve existing environment inputs throughout the current major version for
semantic-version compatibility, including container-only upgrades using an older
chart/INI. Prefer explicit INI settings; use the legacy environment value only
when the corresponding INI setting is absent. Preserve established explicit CLI
overrides and role-specific fallback behavior. Do not emit deprecated environment
variables from new charts. Add regression tests for old INI plus legacy env and
for precedence when both sources are present.

Mark compatibility fallbacks in code as deprecated, with removal planned for the
next major release (2.0 for current 1.x inputs). Removing them is a major-version
change, not cleanup for a minor or patch release.

## Project Map and Validation

- `src/nv_config_manager/`: Python services.
- `tests/`: service unit tests, and integration tests in `tests/integration/`.
- `ci/tests/`: build, container, and CI tooling tests, run with `make test-ci`.
- `packages/` and `plugins/`: shared libraries and DCIM integrations.
- `installer/`: deployment configuration, CLI, TUI, and installer tests.
- `ui/`: Next.js UI and Playwright tests.
- `build/`, `components/`, and `deploy/helm/`: containers and deployment assets.
- `deploy/helm/tests/`: Helm chart render tests.
- `.github/workflows/` and `.gitlab/ci/`: public validation and mirrored CI.
- `docs/`: Fern pages; see [docs/README.md](docs/README.md) for publishing and checks.

Use [CONTRIBUTING.md](CONTRIBUTING.md) for coding and review requirements,
[README.md](README.md#testing) for test commands, and [RELEASE.md](RELEASE.md)
for the release process. Run checks appropriate to the changed component;
integration tests require a deployed environment. Do not claim unrun checks passed.

### Test Locations

Do NOT add tests, fixtures, or test helpers to `src/tests/`. No test run collects
that directory, and `ci/tests/test_test_layout.py` fails if it contains files. If a
branch or merge brings files back there, move them to the matching location below.

| What the test covers | Location |
|---|---|
| Services in `src/nv_config_manager/` | `tests/<service>/`, such as `tests/render/` |
| A deployed environment | `tests/integration/` |
| Rendered Helm chart output | `deploy/helm/tests/` |
| Build, container, and CI tooling, including `scripts/` | `ci/tests/` |
| A library in `packages/` | `packages/<name>/tests/` |
| The installer | `installer/tests/` |
| The UI | `ui/tests/` |

Keep tooling tests independent of application fixtures and application coverage.
Tests of the Nautobot DCIM provider that use service fixtures belong in
`tests/dcim/`. The service image keeps the integration suite at
`src/tests/integration/` because the installer runs it from that path; this is a
location inside the image, not in the repository.

## User Guides

Describe the current setup, operation, and validation procedures. Do not narrate
previous implementations, internal fixes, or historical test runs in user guides.
Include behavior changes only when users need them to migrate production values;
put other change history in release notes and validation evidence in PR descriptions.

## Release Notes

For user-facing features, behavior or API changes, configuration changes, fixes,
security changes, and upgrade requirements, maintain release coverage in both
[CHANGELOG.md](CHANGELOG.md) and the matching
[Fern release notes](docs/fern/changelog/). You can update them in separate PRs
at the following milestones.

- **Root changelog:** Record release facts, user impact, compatibility changes,
  and required operator actions under `Unreleased` as changes are made. Finalize
  the `## X.Y.Z` section before creating the release candidate (RC) tag selected
  for promotion. The promotion workflow extracts GitHub release notes from that
  RC commit. Preserve the heading format. If later root changelog changes must
  appear in the GitHub Release, create and validate a new RC before promotion.
- **Fern changelog:** Maintain one announcement per release, with full details
  under nested Added, Changed, Fixed, and Security headings as applicable.
  Prepare or refine the announcement in separate PRs as needed, adding
  explanations, examples, and links beyond the root changelog's release facts.
  Use verified dates and clearly identify unreleased or candidate versions.
  Do not imply stable availability before promotion.
- **Before stable Fern publication:** Reconcile the announcement with the
  selected RC's root changelog and the verified GitHub Release. Release scope,
  availability, compatibility notes, and required operator actions must agree.
  Wording and level of detail can differ. Confirm promotion before publishing
  stable availability and the release date.
- **Feature tags:** Tag the affected areas, such as `deployment`, `dhcp`,
  `security`, `telemetry`, and `workflows`. These are examples, not an exclusive
  list. Reuse existing tags when they fit and add clear new feature tags as
  needed, avoiding synonyms for existing tags. Keep version numbers and release
  status in the announcement headings rather than using them as filter tags.
  When releases share a dated file, use per-announcement tags so their feature
  labels remain distinct.

Before handing off release-note changes, validate the changed resources with
`make docs-lint`, `make docs-lint-fern`, and `git diff --check`. Internal-only
changes do not need release notes unless they affect user-visible behavior.

## Python Imports

All imports MUST be placed at the top of the file, following standard Python conventions (stdlib, third-party, local). Do NOT place imports inside functions, methods, or conditional blocks.

The exceptions are:

- A top-level import would cause a **circular dependency**. Add a brief comment explaining why.
- An import is needed only by type checkers. Put it under `if TYPE_CHECKING:`.
- A package `__init__.py` loads its exports lazily through a module-level `__getattr__`, as `nv_config_manager_workflows.workflows` does so that importing one workflow module does not import every other one. Keep the eager form of those imports under `if TYPE_CHECKING:` so type checkers still see them.

```python
# Correct — imports at the top
from datetime import UTC, datetime

from kubernetes.client import CoreV1Api

from nv_config_manager_installer.schema import NVConfigManagerInstallConfig


def do_something():
    v1 = CoreV1Api()
    ...

# Wrong — import buried inside a function
def do_something():
    from kubernetes.client import CoreV1Api
    v1 = CoreV1Api()
    ...

# Exception — circular dependency with comment
def get_app():
    from nv_config_manager_installer.tui.app import NVConfigManagerApp  # avoid circular import
    return NVConfigManagerApp()
```

## Python Tooling

Always use `uv run` to execute Python tools and utilities (ruff, pytest, mypy, etc.) inside this repository. Do NOT invoke them directly or via `python -m`.

```bash
# Correct
uv run ruff check src/
uv run ruff format src/
uv run pytest tests/
uv run mypy src/

# Wrong
ruff check src/
python -m ruff check src/
python -m pytest tests/
```

## Helm Charts (`deploy/helm/`)

When running `helm template` for testing or dry-run validation, always use `values-ci.yaml`:

```bash
helm template test . --values values-ci.yaml
```

Do NOT use `values.yaml` alone — it requires secrets/vault paths that aren't populated outside of a real deployment.

To test with the observability stack enabled, layer `values-observability.yaml` on top:

```bash
helm template test . --values values-ci.yaml --values values-observability.yaml
```

## Generated API Artifacts

The OpenAPI specifications in `docs/api-specs/` and Go clients in `bindings/go/` are generated by `make api-generate`.

Do not edit generated files in `bindings/go/<service>/` directly. Fix the source schema or application metadata when the API contract is wrong. Fix reusable Go client generation behavior in `scripts/openapi-generator-go.patch`, which patches the templates from the pinned OpenAPI Generator image. Then run `make api-generate` and commit all resulting specification and binding changes.

Code review findings in generated code are still actionable when they reveal a schema or generator-template defect. Apply the correction at its source and retain or add a non-generated regression test under `bindings/go/internal/` when practical.
