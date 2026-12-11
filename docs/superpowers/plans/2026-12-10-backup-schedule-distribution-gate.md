# Backup Schedule Distribution Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make distributed backup schedules opt-in through Helm and reconcile only NVCM-owned schedules to the selected mode.

**Architecture:** Helm renders a Boolean into the scheduler pod, the service host parses it into `BuiltinSchedulerRuntime`, and `BackupScheduler` uses it as desired state for creation and startup realignment. Schedule-level memo marks new ownership; a strict action-signature check adopts legacy NVCM schedules while treating other `backup-*` IDs as user-owned collisions.

**Tech Stack:** Helm, Python 3.13, temporalio Python SDK, pytest, real Temporal test server

**Spec:** `docs/superpowers/specs/2026-12-10-backup-schedule-distribution-gate-design.md`

## Global Constraints

- `temporal.scheduler.schedulers.builtin.backup.distributeSchedules` defaults to `false`.
- Changing the value must change the scheduler pod template and therefore roll the Deployment.
- Disable and enable transitions reconcile in place; they do not delete/recreate schedules.
- Never update or delete a prefix-only or otherwise unowned user schedule.
- Preserve operator state and spec fields outside the managed 12-hour phase, jitter, and execution timeout.
- Run Python tooling through `uv run`; create commits with DCO sign-off.

## Review Focus

- An unmarked user schedule using a `backup-*` ID and `BackupWorkflow` type but lacking the built-in user search attribute remains untouched.
- A user-owned schedule colliding with a desired device ID blocks managed creation without causing repeated create failures.
- Invalid environment values fail scheduler startup instead of silently enabling distribution.
- An existing distributed schedule returns to a zero phase after the value changes to `false`.
- Existing legacy NVCM schedules are adopted without changing schedule-level memo fields.

---

### Task 1: Helm and runtime feature gate

**Files:**

- Modify: `deploy/helm/values.yaml`
- Modify: `deploy/helm/templates/temporal.yaml`
- Modify: `src/nv_config_manager/temporal/runtime.py`
- Modify: `packages/workflows/src/nv_config_manager_workflows/schedulers/runtime.py`
- Test: `src/tests/helm/test_scheduler_deployment.py`
- Test: `src/tests/temporal/scheduler/test_runtime.py`
- Test: `packages/workflows/tests/schedulers/test_runtime.py`

**Interfaces:**

- Produces: `BuiltinSchedulerRuntime.distribute_backup_schedules: bool`
- Produces: `NVCM_DISTRIBUTE_BACKUP_SCHEDULES` with rendered values `"true"` or `"false"`
- [ ] **Step 1: Add failing Helm tests**

  Assert the default scheduler environment contains
  `NVCM_DISTRIBUTE_BACKUP_SCHEDULES="false"`, setting
  `builtin.backup.distributeSchedules=true` renders `"true"`, a non-Boolean
  value fails with an actionable message, and changing only this value changes
  the scheduler pod template.

- [ ] **Step 2: Run the focused Helm tests and verify failure**

  Run: `uv run --no-sync pytest src/tests/helm/test_scheduler_deployment.py -q`

- [ ] **Step 3: Add failing runtime tests**

  Assert `build_builtin_scheduler_runtime()` supplies `False` when the
  environment variable is absent, accepts only case-insensitive `true` and
  `false`, supplies the parsed Boolean, and raises `ValueError` for any other
  value. Update package runtime construction tests for the required field.

- [ ] **Step 4: Run the focused runtime tests and verify failure**

  Run: `uv run --no-sync pytest src/tests/temporal/scheduler/test_runtime.py packages/workflows/tests/schedulers/test_runtime.py -q`

- [ ] **Step 5: Implement the Helm value, validation, environment rendering, and runtime field**

  Add `distributeSchedules: false` under `builtin.backup`. Validate the field
  where scheduler entries are validated. Add
  `_distribute_backup_schedules() -> bool` in the service runtime and pass its
  value into the immutable package runtime.

- [ ] **Step 6: Run focused tests**

  Run: `uv run --no-sync pytest src/tests/helm/test_scheduler_deployment.py src/tests/temporal/scheduler/test_runtime.py packages/workflows/tests/schedulers/test_runtime.py -q`

- [ ] **Step 7: Commit**

  Run: `git commit -s -m "feat(helm): gate distributed backup schedules"`

### Task 2: Desired schedule mode and ownership

**Files:**

- Modify: `packages/workflows/src/nv_config_manager_workflows/schedulers/backup.py`
- Modify: `packages/workflows/tests/schedulers/test_backup.py`
- Modify: `packages/workflows/tests/schedulers/test_backup_temporal.py`

**Interfaces:**

- Consumes: `BuiltinSchedulerRuntime.distribute_backup_schedules`
- Produces: `BackupScheduler.spec_for(device_uuid: str, *, distribute: bool) -> ScheduleSpec`
- Produces: a schedule inventory separating managed and occupied `backup-*` IDs
- Produces: schedule memo key `nv_config_manager_scheduler` with value `builtin.backup`
- [ ] **Step 1: Add failing spec-mode tests**

  Assert `distribute=False` returns one 12-hour interval with no offset and
  one-hour jitter; `distribute=True` returns the stable capped offset; schedule
  creation uses the runtime-selected mode; and realignment moves both false to
  true and true to false.

- [ ] **Step 2: Add failing ownership tests**

  Cover marked schedules, strict legacy adoption, an unrelated workflow with a
  `backup-*` ID, `BackupWorkflow` without the scheduler user attribute, a
  desired-ID collision, and safe removal. Assert user-owned schedules receive
  no describe-update or delete mutation after classification.

- [ ] **Step 3: Run unit tests and verify failure**

  Run: `uv run --no-sync pytest packages/workflows/tests/schedulers/test_backup.py -q`

- [ ] **Step 4: Implement mode selection and ownership inventory**

  New schedules get the ownership memo. Inventory uses list memo data for
  marked schedules and describes only unmarked legacy candidates. Legacy
  ownership requires the reserved ID, `BackupWorkflow`, `default-task-queue`,
  and `USER_SEARCH_ATTRIBUTE == SCHEDULER_USER`. Reconciliation computes add,
  remove, kept, and collision sets from managed and occupied IDs.

- [ ] **Step 5: Mark new schedules and preserve legacy ownership safely**

  Add the ownership memo to new schedules. Raw updates omit memo so Temporal
  preserves the existing memo unchanged. Temporal Server does not permit adding
  memo to existing workflow-backed schedules, so cache strict legacy ownership
  per process and reverify it before every mutation.

- [ ] **Step 6: Add real-Temporal toggle and ownership tests**

  Create a legacy owned schedule and verify false → true → false phase changes
  while pause, end time, operator interval, action arguments, and unrelated
  memo survive. Create an unowned colliding schedule and verify startup
  reconciliation neither updates nor deletes it.

- [ ] **Step 7: Run scheduler tests**

  Run: `uv run --no-sync pytest packages/workflows/tests/schedulers src/tests/temporal/scheduler src/tests/temporal/ngc/schedulers -q`

- [ ] **Step 8: Commit**

  Run: `git commit -s -m "feat(workflows): gate backup schedule distribution"`

### Task 3: Documentation and release coverage

**Files:**

- Modify: `docs/temporal/temporal-deployment.mdx`
- Modify: `CHANGELOG.md`
- Modify: `docs/fern/changelog/2026-12-03.mdx`

**Interfaces:**

- Consumes: the exact Helm path and behavior from Tasks 1–2

- [ ] **Step 1: Update operator documentation**

  Document the default, enable example, rollout/reconciliation behavior in both
  directions, in-place preservation semantics, ownership marker and legacy
  adoption, and collision behavior.

- [ ] **Step 2: Update release notes**

  Change the existing unreleased entries from unconditional distribution to
  opt-in distribution, and state that the default preserves prior cadence.

- [ ] **Step 3: Run documentation checks**

  Run: `make docs-lint && make docs-lint-fern && git diff --check`

- [ ] **Step 4: Commit**

  Run: `git commit -s -m "docs: document opt-in backup distribution"`

### Task 4: Full verification and PR handoff

**Files:**

- Verify all files changed by Tasks 1–3

**Interfaces:**

- Consumes: completed feature and tests

- [ ] **Step 1: Run static checks**

  Run: `uv run --no-sync ruff check packages/workflows/src/nv_config_manager_workflows/schedulers/backup.py packages/workflows/tests/schedulers src/nv_config_manager/temporal/runtime.py src/tests/temporal/scheduler src/tests/helm/test_scheduler_deployment.py`

  Run: `uv run --no-sync ruff format --check packages/workflows/src/nv_config_manager_workflows/schedulers/backup.py packages/workflows/tests/schedulers src/nv_config_manager/temporal/runtime.py src/tests/temporal/scheduler src/tests/helm/test_scheduler_deployment.py`

  Run: `uv run --no-sync ty check packages/workflows`

  Run: `uv run --no-sync mypy packages/workflows/src/nv_config_manager_workflows/schedulers/backup.py src/nv_config_manager/temporal/runtime.py`

- [ ] **Step 2: Run the broad test suite**

  Run: `uv run --no-sync pytest packages/workflows/tests src/tests/temporal/scheduler src/tests/temporal/ngc/schedulers src/tests/helm/test_scheduler_deployment.py -q`

- [ ] **Step 3: Verify commits and branch state**

  Check `git diff --check`, ensure every new commit has a matching
  `Signed-off-by` trailer and valid signature, and verify no unrelated files
  changed.

- [ ] **Step 4: Push and update PR #617**

  Push the feature branch, update the PR description with the opt-in default
  and ownership behavior, reply to any superseded review assumptions, and
  request the required CI/Kind run for the new head.
