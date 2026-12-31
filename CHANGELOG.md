# Changelog

Notable user-facing changes for NVIDIA Config Manager should be recorded here.

This project uses release tags for published versions. Add entries under
`Unreleased` while changes are in flight, then finalize them under the release
version before creating the release candidate tag selected for promotion.
The promotion workflow extracts GitHub release notes from that commit.

## Unreleased

### Added

- Opt-in persistent storage for the bundled NATS JetStream data directory
  through `nautobotNats.persistence` (`enabled`, `storageClass`,
  `accessMode`, `size` — default 20Gi, above the default
  `nautobotNats.jetstream.maxFile` of 10G so JetStream has WAL and index
  headroom). With `enabled: false` (the default) the NATS StatefulSet pod
  continues to mount `/data` from an `emptyDir` so `helm install` works
  without a StorageClass or PVC provisioning, matching the chart's
  lightweight-eval posture. With `enabled: true` the StatefulSet emits a
  per-pod `volumeClaimTemplate` named `data` that the controller
  provisions as a PersistentVolumeClaim; JetStream streams, consumers,
  and pending messages survive pod replaces and chart upgrades.

  The commands below use `<workload>` for the rendered NATS workload
  name. By default this is `<release>-nv-config-manager-nats`; when the
  release name already contains `nv-config-manager` (notably a release
  literally named `nv-config-manager`) the fullname template produces
  `<release>-nats` instead, and `nameOverride` / `fullnameOverride` can
  produce still other values. Discover the actual name with:

  ```sh
  kubectl -n <namespace> get sts,deploy \
      -l app.kubernetes.io/instance=<release>,app.kubernetes.io/component=nats \
      -o jsonpath='{.items[0].metadata.name}'
  ```

  The selector uses `instance=<release>` rather than
  `name=nv-config-manager` so it still resolves when `nameOverride`
  changes the `app.kubernetes.io/name` label value.

  The chart caps the StatefulSet name at 52 characters (shortening the
  fullname and keeping the stable `-nats` suffix) because the StatefulSet
  controller labels each pod with
  `controller-revision-hash: <sts-name>-<10-char-hash>`, and label values
  are limited to 63 characters. This cap applies to every bundled-NATS
  install on the StatefulSet shape, not only persistence-enabled ones.
  The headless Service name truncates independently to 63 characters and
  matches the StatefulSet's `serviceName` under any input length, so DNS
  resolution is unaffected. The client Service, PodMonitor, and pod
  labels keep the full 63-character `$natsName`, so on long release names
  the StatefulSet's name is shorter than the sibling resources — the
  discovery one-liner above resolves whichever name is on disk.

  The `persistence.enabled`, `storageClass`, `accessMode`, and `size`
  knobs are one-way commitments once the StatefulSet exists. Kubernetes
  forbids every mutation to `spec.volumeClaimTemplates`, and the escape
  hatch of `kubectl -n <namespace> delete statefulset <workload>
  --cascade=orphan` followed by `helm upgrade` only preserves pod
  continuity — it does not propagate the new knob values to the existing
  volume. On adoption the controller binds the new pod to the existing
  PVC by its ordinal name (`data-<workload>-0`), keeping its original
  storage class, access mode, and size regardless of what the new
  volumeClaimTemplate declares. Flipping `enabled` between `false` and
  `true` also changes the pod template (`emptyDir` ↔ PVC reference), so
  the pod is replaced and any data that lived in the old volume is lost.
  In practice: commit to the right storage class, access mode, and size
  at the initial install (or at the migration upgrade from the
  Deployment). Change them later only by accepting data loss or by
  managing the PVC separately (expand with a `kubectl patch pvc` when
  the storage class sets `allowVolumeExpansion: true`; otherwise delete
  and recreate the PVC on an empty volume).

  Installer-driven redeploys set no `nautobotNats.persistence`, so the
  first redeploy after enabling persistence on an installer-managed
  release fails with the Kubernetes `volumeClaimTemplates` immutability
  error. Installer support for the knob is tracked in #710; until then,
  drive persistence-enabled releases with direct `helm upgrade` and skip
  the installer path on redeploys.

  A StatefulSet rolling update halts on an unready new pod and does not
  auto-roll-back. Roll the StatefulSet back first with `kubectl -n
  <namespace> rollout undo statefulset <workload>`; if the stuck pod does
  not recover on its own, delete it so the controller recreates it
  against the just-restored template. Deleting the pod without the
  rollout undo first only recreates it from the same broken template.

- Air trial and SuperPOD demos use MAC reservations and a persistent server
  relay for the OOB leaf's `swp1`, preserving the client's native DUID. The guide
  covers client enablement, dynamic address and server lease checks, repeat
  acquisition, and restoration of both static address families.

- Opt-in DHCPv6 serving, configuration synchronization, and dual-stack DHCP/ZTP
  load balancers. Configure IPv6 networking, addresses, allowed prefixes, and
  firewall rules before enabling `networkDhcp.dhcp6.enabled`. Cumulus ZTP over
  DHCP remains IPv4-only as of Cumulus 5.19; DHCPv6 address allocation outside
  bringup is supported through the NVUE client. Device DHCPv6 option templates
  use `dhcp.options.ipv6`, independently of legacy IPv4 options.

- Added opt-in RuntimeClass selection for chart-owned application Deployments
  and hook Jobs through `global.runtimeClassName` and per-component
  `global.runtimeClassOverrides`, including support for pre-installed Kata
  runtimes. Added optional init-container and Config Store migration resource
  budgets and configurable health-check resources. Runtime selection adds no
  resource bounds; Kata users must configure CPU/memory limits explicitly.
  The installation guide includes suggested budgets and links the proxy
  requirements for SPIRE-backed Kata workloads. Runtime installation and
  operator-managed dependencies are configured separately.
- The `health-check` container now uses liveness, readiness, and startup
  probes that send `GET /` requests to port 8080. Kubernetes restarts the
  container after repeated liveness failures and marks the pod's Service
  endpoint unready after repeated readiness failures. Configure the probes
  through `gateway.healthChecks.probes`. Upgrades with `--reuse-values` use
  the chart's probe timings for settings you leave unset.
- The Temporal API container now has readiness and startup probes on
  `GET /healthcheck` on port 9000. The Service sends traffic to a pod after
  its readiness probe succeeds. The startup probe gives the API time to
  start before liveness checks begin. The liveness probe keeps its previous
  defaults. Configure all three probes through
  [`temporal.api.probes`](docs/temporal/temporal-deployment.mdx#api-container-probes).

### Changed

- DHCPv6 integration checks follow the target INI setting and compare running
  address data with DCIM intent. Empty sites and lease lists are valid before
  provisioning; seeded IPv6 data is required only by `ci_only` coverage. IPv4
  defaults and invalid-input checks remain enabled in all environments.

- Installation integration tests skip diagnostics, device backups, the ZTP
  provisioned-status mutation, and SMN DHCP pool checks unless the in-pod
  pytest run opts into `ci_only` tests. Render, inventory, ZTP configuration
  GET, and localhost SFTP checks remain enabled before device provisioning.

- The bundled NATS server pod template now carries
  `app.kubernetes.io/component: nats-server`, and the chart's NATS
  `PodMonitor` selects it on the positive `app.kubernetes.io/name` +
  `app.kubernetes.io/component: nats-server` match. Downstream selectors
  (`podAntiAffinity`, `topologySpreadConstraints`, custom `PodMonitor`s)
  that previously distinguished the server from the `nats-box` utility pod
  by requiring `app.kubernetes.io/component` to be `DoesNotExist` — the
  pattern the chart's own NATS `PodMonitor` used before this release —
  will silently stop matching the server after upgrade. Migrate those
  selectors to `operator: In, values: [nats-server]`, or to `operator:
  NotIn, values: [<fullname-of-nats-box>]` — where `<fullname-of-nats-box>`
  is the actual `app.kubernetes.io/component` label value on the rendered
  nats-box pod. Helm's `fullname` template determines this. The default is
  `<release>-nv-config-manager-nats-box`, or `<release>-nats-box` when the
  release name already contains `nv-config-manager` (for example, when the
  release is itself named `nv-config-manager`). `nameOverride`,
  `fullnameOverride`, and 63-character truncation can produce still other
  values. To find your deployment's actual value, run:

  ```sh
  kubectl -n <namespace> get pod \
    -l 'app.kubernetes.io/instance=<release>' \
    -o jsonpath='{range .items[*]}{.metadata.labels.app\.kubernetes\.io/component}{"\n"}{end}' \
    | grep -E '.-nats-box$' | sort -u
  ```

  Kubernetes treats a missing label as satisfying `NotIn`, so the `NotIn`
  form is safe to roll out ahead of the chart upgrade. The server
  workload's `spec.selector.matchLabels` is unchanged, so no selector
  replace is required on upgrade. The NATS workload itself is now a
  `StatefulSet` rather than a `Deployment`; see the StatefulSet-migration
  entry below for the upgrade handling. On a deployment that stays on the
  default `emptyDir`-backed storage, **quiesce producers and let consumers
  drain pending messages before upgrading a single-replica deployment** —
  the pod replace otherwise discards in-flight JetStream state. Setting
  `nautobotNats.persistence.enabled=true` keeps streams, consumers, and
  pending messages across restarts via a per-pod volumeClaimTemplate;
  see the Added entry below. Additional NATS servers do not avoid the
  interruption on their own: the chart creates its streams with one
  replica (`--replicas=1` in the nats-box setup and `num_replicas=1` at
  runtime), so a stream is unavailable while the server that holds it
  restarts.

- The bundled NATS server workload is now a `StatefulSet` rather than a
  `Deployment`. The pod labels, Service DNS name, and NATS client URL
  (`nats://<fullname>:4222`) are unchanged, so in-cluster clients and the
  NATS `PodMonitor` continue to work without edits. On upgrade from a
  prior chart version, Helm adds the StatefulSet and removes the old
  `Deployment` on its own, but the two workloads run side-by-side during
  the brief window between create and delete and the ClusterIP Service
  load-balances across both; on a non-GitOps install path this costs
  seconds, but on an Argo CD install with pruning disabled, or an
  installer redeploy that skips the delete step, the old `Deployment` can
  linger indefinitely. Delete the `Deployment` explicitly before
  `helm upgrade` so only the StatefulSet remains behind the Service. The
  rendered Deployment name is usually `<release>-nv-config-manager-nats`
  but Helm's fullname template produces `<release>-nats` when the release
  name already contains `nv-config-manager`; discover it with the
  `kubectl get sts,deploy -l app.kubernetes.io/component=nats` recipe
  under the Added entry if unsure.

  ```sh
  kubectl -n <namespace> delete deployment <workload>
  helm upgrade <release> ./deploy/helm ...
  ```

  The migration upgrade starts the StatefulSet on an empty volume — the
  old pod's `emptyDir` (or its PersistentVolumeClaim, if persistence was
  turned on under a Deployment-shaped chart that named the claim
  `<fullname>-data` instead of the StatefulSet's `data-<fullname>-0`) is
  discarded with the old pod. Quiesce producers and let consumers drain
  pending messages before the migration upgrade regardless of the
  `nautobotNats.persistence` setting; the same rule as #667's pod-replace
  guidance applies. Turning persistence on at the same upgrade does not
  preserve the old emptyDir content; it only ensures the next pod replace
  preserves the data on the new StatefulSet's volumeClaimTemplate.

- Queued-render failed-attempt metrics now label transient dependency failures by
  their underlying exception class rather than the client wrapper, and count
  unknown failures on every delivery. Update exception-class dashboard filters.

- DCIM render fanout resolves eligible affected devices before enqueueing any
  renders. Up to two distinct affected devices use individual status checks;
  larger fanouts use the existing all-enabled lookup and set intersection,
  allowing deleted IDs to be omitted safely. Provider and SDK contracts, render
  locks, queue subjects, and autoscaling configuration are unchanged.
- A configuration apply whose approved diff no longer matches the device now
  fails the stage on the first attempt instead of retrying twice more.
- An Arista apply that finds the device already matching a non-empty approved
  diff now fails with its own message instead of "Diff has changed since
  approval". An earlier attempt may have left a timed commit that rolls back
  unless confirmed, or a confirmed change that was never saved, so the message
  says to wait for the commit timer to expire, run Config Diff, and check that
  startup-config holds the change before running Deploy again. The stage still
  fails without retrying.

- Migrated shared UI components to NVIDIA Foundations (Kaizen), including
  navigation, form controls, tables, and dialogs. The UI uses a green-tinted
  palette in both light and dark modes.

- Air simulations preserve native DHCP retries without signaling DHCP clients
  or resetting switches/ZTP after deployment. This avoids terminating management
  DHCP clients and interrupting in-flight provisioning. Legacy saved settings
  `no_aggressive_dhcp` and `no_reset_before_dhcp` remain accepted as deprecated
  no-ops until 2.0. Post-deploy exceptions now mark the UI step failed;
  DHCP refresh rollout failures remain logged without failing the step.

- Chart ZTP listeners must use a wildcard address so localhost SFTP probes
  remain reachable. `networkZtp.listenHost` accepts empty (automatic),
  `0.0.0.0`, or `::`; IPv6 requires automatic or `::`.

- External load-balancer health-check source CIDRs can be admitted separately
  with `networkPolicy.loadBalancerHealthCheckPrefixes.dhcp` and `.ztp`, limited
  to their health ports. NLB deployments with NetworkPolicy must configure
  these sources as well as device prefixes. The SFTP function and CLI both
  default to port 2222.

- DHCPv6 bootstrap and sync reject an interface that does not own the supplied
  pod IPv6 address. Installer cache refresh names now follow chart naming for
  custom releases as well as the default release.

- DHCPv4 and DHCPv6 now use separate serving and refresh Deployments,
  family-specific control endpoints, and independent readiness/liveness checks.
  Enabling IPv6 adds a second set of pods using the configured replica/resource
  settings. Kea interfaces use `[dhcp.kea] interface` (Helm
  `networkDhcp.kea.interface`, default `eth0`) consistently at bootstrap and sync.
- IPv6 boot URL substitution preserves other addresses with the same prefix
  and keeps explicitly templated ports outside address brackets. ZTP device
  request metrics now increment their counter for each eligible request.

- Local Kind profiles now require host IPv6 support and dual-stack pod networking.
  Existing IPv4-only local clusters must be recreated with `make kind-down`
  followed by the target that created them: `make kind-up`, `make kind-up-sec`,
  or `make kind-up-sec-kgateway`; deleting the cluster removes its local data.
  Pass the original `KIND_CLUSTER_NAME` and profile overrides to both commands
  when using a custom cluster, so the same cluster is deleted and recreated.
  For a custom `KIND_CONFIG`, set `networking.ipFamily: dual` in that file
  before recreating the cluster and pass its path to the creation target.
  Update explicit `podSubnet` and `serviceSubnet` values to include both IP
  families, or remove those overrides to use Kind's dual-stack defaults.
  The guard requires both IPv4 and IPv6 pod CIDRs on every node.

- Air lab setup preserves device/relay source IPs by removing the legacy
  destination masquerade rule and admitting only OOB device ports to the Kind
  load-balancer pool through Docker bridge isolation.

- DHCP and ZTP use separate IPv4 and optional IPv6 external Services across
  AWS NLB, Cilium, and MetalLB. Existing IPv4 Service names are retained; IPv6
  adds `-v6`. Configure `networkDhcp.dhcp6.ingress` and
  `networkZtp.ipv6.ingress` separately, with family-matched VIPs and source
  ranges; installer IPv6 VIPs reject interface scope identifiers, and source
  prefixes are normalized to network addresses. Local traffic
  routing and same-family targets preserve client IPs;
  publish A records from IPv4 and AAAA records from IPv6. IPv6 NLB hostname
  automation requires explicit confirmation of DNS alias-family support in
  chart values; manually managed DNS remains supported. Backend security-group
  rule management remains an explicit per-ingress choice.

- The installer and `pvc-updater` now stop when the Kubernetes API cannot
  read a PVC content hash. The updater also stops if the claim disappears
  after preflight. A missing claim is still allowed for a fresh deployment.

- The built-in Air trial and SuperPOD demos now include IPv6 management IPAM
  data, primary IPv6 assignments, and MAC reservations through their normal topology
  job. Both presets enable IPv6 services by default, including management gateways,
  IPv6 BGP service routes, and Kind return routes through the Docker network's
  configured IPv6 gateway. CI uses the same data path;
  the separate IPv6 lab directory and post-deployment seed scripts are removed.
  Seeded external BGP peerings retain IPv4 transport on dual-stack interfaces.
  Air templates configure IPv4 and IPv6 BGP neighbors and management routes
  independently, including IPv6-only links. Numbered IPv6 peers skip link-local
  addresses when selecting their transport address.
  Air refresh restarts and log monitoring cover both DHCP family Deployments.
  Air package setup refreshes metadata on each bounded install/upgrade retry;
  failed cloud-init setup is reported as a failed launch, not successful completion.
  Failed post-deploy jobs report their stored traceback in installer logs.

- DHCPv6 startup, DHCP/ZTP listeners, bootstrap Kea endpoints, reconciliation
  timing, and family-specific state paths use the shared INI. Released Kea
  endpoint and `CONFIG_SYNC_*` environment inputs remain compatibility fallbacks
  for container-only upgrades when the corresponding INI option is absent.
  These variables are deprecated for removal in the next major release (2.0).
  New charts emit configuration through the INI; pod IPs remain runtime metadata.

- DHCP sync validates a positive, finite `heartbeat_max_age` before starting.
  Heartbeat CLI help describes INI-first settings and legacy environment
  fallbacks; explicit heartbeat CLI options retain precedence.

- Chart-generated `[dhcp.sync]` values override the corresponding legacy
  environment variables. Before upgrading, migrate custom numeric settings to
  persistent Helm values under `networkDhcp.sync`; manual edits to the generated
  INI are overwritten by Helm. Upgrades using `--reuse-values` retain historical
  defaults when the old values omit the sync map or individual settings.
  The mappings and defaults are:

  | INI setting | Default | Legacy environment variable | Helm value under `networkDhcp.sync` |
  | --- | --- | --- | --- |
  | `redis_timeout` | `10` | `CONFIG_SYNC_REDIS_TIMEOUT` | `redisTimeout` |
  | `kea_timeout` | `15` | `CONFIG_SYNC_KEA_TIMEOUT` | `keaTimeout` |
  | `startup_apply_attempts` | `30` | `CONFIG_SYNC_STARTUP_APPLY_ATTEMPTS` | `startupApplyAttempts` |
  | `heartbeat_max_age` | `90` | `CONFIG_SYNC_HEARTBEAT_MAX_AGE` | `heartbeatMaxAge` |

  The chart also sets `heartbeat_file_v4 = /tmp/config-sync-v4.heartbeat` and
  `heartbeat_file_v6 = /tmp/config-sync-v6.heartbeat`, overriding
  `CONFIG_SYNC_HEARTBEAT_FILE`. It sets `expected_hash_file_v4` and
  `expected_hash_file_v6` to `/tmp/nv-config-manager-dhcp-state/expected-config-hash-v4`
  and `/tmp/nv-config-manager-dhcp-state/expected-config-hash-v6`, overriding
  `CONFIG_SYNC_EXPECTED_HASH_FILE`. Review custom state-path overrides before
  upgrading; chart deployments use these shared, family-specific paths.
  Legacy variables remain fallbacks for older INIs that omit these settings.

- DHCP sync and refresh containers now pass `--watch`, which images built before
  this release do not support. Before upgrading the chart, update pinned service
  image tags and `global.images.nvConfigManager.digest` to an image from this
  release or newer. A digest takes precedence over a tag. Alternatively, remove
  both pins to use the chart's `appVersion` default, which upgrades with the chart.

- The template `asn` filter now returns an ASPLAIN decimal string, including
  when the device ASN is supplied in ASDOT notation. Templates using
  `device_data|asn` no longer need to chain `|asplain`. The `asplain` filter
  remains available for raw ASDOT values, including connected-peer ASNs.
- Manual renders return HTTP 422 with an actionable device/input diagnostic
  for template `FilterException` failures. The render client and Temporal render
  activity do not retry these input errors; transient failures retain their
  existing retry behavior. Input failures are logged once at the API, queued
  dispatcher, or template-updater entry boundary.
- Input failures in the
  `nv_config_manager_nautobot_change_messages_failed_total` metric now use
  `exception_class="FilterException"` rather than `exception_class="RenderException"`.
  The metric name and label names are unchanged. Update dashboards and alerts
  that filter specifically on the previous exception-class value.
- Updated the bundled Temporal server, bootstrap, and admin tools from 1.31.5
  to 1.31.6. This patch release rebuilds Temporal with Apache Thrift 0.25.0,
  klauspost/compress 1.20.2 or later, and golang.org/x/net 0.62.0, and keeps the
  same PostgreSQL schema versions, so no database migration is needed.

### Fixed

- The bundled Temporal server now sets `history.cacheNonUserContextLockTimeout`
  to 5 seconds (Temporal's default is 500 ms). Workflows that schedule an
  activity or child workflow per device, such as multi-device deploys, hand
  hundreds of tasks to Temporal at once under the workflow's lock; with the
  short timeout most were rejected with `BusyWorkflow` and retried, so
  activities waited seconds to start while workers sat idle. They now wait up
  to 5 seconds for the lock, so far fewer are rejected, but a task can still
  get `BusyWorkflow` and retry if the lock stays busy longer than that (about
  4,200 throttles instead of ~16,000 in a 900-activity load test). The upgrade
  rolls the Temporal server pods once.
- The Nautobot `celery` and `celery-beat` Deployments no longer render a
  duplicate `app.kubernetes.io/component` label. Strict YAML parsers used
  in CI, policy checks, or documentation generation now accept the chart
  output. Live objects are unchanged.

- Init containers that wait for PostgreSQL, Redis, NATS, Nautobot, or the
  Temporal frontend now use a 5-second TCP connection timeout, or a 10-second
  connect and read timeout for HTTP health checks, and then retry. Previously,
  one attempt to an address that dropped packets, such as a pod that had just
  stopped, could delay a pod's startup by about 2 minutes. The containers still
  wait until the service is ready.
- The worker's `temporal-setup` init container and the scheduler's
  `wait-for-temporal-namespace` init container now have a 256Mi memory limit,
  up from 64Mi. Under the old limit the Temporal CLI could take minutes to
  start, so namespace and search-attribute calls could hit their 2-minute
  timeout. A fresh install could then wait more than 20 minutes before the
  worker and scheduler started. Each init container now requests 50m CPU
  and 256Mi of memory by default. Check namespace quotas before
  upgrading. Use `temporal.bootstrap.resources` to change these defaults.
- Air DHCPv6 relay setup reports command failures and timeouts without logging
  SSH credentials from subprocess arguments.

- The installer records a jobs or template PVC checksum after Helm and the
  corresponding consumer rollout succeed. A rollout timeout or an enabled
  Render Service with no matching Deployments now stops the upgrade before
  post-deploy jobs. Fix the failure and rerun `deploy` to retry the affected
  content, even when the local files are unchanged.
- DHCPv6 item lookups accept Kea's flat single-lease response as well as the
  wrapped `leases` response, avoiding false 404s for active IPv6 leases.

- Installer aborts a deployment when Helm cannot establish the current release
  state. A cluster connection or authorization error no longer selects the
  fresh-install path.
- The installer follows registry tag pagination across replies for the same
  repository. If a page is invalid or returns an error, it reports the error
  instead of offering a partial tag list.
- Installer `deploy --dry-run` generates Helm values locally and returns
  before deployment steps run. It no longer requires an active cluster.
- The installer and PVC updater now wait until the Deployment's total,
  updated, ready, and available replica counts match the desired count.
  Readiness reported for old replicas during surge no longer satisfies the
  check while a replacement is unready.

- The installer and PVC updater track the Deployment UID returned by each
  rollout restart. A deleted or replaced Deployment can no longer be
  mistaken for a completed rollout under the original name.

- `pvc-updater` reapplies the previous source on rollback after an interrupted
  update to jobs, templates or ZTP images. An outdated checksum could make
  the updater skip the upload and leave the new files in place.
- InfiniBand PKey Member Add stops when UFM reports that the partition
  does not exist. Create the partition before adding members. Member Update
  can still reconcile a missing partition from a full set of desired members.
- The DHCP config-sync sidecar no longer gives up on a Kea apply after 10
  seconds when its `[dhcp.sync] kea_timeout` (Helm `networkDhcp.sync.keaTimeout`)
  is longer: its Kea HTTP client now uses the same deadline. New Helm
  `networkDhcp.kea.clientTimeoutSeconds` (default 10), written to
  `[dhcp.kea] client_timeout_seconds`, sets the Kea request timeout for the
  `api` and `config-refresh-v4` containers. The `/livez` and `/healthcheck`
  probes keep a fixed 10-second Kea timeout. The config-sync heartbeat probe
  treats `heartbeat_max_age` as a minimum and raises it to cover the sync
  interval plus one full sync iteration at the configured timeouts. The
  sidecar records this threshold when it starts, so a changed
  `heartbeat_max_age`, `kea_timeout`, or `redis_timeout` takes effect when the
  sidecar restarts. Chart deployments run it with `--watch`, which restarts it
  automatically within a few minutes of an INI change, so no manual restart is
  needed.
  See [Kea Control Timeouts](docs/dhcp/index.mdx#kea-control-timeouts).
- Render publication now tracks pending and confirmed ownership in a companion
  Redis key while retaining the legacy boolean queued flag and 60-second TTL.
  Failed publication followed by failed flag cleanup remains retryable instead
  of being acknowledged as a duplicate. Legacy-only and uncertain claims retry
  without extending their lifetime. When upgrading from a version older than
  1.5.0, see the render service's
  [upgrade warning](docs/render/render-service.mdx#queue-publication-claims-and-upgrades).
- Transient DCIM discovery and eligibility failures and partial render-enqueue failures now propagate
  to the event consumer for redelivery instead of allowing the parent event to
  be acknowledged after a failed handoff. Every eligible commit-message group
  is attempted before reported enqueue failures trigger redelivery, so failed
  groups do not prevent later groups from being attempted. Redelivery can produce occasional
  extra renders; existing device coalescing and locking remain in place.
- A producer that reaches a device while another producer's publish for it is
  still in flight now waits up to the 5-second publish timeout for that claim
  to settle, instead of failing its whole event and having it redelivered.
- Queued renders retry transient DCIM and Config Store failures, including
  connection errors, timeouts, truncated responses, HTTP 408/429/5xx responses, and
  cancelled DCIM reads. Permanent data, authorization, and template errors are
  acknowledged without using the delivery budget. Queued devices disabled
  since enqueueing are skipped; manual renders retain their existing behavior.
- Failed-attempt metrics retain concrete transient exception classes, including
  failures wrapped by existing client exceptions. They count each delivery;
  `nv_config_manager_nats_consumer_messages_given_up_total{reason="failed"}`
  counts a device message once when its final delivery is terminated. Intentional
  skips and permanent input failures do not enter that terminal-failure count.
  Transient DCIM events also use the configured delivery budget and can appear
  in the same give-up metric under their own consumer name.
- The log entry a render consumer writes when it gives up on a message now
  carries structured fields: `event_type`, `consumer_name`, `reason`,
  `exception_class`, and `device_id`. Use them to break give-ups down by cause
  or device; the give-up metric is unchanged.
- The Config Store, DHCP, MCP, render, and Temporal APIs now keep idle HTTP
  connections open for 75 seconds, as the ZTP API already did, instead of
  Uvicorn's 5-second default. Envoy Gateway reuses idle upstream connections
  for up to 60 seconds, so it could send a request on a connection the API was
  closing and return an occasional 503. With Envoy Gateway, keep
  `gateway.timeout.connectionIdleTimeout` below 75 seconds: the API keep-alive
  is set in code, not by a deployment setting.
- Retrying a failed workflow stage clears its previous output and traceback.
  Workflow queries return no previous-attempt output while the retry starts.
- The DHCP dashboard filter keeps keyboard focus while search results load or
  fail, so typing character by character no longer replaces the screen.
- The workflow detail page no longer leaves Approve and Reject disabled for
  later approval stages. After you reviewed one stage, the buttons stayed
  disabled for every other stage until the page was reloaded. They now lock
  only the stage you just reviewed, until it leaves pending approval.
- Restored the `nautobot_firewall_models` app in the bundled Nautobot image
  and its enabled apps. 1.4.3 removed the app, which was an incompatible
  change for a patch release. The image again bundles Firewall Models 2.4.0,
  the same version as 1.4.2. The 1.4.3 upgrade did not drop firewall tables
  or content types, so firewall data that was not explicitly deleted becomes
  available again. If an operator ran
  `nautobot-server migrate nautobot_firewall_models zero`, the upgrade
  recreates empty tables; restore those records from the backup taken before
  cleanup.
- Config Store schema migrations now run in a `migrate` init container on each
  Config Store API pod, so a new API image never serves against the previous
  schema. The `config-store-db-init` Job, a `post-install,post-upgrade` hook,
  is removed: it ran only after every chart resource was healthy (Argo CD
  PostSync), and upgrades that change the schema, such as migration `004`,
  returned HTTP 500 for config reads until then. Replicas that start together
  serialize on a PostgreSQL advisory lock. If the database is at a revision the
  image does not have, `migrate` fails with a message naming the revision. In a
  rolling update the previous pods keep serving; with the `Recreate` strategy
  they are already gone. To roll back across a schema change, downgrade
  the schema with the newer release first, or set
  `configStore.api.allowNewerSchema: true` once you have confirmed that the older
  release can read the newer schema; the schema is then left unchanged. Images
  built before this change ignore that setting.
  The chart sets the database host, port and name in the environment of both
  containers, so changing the target through Helm replaces the pod and migrates
  that target even while ESO is still updating the INI. Credentials continue to
  come from the INI, so if the new target needs different ones, `migrate`
  retries until the INI has them.

### Security

- Updated bundled Nautobot from 2.4.45 to 2.4.49. The update requires no
  Nautobot database migration. It fixes these upstream advisories:
  - API token exposure through the "Export Object List" job:
    GHSA-h3qx-qrj8-q6wf.
  - Access to sensitive data from user-authored Jinja2 templates:
    GHSA-546w-cg72-vf5w, GHSA-w2v9-g37h-x98j, GHSA-cvgw-xvrj-67m9,
    GHSA-37vj-hj5p-776g and GHSA-3xc2-mjcm-cm8f.
  - Unsafe URL schemes in custom links and URL custom fields:
    GHSA-gfqr-fp2c-h495 and GHSA-gm4p-rj53-r7qg.
  - Symbolic links in Git repository sync: GHSA-v8x2-8vhg-5vc3.
  - Missing permission checks in the `connected-device` API:
    GHSA-f79c-pvw4-9rw3.
- The Nautobot update changes some behavior. User-authored Jinja2 templates can
  reach only the models of allowlisted apps, and the `meta` filter returns only
  attributes that identify a model. URL custom fields and custom links accept
  only relative URLs and the schemes in `ALLOWED_URL_SCHEMES`. The object
  export and import jobs refuse API tokens.
- If a Nautobot API client lacks permission to view a connected device, the
  `connected-device` endpoint now returns only the device's `id`, `object_type`,
  `url`, and `display` fields. Check integrations that rely on other fields.
- Updated the Nautobot image's urllib3 to 2.8.1 and netutils to 1.19.3.
- Updated the Stork agent in the Kea image to 2.6.2, which includes
  `golang.org/x/net` 0.65.0 and `go-jose` 4.1.9.
- Updated the bundled Temporal server, bootstrap, and admin tools from 1.31.6
  to 1.31.7. This patch release is built with Go 1.26.12 and
  `golang.org/x/net` 0.64.0, which fix GO-2026-7037, GO-2026-7039,
  GO-2026-7049 and GO-2026-7051. The bootstrap image now includes Temporal CLI
  1.11.0. The PostgreSQL schema versions stay the same, so no database
  migration is needed.
- Updated `golang.org/x/net` to 0.64.0 and `golang.org/x/crypto` to 0.60.0 in
  the Temporal UI image, which fixes GO-2026-7051.
- Rebuilt the OIDC proxy image's `oauth2-proxy` 7.15.6 with Go 1.26.12,
  `golang.org/x/net` 0.64.0 and `golang.org/x/crypto` 0.60.0. This fixes
  CVE-2026-97048, where a crafted `Content-Type` header could make the proxy
  use excessive CPU and memory. It also clears scanner reports of
  CVE-2026-97033 through CVE-2026-97039 and CVE-2026-97043. Those affect Go's
  build tools, which the image doesn't include, not the running proxy. The
  proxy version and its options stay the same.
- Removed older system copies of the Kerberos (krb5) libraries from the
  `nv-config-manager` and Nautobot images, which now use the runtime base
  image's krb5 1.21.3. Scanners reported CVE-2024-37370, CVE-2024-37371 and
  CVE-2025-24528 against the older copies.
- Updated the distroless Python, Go and Node.js runtime images to v4.2.6,
  which includes OpenSSL 3.5.10. Updated the Ubuntu base image for the Kea,
  Kea admin and NATS-ready images to `noble-20261120.1`.

## 1.4.5

Changes since 1.4.4. This maintenance release contains the changes below.
Refer to the [1.4.5 upgrade checks](https://github.com/dsx-ai-factory/nv-config-manager/blob/1.4.5/docs/install/index.mdx#preparing-to-upgrade-to-145)
before upgrading.

### Configuration restart clarification

- In 1.4.3 and later, a change to a watched setting triggers shutdown
  about 30 to 150 seconds after the last change to the mounted INI file.
  If the file cannot be parsed, the watcher skips the restart, but requests
  and jobs that read the file again can still fail. Most processes have
  30 seconds to exit after the shutdown signal. ZTP SFTP has 40 seconds,
  including up to 30 seconds shared by all open sessions.

### Changed

- Installation integration tests skip diagnostics, device backups, the ZTP
  provisioned-status mutation, and SMN DHCP pool checks unless the in-pod
  pytest run opts into `ci_only` tests. Render, inventory, ZTP configuration
  GET, and localhost SFTP checks remain enabled before device provisioning.

### Fixed

- The worker's `temporal-setup` init container and the scheduler's
  `wait-for-temporal-namespace` init container now have a 256Mi memory limit,
  up from 64Mi. Under the old limit the Temporal CLI could take minutes to
  start, so namespace and search-attribute calls could hit their 2-minute
  timeout. A fresh install could then wait more than 20 minutes before the
  worker and scheduler started. Each init container now requests 50m CPU
  and 256Mi of memory by default. Check namespace quotas before
  upgrading. Use `temporal.bootstrap.resources` to change these defaults.
- Init containers that wait for PostgreSQL, Redis, NATS, Nautobot, or the
  Temporal frontend now use a 5-second TCP connection timeout, or a 10-second
  connect and read timeout for HTTP health checks, and then retry. Previously,
  one attempt to an address that dropped packets, such as a pod that had just
  stopped, could delay a pod's startup by about 2 minutes. The containers still
  wait until the service is ready.

### Security

- Updated bundled Nautobot from 2.4.45 to 2.4.49. The update requires no
  Nautobot database migration. It fixes these upstream advisories:
  - API token exposure through the "Export Object List" job:
    GHSA-h3qx-qrj8-q6wf.
  - Access to sensitive data from user-authored Jinja2 templates:
    GHSA-546w-cg72-vf5w, GHSA-w2v9-g37h-x98j, GHSA-cvgw-xvrj-67m9,
    GHSA-37vj-hj5p-776g and GHSA-3xc2-mjcm-cm8f.
  - Unsafe URL schemes in custom links and URL custom fields:
    GHSA-gfqr-fp2c-h495 and GHSA-gm4p-rj53-r7qg.
  - Symbolic links in Git repository sync: GHSA-v8x2-8vhg-5vc3.
  - Missing permission checks in the `connected-device` API:
    GHSA-f79c-pvw4-9rw3.
- The Nautobot update changes some behavior. User-authored Jinja2 templates can
  reach only the models of allowlisted apps, and the `meta` filter returns only
  attributes that identify a model. URL custom fields and custom links accept
  only relative URLs and the schemes in `ALLOWED_URL_SCHEMES`. The object
  export and import jobs refuse API tokens.
- If a Nautobot API client lacks permission to view a connected device, the
  `connected-device` endpoint now returns only the device's `id`, `object_type`,
  `url`, and `display` fields. Check integrations that rely on other fields.
- Updated the Nautobot image's urllib3 to 2.8.1 and netutils to 1.19.3.
- Updated the Nautobot image's sqlparse to 0.6.1 for CVE-2026-112307.
- Updated glibc in the Kea and Kea admin images for CVE-2026-146837,
  CVE-2026-146838, and CVE-2026-148716. The Kea image also includes the
  Expat update for CVE-2026-154165.
- Updated the Stork agent in the Kea image to 2.6.2, which includes
  `golang.org/x/net` 0.65.0 and `go-jose` 4.1.9.
- Updated the bundled Temporal server, bootstrap, and admin tools from 1.31.6
  to 1.31.7. This patch release is built with Go 1.26.12 and
  `golang.org/x/net` 0.64.0, which fix GO-2026-7037, GO-2026-7039,
  GO-2026-7049 and GO-2026-7051. The bootstrap image now includes Temporal CLI
  1.11.0. The PostgreSQL schema versions stay the same, so no database
  migration is needed.
- Updated `golang.org/x/net` to 0.64.0 and `golang.org/x/crypto` to 0.60.0 in
  the Temporal UI image, which fixes GO-2026-7051.
- Rebuilt the OIDC proxy image's `oauth2-proxy` 7.15.6 with Go 1.26.12,
  `golang.org/x/net` 0.64.0 and `golang.org/x/crypto` 0.60.0. This fixes
  CVE-2026-97048, where a crafted `Content-Type` header could make the proxy
  use excessive CPU and memory. It also clears scanner reports of
  CVE-2026-97033 through CVE-2026-97039 and CVE-2026-97043. Those affect Go's
  build tools, which the image doesn't include, not the running proxy. The
  proxy version and its options stay the same.
- Removed older system copies of the Kerberos (krb5) libraries from the
  `nv-config-manager` and Nautobot images, which now use the runtime base
  image's krb5 1.21.3. Scanners reported CVE-2024-37370, CVE-2024-37371 and
  CVE-2025-24528 against the older copies.
- Updated the distroless Python, Go and Node.js runtime images to v4.2.6,
  which includes OpenSSL 3.5.10. Updated the Ubuntu base image for the Kea,
  Kea admin and NATS-ready images to `noble-20261120.1`.
- Updated the UI build image to Node.js 24.24.0 and the NATS-ready Go
  toolchain to 1.27.5. Updated the Temporal image's Go builders to 1.26.12
  and 1.27.5.
- Updated UI dependencies to incorporate security fixes, including
  cross-spawn 7.1.2, ws 8.23.4, fast-uri 3.1.9 and 4.2.4, and semver 7.8.6.

## 1.4.4

Changes since 1.4.3. This maintenance release contains the changes below.

### Fixed

- Restored the `nautobot_firewall_models` app in the bundled Nautobot image
  and its enabled apps. 1.4.3 removed the app, which was an incompatible
  change for a patch release. 1.4.4 bundles Firewall Models 2.4.0, the same
  version as 1.4.2.
  - Upgrading from 1.4.2 or earlier: upgrade directly to 1.4.4 and skip the
    firewall-app cleanup described for 1.4.3.
  - Upgrading from 1.4.3: the 1.4.3 upgrade did not drop firewall tables or
    content types, so firewall data that was not explicitly deleted becomes
    available again. If an operator ran
    `nautobot-server migrate nautobot_firewall_models zero`, 1.4.4 recreates
    empty tables. Restore those records from the backup taken before cleanup.
  - Refer to [Firewall Models in 1.4.3 and 1.4.4](https://github.com/dsx-ai-factory/nv-config-manager/blob/1.4.4/docs/nautobot/nautobot-integration.mdx#firewall-models-in-143-and-144).

- Aligned the repository license, source SPDX headers, and external-materials
  notice with the Apache 2.0 release review.
  Air-gapped bundles with optional Skopeo include its upstream Apache 2.0 license.

### Security

- Updated the bundled Temporal server, bootstrap, and admin tools from 1.31.5
  to 1.31.6. This patch release rebuilds Temporal with Apache Thrift 0.25.0,
  klauspost/compress 1.20.2 or later, and golang.org/x/net 0.62.0, which fix
  the Thrift CVEs, GO-2026-6865 and GO-2026-6860. 1.31.6 keeps the same
  PostgreSQL schema versions, so no database migration is needed.

## 1.4.3

Changes since 1.4.2.

### Added

- Added a standalone [integration-test command](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/install/install-airgapped.mdx#run-integration-tests-after-deployment)
  for an existing deployment: `nvcm-installer test install.yaml`. It runs the
  tests bundled in the deployed image without redeploying. The runner requires
  bundled Nautobot and a ready ZTP SFTP container. SSO deployments can
  use Keycloak client credentials or a supplied access-token file. Check the
  [suite prerequisites](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/install/install-airgapped.mdx#test-prerequisites-and-results)
  for topology and gateway hostname assumptions before running it.
- Added a [standalone offline installer archive](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/installer/README.md#from-an-offline-installer-archive)
  that bundles Python and dependency wheels for Linux and macOS on AMD64 and
  ARM64. It bootstraps without internet access or system Python. Stage the
  Helm chart and container images separately.
- Added [Kea DHCPv4 thread and queue controls](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/dhcp/index.mdx#kea-multi-threading)
  through `networkDhcp.kea.multiThreading` and installer
  `dhcp.kea_multi_threading`. CPU-based sizing rounds the DHCP container's CPU
  request up to at least one thread. Explicit thread and queue sizes are also
  supported. Defaults retain Kea's automatic thread count and 64-packet queue;
  CPU-based sizing and an explicit thread count cannot be combined.
- Added [`oidc.proxy.cookieRefresh`](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/install/gateway-api.mdx#oidc-session-refresh)
  to configure request-driven OIDC session refresh. The default remains `"1h"`.
  Set an interval shorter than the forwarded ID token's lifetime; refresh also
  depends on the identity provider and does not extend token lifetimes.

### Changed

- Long-lived services restart when settings in `nv-config-manager.ini`
  change, so changes such as credential rotation take effect after the
  mounted configuration updates. Watching containers in a pod aim to restart
  together 30 to 150 seconds after the file changes.
  Restart logs include only the names of changed settings. Comment,
  whitespace, and ordering changes do not trigger a restart. Restoring a
  value before the delay expires also cancels the restart for that change.
  If parsing fails, the watcher logs the error and leaves
  the process running. A process that does not exit within 30 seconds of the
  restart request is stopped. The DHCP API reads settings on each request
  and restarts only if `dhcp.cors_origins` changes.
- API services allow up to 25 seconds for open requests to finish after
  SIGTERM. DHCP refresh and sync loops and the Config Store cache refresh
  service also stop promptly on SIGTERM.
- Render consumers stop fetching on shutdown and give in-flight messages
  up to 25 seconds to finish before closing the NATS connection. This gives
  completed renders time to acknowledge their messages.
- The Config Manager Temporal worker stops taking new tasks on SIGTERM and
  gives running activities 25 seconds to finish before cancelling them.
- Stable image publishing advances the `major.minor-latest` alias for its
  minor series in configured registries. An older maintenance release can
  advance its minor alias independently of the global `latest` alias.
  Release candidates and stale patches cannot move either alias backward.
- Cable-status persistence now passes each device's full change set to bulk-capable
  DCIM providers, which control their write strategy. The Nautobot plugin uses
  two concurrent updates and one GraphQL interface-to-cable lookup per device
  filtered to the requested names,
  replacing per-batch REST interface lookups. Cable statuses are read live before
  deciding to skip or write each update. Malformed records do not prevent valid
  matches from being saved. The full-device activity timeout increases from
  fifteen minutes to one hour per attempt, with up to three attempts in total;
  single-update providers remain supported.
  Persistence sends background heartbeats with a two-minute heartbeat timeout
  to detect lost workers promptly. Single-update providers keep ten concurrent
  writes; bulk-capable providers control their own concurrency.
  REST GETs retry transient connection failures, timeouts, and HTTP 502/503/504
  once with jittered backoff, excluding TLS verification failures. New standalone
  device cable validations allow a manual retry of transient persistence failures
  without collecting device tables again; site children still fail promptly, and
  released workflow histories retain their previous failure behavior on replay.
- Bundled Nautobot now assigns the MCP read-only token to the dedicated
  `nvcm-mcp-read-only` inventory account. Before upgrading, ensure
  `NAUTOBOT_READ_ONLY_API_TOKEN` differs from the admin token. If its key already
  belongs to another user, the `run-migrations` init container stops. Prefer a
  fresh token of exactly 40 lowercase hexadecimal characters in the
  [configured Nautobot secret](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/overview/mcp.mdx#nautobot-inventory-with-sign-in-disabled).
  Wait for secret synchronization, then rerun the migration init container.
  Registration deletes other tokens owned by `nvcm-mcp-read-only`; MCP clients
  using those Nautobot tokens lose access. Update every affected consumer to use
  the configured token, then reload the MCP server configuration.
  Reassign an existing token only if it is dedicated to MCP, since initialization
  disables writes and restricts its access to inventory. Create `nvcm-mcp-read-only`
  if needed before reassigning. The installer generates a separate token for
  bundled Nautobot. Existing deployments must populate `readOnlyToken` before
  rerunning migrations. External Nautobot deployments need their own view-only
  account and token for inventory tools without sign-in.
- Cable validation now allows five minutes per ARP collection attempt, up from
  two, to accommodate switches with large interface inventories and slow NVUE
  responses. New site validations allow thirty minutes per device, up from ten,
  so the ARP retries and remaining validation stages fit within the child
  workflow deadline. Already-started child workflows keep their existing deadline.
- A render consumer whose NATS fetches keep failing now exits, and Kubernetes
  restarts the container, once no round trip to NATS has completed for
  `CONSUMER_LIVENESS_TIMEOUT_SECONDS` (default 600). Before, it kept retrying
  on a connection that was not coming back while the pod stayed `Running`.
  Expect a container restart where a consumer used to stall. The render
  consumers also export progress metrics for stalls the exit cannot catch,
  such as a handler that never returns. Refer to
  [Render service](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/render/render-service.mdx).
- The Temporal archive service now exits, and Kubernetes restarts the pod, once
  its durable consumer has made no progress for
  `CONSUMER_LIVENESS_TIMEOUT_SECONDS` (default 600). Before, a subscription that
  stopped receiving left the pod `Running` while archiving nothing. A pod that
  is still receiving and retrying messages during an archive backend outage is
  not restarted. A durable deleted while the service runs is re-created after
  its last acknowledged message, so events published in between are still
  archived. The archive pod also serves progress metrics on
  `temporal.archive.metricsPort` (default 8000), scraped by a new PodMonitor when
  `monitoring.podMonitors.enabled` and `temporal.archive.enabled` are set. See
  [Render service](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/render/render-service.mdx).
- Retryable failed workflow stages now wait for a manual retry for a configurable
  window (three hours by default) after automatic activity or child retries are
  exhausted, instead of indefinitely. An unanswered retry wait closes the
  workflow as **Failed** with a non-retryable `StageRetryTimeout` cause. The durable
  timer survives worker restarts and does not limit healthy work or approval
  waits. Existing histories that already took the indefinite failure-wait path
  retain it for replay compatibility.
- Helm `temporal.configManagerWorker.failedStageRetryTimeoutSeconds` configures
  the failed-stage manual retry window in positive integer seconds (default
  10,800, maximum 31,536,000, or 365 days). The chart renders this setting for
  every secrets method. New workflow histories and schedule actions record the
  value so replay and child runs preserve it across restarts and configuration
  changes. Recreate existing schedules to apply a changed retry window. An unset
  key, such as after `helm upgrade
  --reuse-values` from an earlier release, renders the default. Installer
  deployments set it with `temporal.failed_stage_retry_timeout_seconds` in
  `nv-config-manager-install.yaml`. Refer to
  [Failed-stage retry window](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/temporal/temporal-deployment.mdx#failed-stage-retry-window).
- The Config Manager Temporal worker now serves its Temporal SDK metrics on a
  Prometheus endpoint, scraped by a new PodMonitor, whenever
  `monitoring.enabled` and `monitoring.podMonitors.enabled` are set. Series now
  carry the pod's Kubernetes `namespace` label, so workflow results can be
  separated per deployment. The SDK's Temporal `namespace` label becomes
  `exported_namespace`;
  update selectors and grouping that identify a Temporal namespace. These
  metrics no longer use OTLP. Their `job` label changes from
  `nv-config-manager-temporal-worker` to the PodMonitor's
  `<namespace>/<worker deployment name>`. Update dashboards and alerts that
  match the old `job`. The scraped endpoint adds no unit suffix. If your OTLP
  collector adds one, as bundled Alloy does, the `_milliseconds` part disappears
  from the corresponding metric names, such as
  `temporal_request_latency_milliseconds_*`. Duration values remain in
  milliseconds. Refer to
  [Temporal worker metrics](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/overview/observability.mdx#temporal-worker-metrics).
- CNPG clusters now accept `cnpg.<cluster>.affinity.podAntiAffinityType`
  (`preferred` or `required`). The chart defaults now set
  `enablePodAntiAffinity: true` and `podAntiAffinityType: preferred`, which
  match the scheduling CloudNativePG already applied when they were unset.
- The Config Manager Temporal worker's sticky workflow cache now defaults to 200
  entries, compared with the Temporal SDK default of 1,000. It runs at most 10
  workflow tasks concurrently, compared with the SDK default of 100. These
  limits bound the memory retained by cached runs and queue workflow bursts to
  reduce workflow task timeouts. Both limits are set in the new
  `[temporal.worker]` INI section (`max_cached_workflows`,
  `max_concurrent_workflow_tasks`), which the Helm chart renders from
  `temporal.configManagerWorker.maxCachedWorkflows` and
  `maxConcurrentWorkflowTasks`. Invalid values fail worker startup.
- `nv_config_manager_nautobot_change_message_end_to_end_time` gains buckets at
  900, 1,200, 1,800, 2,700, 3,600, and 7,200 seconds. The metric includes queue
  wait, which can exceed ten minutes when one change affects many devices. The
  previous 600-second top bucket grouped longer waits in `+Inf`. Existing
  bucket boundaries are unchanged, so queries on them keep working.
- `nv_config_manager_workflows.workflows` now imports each exported name from
  its defining module when the name is accessed. Importing one workflow module
  no longer imports all of them, so each workflow run's sandbox re-imports only
  the modules that run uses instead of all 29 workflow modules. The package's
  public names are unchanged.
- The bundled Nautobot image no longer includes `nautobot_firewall_models`.
  Deployments that used the app must review their firewall data and plan its
  retention or cleanup before upgrading. Removing the app does not provide a
  migration to a replacement firewall model.
- New render consumers use a default delivery limit of 20. Retryable handler
  failures and device-lock contention count toward that limit; a message that
  still fails on its final allowed delivery is logged and terminated. Existing
  NATS durables retain their own
  `max_deliver`, including `-1` for unlimited retries. Review externally managed
  consumers and the [delivery-limit guidance](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/render/render-service.mdx#external-nats-administration).
- Workflow archive writes now retain their backlog in JetStream while the
  backend is unavailable, with at most two concurrent writes. New archive
  consumers default to 288 deliveries with five-minute retry delays. Permanently
  rejected records and records still failing at the durable's delivery limit
  are logged and discarded. Existing durables retain their configured limits;
  review the [archive consumer settings](https://github.com/dsx-ai-factory/nv-config-manager/blob/cf5cc32323f1e5a9c1a81f8ac50900160561a1fb/docs/render/render-service.mdx#external-nats-administration).

### Fixed

- Switch OS upgrades keep polling during temporary device outages instead of
  letting transport retries stall the workflow heartbeat. Image verification
  polls for up to 55 minutes per attempt, with at most two attempts and a
  one-hour activity timeout per attempt.
- The Nautobot NATS initialization job now supports stream limits above 2 GiB
  by formatting them with exact whole-unit suffixes for the NATS CLI. Helm
  rejects limits that the CLI cannot represent exactly and suggests a
  supported value.
- A workflow now reports completion and logs a warning if publishing its
  result to NATS still fails after three attempts.
- The DHCP config refresh no longer restarts when the DCIM times out, cannot be
  reached, or returns a server error, as it does for a minute or two while its
  database fails over. It skips that cycle, keeps Kea on its last good
  configuration, and tries again after the refresh interval. Previously the
  container exited and could enter `CrashLoopBackOff`. Skips are counted under
  `nv_config_manager_dhcp_query_errors_total{error_type="unavailable"}`, and a
  sustained outage still stops `cache_last_refresh_timestamp` from advancing.
  Client errors and data that fails validation still restart the container, and
  one-shot refreshes still fail.
- Backup stages in deployment, tenant deployment, password rotation, OS upgrade,
  NVLink firmware upgrade, and reprovisioning now await the backup child's result
  so failures and timeouts reach stage failure handling. Previously a failed or
  timed-out backup was reported as backed up and the workflow continued. These
  workflows now stop at the backup stage even if the configuration change
  already took effect. Retry the stage to start a new backup. Without a retry,
  the workflow closes as **Failed** after the failed-stage retry window. A backup
  child can retry its stage until the failed-stage retry window or its 10-minute
  run timeout expires, whichever comes first. The parent then reports a failure
  or timeout. Refer to the backup workflow's page for the underlying error.
  Histories that already used the old child-completion check retain that path
  for replay compatibility.
- Workflow API approve, reject, and retry requests now return `409 Conflict`
  with the status if the workflow closes before the signal arrives. They return
  `404` if the workflow no longer exists. Previously, an unhandled signal
  error could return `500` when a workflow closed before the signal arrived.
  The UI hides **Retry** after a failed stage's workflow closes. On a `409`
  response, it reports that the workflow is no longer running and refreshes
  the workflow.
- `cnpg.<cluster>.affinity.enablePodAntiAffinity: false` now disables pod
  anti-affinity on the CNPG `Cluster`. The chart previously dropped `false`,
  and CloudNativePG then enabled preferred anti-affinity by default.
  Deployments that set `false`, including the `values-local-small.yaml` and
  `values-local-medium.yaml` profiles, will see their database pods' scheduling
  rules change on upgrade
  ([#406](https://github.com/dsx-ai-factory/nv-config-manager/issues/406)).
- `localDev.mockDevices` now takes effect with `secrets.method: eso` and
  `secrets.method: vault-agent`. Before, only `secrets.method: kubernetes`
  rendered `mock = true` in the `[device]` section, so the other methods
  silently kept real device connections.
- With `secrets.method: vault-agent`, pods now carry a `checksum/vault-agent-ini`
  annotation, so a change to the rendered `nv-config-manager.ini` template rolls
  them. Before, the injector kept serving the old template until pods restarted.
- The Temporal worker no longer re-imports `pydantic` and the shared workflow
  libraries in the sandbox for every workflow run. This cuts the per-run startup
  CPU and per-run memory that contributed to workflow task timeouts, deadlock
  errors, and OOMKills during large fan-outs such as site cable validation.
  Every built-in workflow module imports dependencies other than the standard
  library and `temporalio` inside its
  `workflow.unsafe.imports_passed_through()` block. A test enforces this pattern.
  The workflows package README documents it for plugin workflows. The
  worker also passes through `annotated_types`, which Pydantic imports lazily
  after those blocks have closed.
- `workflow-cli` now sends the default of a list option as a list when the
  option is omitted. Previously, it split the default's text on commas,
  producing values such as `["['Active'", "'Provisioned']"]` for `--status`.
  Commands such as `site-cable-validation` then failed at the first stage unless
  you supplied every list option explicitly.
- Helm now rejects CNPG backup configurations with an unsupported destination
  or missing S3 bucket or path. When enabling backups, set
  `cnpg.backup.destinationType: s3`, `cnpg.backup.s3.bucket`, and
  `cnpg.backup.s3.path`. Backup-credential ExternalSecrets now follow the backup
  settings of enabled clusters, including Nautobot, instead of the unused
  `cnpg.backup.enabled` value.
- Cumulus neighbor discovery now collects IPv4 and IPv6 neighbors through the
  split NVUE endpoints on Cumulus Linux 5.15 and later, while retaining the
  legacy endpoint for earlier versions. Missing data for one address family no
  longer discards the other family's neighbors.
- Render queue claims are atomic, preventing concurrent producers from
  publishing duplicate render requests or clearing another producer's queued
  flag after a failed publish.
- Helm and Argo CD run the template updater after Config Store migrations,
  so template loading no longer races database initialization.
- AIR deployment checks now use the Temporal bootstrap image's CLI to verify
  search attributes. Failed checks retain their diagnostics, and workers restart
  only when a successful check confirms missing attributes.
- The ZTP SFTP server offers ECDSA as well as RSA host keys, allowing Cumulus
  clients without RSA SHA-2 support to negotiate a host key after the Paramiko
  dependency update.
- Helm renders `temporal.dynamicConfig` in Temporal's native key-to-values
  mapping format, preserving configured values and namespace constraints.

### Security

- Config Manager 1.2.x no longer receives security updates. Upgrade to a
  supported series, 1.3.x or 1.4.x, to continue receiving security updates.
- Updated Python, Go, installer, UI, and runtime-image dependencies to
  incorporate security fixes. Bundled oauth2-proxy is now 7.15.6 and the Stork
  agent is 2.6.0. SSH dependencies require Paramiko 5.0.1 or later.
- Updated the Temporal Web UI's Markdown dependency and preserved the
  Nautobot runtime image's patched zlib library instead of replacing it with
  the builder's copy.
- Updated Temporal Web UI to 2.58.1, Next.js to 15.5.29, and
  `graphql-core` to 3.2.14. The Temporal Web UI server build now uses
  `golang.org/x/net` 0.63.0.

## 1.4.2

Changes since 1.4.1. Released November 16, 2026.

### Added

- Added [Cisco IOS XR support](docs/user-guides/cisco-ios-xr/index.mdx)
  over NETCONF for configuration backup and deployment, cable validation,
  password rotation, and diagnostics. Rescue configuration and OS image
  installation are not supported.
- Added [Arista EOS zero-touch provisioning](docs/network-ztp/configuration.mdx)
  and [password rotation](docs/temporal/workflows/device-password-rotation.mdx).
  EOS provisioning requires a matching boot-script template and a reachable
  ZTP SFTP endpoint for the intended configuration.
- Added [workflow plugin images](docs/temporal/temporal-deployment.mdx#workflow-plugins)
  with startup validation and Helm-managed API access rules.
- Added installer `cluster.custom_labels` for Kubernetes resources and exported
  metrics. Configure them in the TUI's **Cluster** screen or in
  [installer YAML](docs/install/configuration-samples.mdx#custom-deployment-labels).
- Added separate controls for Temporal History replicas and persisted shards.
  [Pin an existing cluster's shard count](docs/temporal/temporal-deployment.mdx#history-shards-and-replicas)
  before scaling replicas.
- DHCP container probes (liveness, readiness, startup) are now configurable per
  container (`kea`, `healthcheck`, `api`, `confgen`) through
  [`networkDhcp.probes`](docs/dhcp/index.mdx#configure-container-probes)
  in Helm values. Existing probe defaults are preserved.

### Changed

- Updated the managed Temporal server and bootstrap tools from 1.30.7 in
  1.4.1 to 1.31.5, through the intermediate 1.30.8 update.
  The frontend init container upgrades PostgreSQL core/visibility schemas to
  1.19/1.14. Review the [upgrade and rollback notes](docs/temporal/temporal-deployment.mdx#upgrading-from-temporal-1308-to-1315)
  before upgrading an existing deployment.
- Direct Vault lookups from `load_secret` now require `VAULT_ADDR`. Set
  `VAULT_NAMESPACE` when needed. File-backed secret loading, including
  ESO-synced configuration secrets, is unchanged. Review
  [local template testing](docs/render/template-expansion.mdx#local-plugin-testing)
  when upgrading.
- Short workflow attribution identities can use the optional
  [`global.defaultUserDomain`](docs/temporal/temporal-deployment.mdx#workflow-attribution-domain)
  fallback. Authenticated email identities retain their own domain.
- Updated the bundled Nautobot image to 2.4.45 and refreshed CA trust in runtime
  images. Custom OIDC proxy images must provide refreshed CA stores.

### Fixed

- The installer now refuses to deploy when `--load-kind` is set but the current
  kube context is not the matching Kind cluster, or when `images.source` is
  `local` and the context does not look like a cluster on this machine. Set
  `NVCM_INSTALLER_ALLOW_REMOTE_CLUSTER_FOR_LOCAL_IMAGES=1` to bypass the
  `images.source: local` check for clusters that can use locally built images.
- Installer content hashes no longer depend on wall-clock time, preventing
  unchanged jobs and templates from being detected as changed across runs.
- Gateway retries recover requests that never reached a backend during endpoint
  changes. Browser-proxy HTTP 502 retries are limited to GET and HEAD. Review the
  [retry settings](docs/install/gateway-api.mdx#gateway-retries) for controller and
  shared-Gateway behavior.
- DHCP readiness compares the running Kea configuration with the desired
  configuration hash, so readiness reflects whether configuration has converged.
- MCP starts when DHCP is not deployed. DHCP requests report that the service
  is unavailable while other MCP capabilities remain usable. Workflow response
  redaction also preserves pagination metadata.
- The Configs page opens a device when you select its row outside action buttons.
- `temporal.gateway.devUi.allowedGroups` is now enforced by the OIDC proxy. It
  was previously ignored, so every authenticated user could open Temporal Web
  and act on any workflow. Deployments that set it will start returning 403 to
  users outside the listed groups.

## 1.4.1

### Added

- Added Hyper-reach cable validation and its AIR demonstration. These features
  were backported to the 1.4.1 release branch.

### Fixed

- The AIR Hyper-reach fixture installs its LLDP host in a chassis DeviceBay and
  advertises the chassis name, enabling parent-chassis validation in simulation.
  The accompanying documentation and report examples use the chassis identity.

## 1.4.0

### Added

- Added a pluggable DCIM interface with a bundled Nautobot provider, typed
  location references, and pluggable template render data. Provider authors can
  use the DCIM contribution guide without modifying the platform services.
- Extracted reusable device and infrastructure clients, logging, workflow
  contracts, activities, and built-in workflows into installable workspace
  packages. Workflow plugins register through the
  `nv_config_manager.workflows` entry-point group.
- Added plugin scheduler registration and a shared scheduler host. Select
  schedulers explicitly with `temporal.scheduler.schedulers`; the default
  `builtin.backup` entry reconciles backups for the Nautobot provider.
- Added Juniper Junos device support for configuration operations, cable
  validation, password rotation, diagnostics, and OS upgrades.
- Expanded Arista EOS support with running-image discovery, technical-support
  archives, and environment, transceiver, interface-counter, and interface-MAC
  diagnostics.
- Added Redis exporter support and DHCP reconciliation metrics and structured
  logs, including a UI indication when DHCP configuration becomes stale.
- Added `GET /v1/workflow/{form_id}/form`, keyed by each form-enabled workflow's
  explicit, stable `workflow_form_id`, which returns a version 1 form envelope:
  a form projection of its input schema (`schema`), a
  validated RJSF `ui_schema`, `ui_schema_version`, the UI capabilities the form
  `requires`.
- Added the opt-in `GET /v1/workflow/metadata?include=form` representation with
  each workflow's launcher `group`, stable `form_id`, and `has_form` status. The
  request without `include=form` retains its previous response shape for
  compatibility with existing generated clients.
- Workflow plugins can declare launcher forms on their input models with an
  `rjsf_ui_schema` class variable, the `api_options`, `device_field`, and
  `location_field` core-field helpers, the `variant_rows` composite row helper,
  and the `ServerOwned`, `FormExcluded`, and `FormSchema` field markers from
  `nv_config_manager_workflows.ui`. See the workflows package README.
- Form declarations can preserve mutually exclusive input modes and numeric
  cross-field checks with `exclusiveGroups` and `fieldComparisons`; shipped
  multi-select links may retain a server-owned legacy query separator.
- The workflow API validates form declarations in a form catalog separate from
  the execution registry. An invalid built-in form fails API startup and CI form
  validation without preventing Temporal workers, schedulers, MCP, or the CLI
  from starting. An invalid third-party plugin form keeps the workflow and its
  execution endpoint available: `/form` returns HTTP 503 with error code
  `workflow_form_unavailable`, and the launcher shows a generic unavailable
  message. The sanitized validation detail remains available in API startup
  logs, the form catalog, and the plugin-validation CLI.

### Changed

- Corrected Go module paths and imports to use the repository's
  `github.com/dsx-ai-factory/nv-config-manager` location. Go bindings consumers
  must update imports and select a release containing the corrected module path.
- Scheduled and syslog-triggered backups fail after activity retries instead
  of waiting indefinitely for a manual stage retry. Interactive and child
  backups retain their retry controls unless `terminate_on_failure` is set.
- Backups for backup-enabled devices with rendering disabled skip the intended
  configuration drift check. Render-enabled devices still need an intended
  configuration in the Config Store.
- Render updates select enabled devices according to aggregate ownership;
  disabled devices are excluded from template-triggered updates. VLAN
  relationship changes also trigger configuration rendering.
- Cumulus ZTP retrieves rendered startup configuration over SFTP. Allow TCP
  2222 from device subnets to the ZTP service in addition to the HTTP or HTTPS
  bootstrap path.
- Spectrum-X overlay assignment can remove selected port assignments without
  adding a replacement and cleans up unused device-level VRF associations.
- Gateway monitoring covers configured browser and JWT-only service routes;
  bundled NATS is monitored through its in-cluster HTTP endpoint.
- Workflow launcher forms are rendered with RJSF from the `/form` envelope.
  The UI shows a "needs a newer UI" state for a form version or capability it
  does not support, instead of rendering a partial form. Existing workflow
  request schema shapes and Pydantic validation rules are unchanged: form
  declarations do not change API request models, MCP tool schemas, or the
  corresponding generated-client models.
- Deploy the workflow API before the UI when upgrading to the schema-driven
  browser forms. A new UI paired with an older API intentionally disables
  browser form links and shows an API-upgrade message without probing form
  endpoints; API and CLI workflow execution remain available.
- The workflow HTTP API now treats fields marked `ServerOwned` as authoritative
  request identity: it replaces submitted `user` values with values derived
  from the authenticated request. Built-in backup inputs keep `user_domain`
  `FormExcluded`: the API preserves a non-empty caller value and derives the
  legacy fallback when the value is missing, null, or empty. The Port LLDP Info
  endpoint also rejects incomplete or mixed lookup methods, and the SpX Overlay
  Creation endpoint rejects a route-distinguisher range unless
  `rd_min < rd_max`. These checks run after request-model validation and before
  a workflow starts; they do not change the request schema or Temporal replay
  deserialization.
- Canonicalization failures from workflow HTTP endpoints now return HTTP 422
  responses using the documented FastAPI `HTTPValidationError` envelope. The
  `detail` value is a validation-error list rather than the previous string.

### Fixed

- DHCP sync and refresh processes mount the INI directory so ConfigMap updates
  remain visible. Lease summaries read active leases from the shared database,
  and reconciliation tolerates reads cancelled by a Nautobot replica.
- UI, Nautobot, and Temporal UI health probes bypass the OIDC login redirect.
- Fixed Arista confirmed-commit sequencing, connected-host discovery without a
  tenant, and the Nautobot alias field used by host metadata workflows.
- Fixed Config Store comparison statistics and diff spacing, and ZTP serial
  validation when no matching device exists.
- Improved installer recovery from transient Air setup timeouts, local-source
  upload, and inventory-only device handling.
- Services with tracing enabled no longer leak memory on every outbound aiohttp
  session. With no OpenTelemetry meter provider configured, the aiohttp
  instrumentation registered a new meter on the global proxy provider for each
  `ClientSession`, and the proxy provider never releases them. The DHCP API
  opens a session for every healthcheck, so it grew about 20MiB a day and was
  OOM-killed every one to three days. The HTTP client instrumentors now use a
  no-op meter provider.
- The DHCP `api` container's default memory request and limit
  (`networkDhcp.resources.api`) go from 128Mi to 256Mi. A fresh pod already
  used about 105Mi of the old limit.
- Render consumers on bundled NATS now re-create their stream when it is
  missing, instead of retrying `stream not found` until restarted. A NATS pod
  rescheduled after nats-box started came back without JetStream state, and
  nothing re-ran stream setup. Runtime-created streams now use the configured
  names, subjects, and the same limits as nats-ready.
- nats-ready no longer logs NATS passwords or token-only credentials in the
  server address.
- Nautobot upgrades no longer wipe nv-config-manager's Redis data. The Nautobot
  Django cache shared Redis database 0 with nv-config-manager, and
  `nautobot-server post_upgrade` clears that cache with `FLUSHDB`. Every
  Nautobot web pod runs it on start, so each deploy deleted the published KEA
  DHCP config several times, and DHCP sidecars waited up to one refresh
  interval for it to come back. The Nautobot cache now uses its own database,
  set by `externalServices.redis.nautobotCacheDb` (default 1, Nautobot's
  upstream cache database). On a shared
  external Redis, set it to a database nothing else uses. The chart rejects a
  value equal to `externalServices.redis.db` or `lockDb` when it deploys
  Nautobot. After upgrading, delete the leftover `:1:nautobot*` keys from
  database 0; see "Upgrading From an Earlier Release" in the Nautobot
  integration docs.

### Security

- Updated Python, UI, Temporal, and container dependencies, and restricted
  internal service authentication to the SPIFFE identity path.

## 1.3.1

### Added

- Added a DHCP lease API and dashboard with searchable, paginated views of
  leases, reservations, pools, and subnet data.
- Added site configuration backup and live configuration-diff workflows,
  including bulk device selection, child-workflow result reporting, and
  workflow action auditing.
- Added YAML-driven Nautobot group-to-role mappings for JWT-authenticated users
  and gated integration coverage for the RBAC configuration.
- Added OpenTelemetry tracing and metrics across services and Temporal
  workflows, plus optional NATS exporter monitoring for Nautobot messaging.
- Added support for kgateway, external Temporal deployments, image digests,
  Ceph-backed ZTP storage, and installer-managed Vault/OpenBao and PVC content.

### Changed

- Improved workflow and device UI filtering, sorting, site context, forms,
  status details, accessibility, and error presentation.
- Expanded the Spectrum-X AIR topology, templates, examples, and end-to-end
  switch-management documentation.
- Improved installer behavior for local images, secrets, storage staging,
  deployment updates, and Python 3.13 environments.

### Fixed

- Fixed a Nautobot uWSGI self-deadlock on `/metrics/` by running
  `prometheus_client` in multiprocess mode, and scrape Nautobot via `/metrics/`
  instead of `/metrics` to avoid recurring 404s. Nautobot metrics now aggregate
  across all uWSGI workers instead of reporting only the worker that answered
  the scrape. The multiprocess metrics directory is an `emptyDir` with a size
  limit so it starts empty on every pod start and cannot grow without bound,
  and the Celery probes no longer leave metric files behind on each check.
- Fixed multi-deploy result duplication, backup persistence reporting,
  intended-configuration validation, workflow locking, and several workflow
  replay and child-workflow edge cases.
- Fixed ZTP streaming and storage handling, including download hardening and an
  ONIE provisioning race condition.
- Fixed authentication and authorization edge cases involving JWKS caching,
  SPIFFE path matching, in-cluster Nautobot requests, and Temporal codec CORS.
- Fixed Helm deployment issues involving Temporal image credentials, Redis
  update strategy, monitoring namespaces, and Nautobot readiness checks.

### Security

- Added CodeQL and secret scanning, a secret-free build stage for untrusted pull
  requests, and repository guidance and hooks for cryptographically signed
  commits.
- Hardened installer archive extraction, ZTP download streaming, shell tooling,
  and container images, and updated vulnerable application and UI dependencies.

## 1.3.0

### Added

- Added an MCP server for NVIDIA Config Manager, including workflow tools,
  standard OAuth discovery endpoints, and a Microsoft Entra ID compatibility
  proxy for native MCP clients.
- Added an installer-driven NVIDIA AIR simulation workflow with interactive and
  headless operation, topology setup, image selection, launch progress, and
  troubleshooting documentation.
- Added InfiniBand PKey creation and membership workflows and a port GUID
  discovery workflow, with UI forms, UFM integration, GUID normalization, drift
  handling, and user guides.
- Added SpX Overlay creation, assignment, deletion, and tenant-change workflows
  with UI forms, VRF-to-VXLAN associations, namespace-aware behavior,
  route-distinguisher allocation, and user guides.
- Added generated Go clients for the config-store, DHCP, render, Temporal, and
  ZTP APIs, with generation and contract-drift checks in CI.
- Added an optional local observability stack with Prometheus, Alloy,
  PodMonitors, probes, alerting rules, and an NVIDIA Config Manager dashboard.
- Added Nautobot bootstrap support for custom fields, including NICo interface
  identifiers and related status metadata.

### Changed

- Refactored the workflow UI with server-side filtering, pagination, clearer
  labels and authentication errors, and updated workflow forms.
- Expanded the UI authentication controls with a logout option and clearer
  unauthorized-user states.
- Expanded the SuperPOD and AIR example topologies, Cumulus Linux 5.16.1
  templates, and UFM development fixtures.
- Published the documentation site from the public repository and expanded the
  installation, API, authentication, observability, MCP, workflow, and AIR
  simulation guides.
- Improved air-gapped packaging and registry upload support, including
  architecture-specific bundles and bundled dependency metadata.

### Fixed

- Fixed workflow replay and state handling, including nullable fields, newly
  added search attributes, and preservation of pending tenant-deploy state.
- Fixed Helm deployment edge cases involving shared GatewayClasses, monitoring
  namespaces and ports, DHCP liveness checks, OIDC secrets, and cluster-local
  Temporal service names.
- Fixed authentication handling for Temporal codec endpoints.

### Security

- Updated application dependencies, Go tooling, Stork, and distroless runtime
  images to incorporate current security fixes.
- Hardened CI pipelines and improved static-analysis accuracy and coverage.

## 1.2.3

### Security

- Fixed a regression in default authentication behavior introduced when consolidating
  service authentication into the shared mono-repo auth library. When SSO is enabled,
  service endpoints now require authentication by default, with health checks and
  metrics as explicit unauthenticated exceptions.
- Added Envoy header removal for spoofable identity headers, including
  `ssl-client-cert` and `X-Auth-*` headers, so legacy mTLS auth paths cannot be
  reached by forging client-supplied headers.

## 1.2.2

- Official OSS release.
