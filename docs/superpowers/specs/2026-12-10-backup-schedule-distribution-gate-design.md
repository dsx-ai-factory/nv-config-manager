# Backup Schedule Distribution Gate

## Intent

Make distributed backup scheduling opt-in so upgrades retain the original
12-hour interval plus one-hour jitter unless an operator enables distribution.
Changing the Helm value must roll the scheduler pod and reconcile existing
NVCM-owned schedules in place to the selected mode without intentionally
altering user-created schedules. Ownership is verified immediately before each
mutation, but Temporal's public API has no incarnation-bound mutation
precondition. If a user deletes and re-creates a schedule under the same ID
after that final check, the replacement may still receive the pending mutation;
`docs/temporal/temporal-deployment.mdx` documents this residual race.

## Design

Add this scheduler-scoped Helm value:

```yaml
temporal:
  scheduler:
    schedulers:
      builtin.backup:
        distributeSchedules: false
```

Helm validates that the value is Boolean and exposes it only to the scheduler
pod as `NVCM_DISTRIBUTE_BACKUP_SCHEDULES`. Because it is rendered in the pod
template, changing it causes a Deployment rollout. The service host parses the
value and supplies it through `BuiltinSchedulerRuntime`; the reusable workflows
package does not read application environment variables directly.

The setting is desired state:

- `false` creates and reconciles the managed 12-hour interval with no phase.
  Temporal therefore starts runs during the existing one-hour jitter period
  after 00:00 and 12:00 UTC.
- `true` creates and reconciles that interval with the stable per-device phase
  already implemented by PR #617.

On every scheduler process start, realignment of retained managed schedules is
initiated, and a schedule is updated only when its selected phase, jitter, or
execution timeout differs. Because Temporal can acknowledge and then drop a
conflicting update, and a transient Temporal error defers a schedule, the
confirmation after an acknowledged update and any retry after a transient RPC
failure can continue into later reconciliation cycles. Turning the flag off
therefore removes the per-device phase in place; turning it on adds it. A
non-transient Temporal error during realignment (for example, permission
denied) is not retried: it stops the scheduler host so the failure is visible
and Kubernetes restarts it. Existing conflict handling, bounded concurrency,
retry limits, and preservation of operator-controlled fields remain unchanged.

## Schedule ownership

New built-in backup schedules carry a schedule-level memo identifying
`builtin.backup` as their owner. Before updating or deleting any schedule, the
scheduler verifies ownership.

For compatibility, an unmarked schedule can be adopted only when it has the
legacy built-in action signature: the reserved `backup-<device-id>` ID, the
`BackupWorkflow` workflow type, the built-in task queue, and the
`nv-config-manager-temporal` workflow user search attribute. A prefix-only
match is not enough.

A user-created schedule occupying a `backup-<device-id>` ID but not matching
that ownership contract is left untouched. It also blocks creation of the
managed schedule with the same ID; the scheduler logs the collision rather
than overwriting or deleting the user's schedule.

## Approaches considered

1. **Scheduler-scoped desired-state flag (selected).** Keeps configuration next
   to `builtin.backup`, rolls the pod automatically, and makes both enabling
   and disabling deterministic.
1. **Top-level feature flag.** Works technically but separates configuration
   from the scheduler it controls and scales poorly as more scheduler settings
   are added.
1. **Delete and recreate schedules when the flag changes.** Rejected because it
   discards pauses, notes, calendars, extra intervals, and other operator
   changes. In-place reconciliation provides the requested result safely.

## Validation and documentation

Add Helm rendering tests for the default, enabled value, invalid types, and
the environment variable. Add scheduler unit and real-Temporal tests for both
spec modes, toggling in both directions, ownership recognition, user-created
schedule collisions, and preservation of operator fields. Update chart values,
Temporal deployment documentation, root changelog, and Fern release notes.
