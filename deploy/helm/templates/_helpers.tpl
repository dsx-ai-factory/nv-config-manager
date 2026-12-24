{{/*
Init and migration resources are opt-in, independently of RuntimeClass selection.
Render explicit maps without merging defaults: a request-only override must not
inherit a smaller limit. Only the health-check service had resources before these
settings existed; retain that budget when its key is omitted. An explicit empty
map clears it. Keep these legacy defaults documented in values.yaml.
*/}}
{{- define "nv-config-manager.globalResources" -}}
{{- if and (eq .key "healthCheckResources") (not (hasKey .root.Values.global .key)) -}}
{{- toYaml (dict "requests" (dict "cpu" "10m" "memory" "16Mi") "limits" (dict "cpu" "50m" "memory" "32Mi")) -}}
{{- else -}}
{{- toYaml (get .root.Values.global .key | default dict) -}}
{{- end -}}
{{- end -}}

{{/*
Runtime selection for chart-owned pods. An explicit empty component override
opts out of the global runtime. Operators own RuntimeClass installation,
scheduling constraints and overhead; this chart only selects a class.
*/}}
{{- define "nv-config-manager.runtimeClass" -}}
{{- $name := get .root.Values.global "runtimeClassName" -}}
{{- $overrides := .root.Values.global.runtimeClassOverrides | default dict -}}
{{- if hasKey $overrides .component -}}
{{- $name = get $overrides .component -}}
{{- end -}}
{{- if not (kindIs "string" $name) -}}
{{- fail "runtimeClassName and runtimeClassOverrides values must be strings" -}}
{{- end -}}
{{- if $name -}}
{{- if or (gt (len $name) 253) (not (regexMatch "^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$" $name)) -}}
{{- fail "runtimeClassName must be a Kubernetes DNS subdomain name" -}}
{{- end -}}
runtimeClassName: {{ $name | quote }}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.failedStageRetryTimeoutSeconds" -}}
{{- $seconds := .Values.temporal.configManagerWorker.failedStageRetryTimeoutSeconds -}}
{{- /*
Missing or null, e.g. after helm upgrade --reuse-values from a release that predates
this key: use the three-hour default, as the services do for an unset INI value.
*/ -}}
{{- if kindIs "invalid" $seconds -}}
{{- $seconds = 10800 -}}
{{- end -}}
{{- /*
Values files decode numbers as float64, which toString renders in exponent form
from 1e+06 upward. Convert whole floats within the exactly representable integer
range (2^53) to int64 so they render as decimal digits; fractional and larger
floats stay floats and fail the check below.
*/ -}}
{{- if kindIs "float64" $seconds -}}
{{- if and (eq $seconds (floor $seconds)) (le $seconds 9007199254740992.0) -}}
{{- $seconds = int64 $seconds -}}
{{- end -}}
{{- end -}}
{{- if not (regexMatch "^[1-9][0-9]*$" (toString $seconds)) -}}
{{- fail "temporal.configManagerWorker.failedStageRetryTimeoutSeconds must be a positive integer" -}}
{{- end -}}
{{- /*
365 days, matching MAX_FAILED_STAGE_RETRY_TIMEOUT_SECONDS in the workflows package.
The value is decimal digits here; more than eight digits always exceeds the limit.
*/ -}}
{{- $digits := toString $seconds -}}
{{- if or (gt (len $digits) 8) (gt (int64 $digits) 31536000) -}}
{{- fail "temporal.configManagerWorker.failedStageRetryTimeoutSeconds must not exceed 31536000 seconds (365 days)" -}}
{{- end -}}
{{- $seconds -}}
{{- end -}}

{{/*
Expand the name of the chart.
*/}}
{{- define "nv-config-manager.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Historical upstream defaults identify an upgrade migration, not a custom image.
Keep this old tag fixed when the active binary pin changes in the Dockerfile.
*/}}
{{- define "nv-config-manager.oidcProxyCustomImage" -}}
{{- $legacy := .Values.oidc.proxy.image -}}
{{- $oldRepository := "quay.io/oauth2-proxy/oauth2-proxy" -}}
{{- $oldTag := "v7.15.5" -}}
{{- $repository := $legacy.repository | default $oldRepository -}}
{{- $tag := $legacy.tag | default $oldTag -}}
{{- if and (or $legacy.repository $legacy.tag) (not (and (eq $repository $oldRepository) (eq $tag $oldTag))) -}}
{{- printf "%s:%s" $repository $tag -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.oidcProxyImage" -}}
{{- $custom := include "nv-config-manager.oidcProxyCustomImage" . -}}
{{- if $custom -}}
{{- $custom -}}
{{- else -}}
{{- $image := deepCopy (.Values.global.images.oidcProxy | default dict) -}}
{{- if not $image.repository -}}
{{- /* Follow the project registry when the wrapper repository is unset. */ -}}
{{- $mainRepository := .Values.global.images.nvConfigManager.repository -}}
{{- if not (hasSuffix "/nv-config-manager" $mainRepository) -}}
{{- fail "set global.images.oidcProxy.repository to the CA-refreshed project image; it cannot be inferred from global.images.nvConfigManager.repository" -}}
{{- end -}}
{{- $_ := set $image "repository" (printf "%s-oidc-proxy" $mainRepository) -}}
{{- end -}}
{{- include "nv-config-manager.image" (dict "root" . "image" $image) -}}
{{- end -}}
{{- end -}}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "nv-config-manager.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "nv-config-manager.labels" -}}
helm.sh/chart: {{ include "nv-config-manager.chart" . }}
{{ include "nv-config-manager.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | default .Chart.Version | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: nv-config-manager
{{- end }}

{{/*
Resolve an NVIDIA Config Manager image tag. Release pipelines may set a
per-image tag; checked-in values fall back to the chart version so the source
tree has only one version to maintain.
*/}}
{{- define "nv-config-manager.imageTag" -}}
{{- .image.tag | default .root.Chart.AppVersion | default .root.Chart.Version -}}
{{- end }}

{{/*
Resolve a full NVIDIA Config Manager image reference. A digest pin
(sha256:<hex>, set by deploy automation) takes precedence over any tag and
renders repository@digest; otherwise fall back to repository:tag with the
imageTag chart-version fallback. Takes the same dict as imageTag:
(dict "root" . "image" .Values.global.images.<name>)
*/}}
{{- define "nv-config-manager.image" -}}
{{- if .image.digest -}}
{{- .image.repository }}@{{ .image.digest -}}
{{- else -}}
{{- .image.repository }}:{{ include "nv-config-manager.imageTag" . -}}
{{- end -}}
{{- end }}

{{/*
Resolve the Temporal gRPC endpoint.  When the project-owned server is
disabled, a user-managed Temporal endpoint is required instead.
*/}}
{{- define "nv-config-manager.temporalGrpcAddress" -}}
{{- if .Values.temporal.server.enabled -}}
{{- $temporalName := include "nv-config-manager.componentName" (dict "root" . "component" "temporal") -}}
{{ printf "%s-frontend-service.%s.svc.cluster.local:%v" $temporalName .Values.global.namespace .Values.temporal.services.frontend.port }}
{{- else -}}
{{- required "temporal.client.address is required when temporal.server.enabled=false" .Values.temporal.client.address -}}
{{- end -}}
{{- end }}

{{/*
Resolve the Temporal history shard count while preserving the legacy fallback
to the number of History service replicas.
*/}}
{{- define "nv-config-manager.temporalShardCount" -}}
{{- default .Values.temporal.services.history.replicas .Values.temporal.numHistoryShards -}}
{{- end }}

{{/*
Render a Temporal TLS server name as a single raw INI value.  Helm's `quote`
helper produces YAML quotes, which ConfigParser preserves as part of the TLS
domain name.  Limit the value to DNS-name/IP-literal characters so direct
Helm values cannot add another INI setting.
*/}}
{{- define "nv-config-manager.temporalTLSServerName" -}}
{{- $serverName := .Values.temporal.client.tls.serverName | default "" -}}
{{- if $serverName -}}
{{- if not (regexMatch `^[A-Za-z0-9:.-]+$` $serverName) -}}
{{- fail "temporal.client.tls.serverName may contain only DNS-name or IP-literal characters" -}}
{{- end -}}
{{- $serverName -}}
{{- end -}}
{{- end }}

{{- define "nv-config-manager.temporalClientTLSVolumeMount" -}}
{{- if .Values.temporal.client.tls.enabled }}
- name: temporal-client-tls
  mountPath: /var/run/secrets/temporal-client-tls
  readOnly: true
{{- end }}
{{- end }}

{{- define "nv-config-manager.temporalClientTLSVolume" -}}
{{- if .Values.temporal.client.tls.enabled }}
- name: temporal-client-tls
  secret:
    secretName: {{ required "temporal.client.tls.secretName is required when TLS is enabled" .Values.temporal.client.tls.secretName }}
{{- end }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "nv-config-manager.selectorLabels" -}}
app.kubernetes.io/name: {{ include "nv-config-manager.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Workload ServiceAccount (Vault K8s/JWT auth binds to this identity; must match Vault role).
*/}}
{{- define "nv-config-manager.serviceAccountName" -}}
{{- .Values.global.serviceAccountName | default "vault-access-sa" -}}
{{- end }}

{{/*
max_bytes that nats-ready applies to bundled NATS streams. Runtime services
use the same value when they re-create a missing stream, so the two agree.
The nats-ready binary embeds 20 GiB; the nats CLI path uses streamMaxBytes.
*/}}
{{- define "nv-config-manager.localStreamMaxBytes" -}}
{{- if .Values.nautobotNats.natsReady.useNatsCli -}}
{{- .Values.nautobotNats.natsReady.streamMaxBytes | default 104857600 | int64 -}}
{{- else -}}
21474836480
{{- end -}}
{{- end -}}

{{/*
The NATS CLI parses a 32-bit integer before applying its binary unit suffix.
Scale large stream limits exactly; never round the configured byte count.
*/}}
{{- define "nv-config-manager.natsCliStreamMaxBytes" -}}
{{- $limit := include "nv-config-manager.localStreamMaxBytes" . | int64 -}}
{{- $bytes := $limit -}}
{{- $scale := int64 1 -}}
{{- $suffix := "" -}}
{{- range $unit := list "K" "M" "G" "T" -}}
{{- if gt $bytes 2147483647 -}}
{{- $bytes = div $bytes 1024 -}}
{{- $scale = mul $scale 1024 -}}
{{- $suffix = $unit -}}
{{- end -}}
{{- end -}}
{{- $remainder := mod $limit $scale -}}
{{- if ne $remainder 0 -}}
{{- $suggestion := sub $limit $remainder -}}
{{- $increase := sub $scale $remainder -}}
{{- if le $limit (sub 9223372036854775807 $increase) -}}
{{- $suggestion = add $limit $increase -}}
{{- end -}}
{{- fail (printf "nautobotNats.natsReady.streamMaxBytes=%d cannot be expressed exactly by the NATS CLI; try nautobotNats.natsReady.streamMaxBytes=%d" $limit $suggestion) -}}
{{- end -}}
{{- printf "%d%s" $bytes $suffix -}}
{{- end -}}

{{/*
Deployment rollout strategy.
Pass root and, optionally, strategy. Global strategy wins when set so local
overrides can switch every Deployment to Recreate in one place.
*/}}
{{- define "nv-config-manager.deploymentStrategy" -}}
{{- $strategy := .strategy | default dict -}}
{{- if .root.Values.global.deploymentStrategy -}}
{{- $strategy = .root.Values.global.deploymentStrategy -}}
{{- end -}}

{{- if $strategy }}
{{- $type := $strategy.type | default "RollingUpdate" -}}
strategy:
  type: {{ $type }}
{{- if eq $type "RollingUpdate" }}
{{- $rollingUpdate := $strategy.rollingUpdate | default dict }}
  rollingUpdate:
    maxSurge: {{ $rollingUpdate.maxSurge | default "25%" }}
    maxUnavailable: {{ $rollingUpdate.maxUnavailable | default 0 }}
{{- end }}
{{- end }}
{{- end }}

{{/* HTTPRoute parent reference for chart-managed or shared Gateways. */}}
{{- define "nv-config-manager.gatewayParentRef" -}}
- name: {{ .Values.gateway.name }}
  namespace: {{ .Values.gateway.namespace | default .Values.global.namespace }}
  {{- with .Values.gateway.sectionName }}
  sectionName: {{ . }}
  {{- end }}
{{- end -}}

{{/*
Resolve the Gateway API controller selected by the chart.

`ingress.type` predates the Gateway API migration and remains the canonical
controller selector so existing values files do not need a no-op rename.
`gateway.type` is accepted as a transition alias for configurations generated
by early Gateway API releases. Setting both to different values is ambiguous.
*/}}
{{- define "nv-config-manager.gatewayControllerType" -}}
{{- $ingress := .Values.ingress | default dict -}}
{{- $gateway := .Values.gateway | default dict -}}
{{- $ingressType := get $ingress "type" | default "" -}}
{{- $gatewayType := get $gateway "type" | default "" -}}
{{- if and $ingressType $gatewayType (ne $ingressType $gatewayType) -}}
{{- fail (printf "ingress.type (%q) and gateway.type (%q) must match when both are set" $ingressType $gatewayType) -}}
{{- end -}}
{{- coalesce $ingressType $gatewayType "envoyGateway" -}}
{{- end -}}

{{/*
Generate the base hostname for the gateway
*/}}
{{- define "nv-config-manager.hostname" -}}
{{- .Values.gateway.baseHostname }}
{{- end }}

{{/*
Get the Nautobot server URL based on whether local deployment is enabled
(internal URL for in-cluster API calls)
*/}}
{{- define "nv-config-manager.nautobotServer" -}}
{{- if .Values.externalServices.nautobot.local -}}
{{- $nautobotName := include "nv-config-manager.componentName" (dict "root" . "component" "nautobot") -}}
http://{{ $nautobotName }}
{{- else -}}
{{- required "externalServices.nautobot.server is required when nautobot.local=false" .Values.externalServices.nautobot.server -}}
{{- end -}}
{{- end -}}

{{/*
Get the Nautobot public URL for user-facing links (e.g. device metadata in config-store API).
When local=true this is the gateway hostname; when local=false this is the external server URL.
*/}}
{{- define "nv-config-manager.nautobotPublicUrl" -}}
{{- if .Values.externalServices.nautobot.local -}}
https://{{ tpl .Values.nautobot.gateway.hostname . }}
{{- else -}}
{{- required "externalServices.nautobot.server is required when nautobot.local=false" .Values.externalServices.nautobot.server -}}
{{- end -}}
{{- end -}}

{{/*
Resolve the provider-neutral DCIM endpoint. External providers must state an
endpoint directly; Nautobot inherits the historical configuration by default.
*/}}
{{- define "nv-config-manager.dcimServer" -}}
{{- if .Values.dcim.server -}}
{{- tpl .Values.dcim.server . -}}
{{- else if eq (.Values.dcim.provider | default "nautobot-2x") "nautobot-2x" -}}
{{- include "nv-config-manager.nautobotServer" . -}}
{{- else -}}
{{- fail "dcim.server is required when dcim.provider is not nautobot-2x" -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.dcimPublicUrl" -}}
{{- if .Values.dcim.publicUrl -}}
{{- tpl .Values.dcim.publicUrl . -}}
{{- else if eq (.Values.dcim.provider | default "nautobot-2x") "nautobot-2x" -}}
{{- include "nv-config-manager.nautobotPublicUrl" . -}}
{{- else -}}
{{- include "nv-config-manager.dcimServer" . -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.dcimDisplayName" -}}
{{- if .Values.dcim.displayName -}}
{{- .Values.dcim.displayName -}}
{{- else if eq (.Values.dcim.provider | default "nautobot-2x") "nautobot-2x" -}}
Nautobot
{{- else -}}
{{- .Values.dcim.provider | default "DCIM" -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.dcimVerify" -}}
{{- $verify := .Values.dcim.verify -}}
{{- if or (kindIs "bool" $verify) (ne $verify "") -}}
{{- $verify -}}
{{- else -}}
{{- .Values.externalServices.nautobot.verify -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.dcimCacheRefreshInterval" -}}
{{- .Values.dcim.cacheRefreshInterval | default .Values.externalServices.nautobot.cacheRefreshInterval -}}
{{- end -}}

{{- define "nv-config-manager.dcimCacheTtl" -}}
{{- .Values.dcim.cacheTtl | default .Values.externalServices.nautobot.cacheTtl -}}
{{- end -}}

{{/*
Get the Redis host based on whether local deployment is enabled
*/}}
{{- define "nv-config-manager.redisHost" -}}
{{- if .Values.externalServices.redis.local -}}
{{- $redisName := include "nv-config-manager.componentName" (dict "root" . "component" "redis") -}}
{{ $redisName }}-master
{{- else -}}
{{- required "externalServices.redis.host is required when redis.local=false" .Values.externalServices.redis.host -}}
{{- end -}}
{{- end -}}

{{/*
Get the NATS server URL based on whether local deployment is enabled
*/}}
{{- define "nv-config-manager.natsServer" -}}
{{- if or .Values.externalServices.nats.local .Values.nautobotNats.enabled -}}
{{- $natsName := include "nv-config-manager.componentName" (dict "root" . "component" "nats") -}}
nats://{{ $natsName }}:4222
{{- else -}}
{{- required "externalServices.nats.server is required when nats.local=false" .Values.externalServices.nats.server -}}
{{- end -}}
{{- end -}}

{{/*
Nautobot common labels.

Accepts either the chart context (`.`) or a `dict "root" $ "component" "<name>"`
pair; the dict form lets a caller override the default `component: nautobot`
without emitting a second `app.kubernetes.io/component` key after the include
(a duplicate key is last-one-wins at `kubectl apply` but is rejected by strict
YAML parsers).
*/}}
{{- define "nv-config-manager.nautobot.labels" -}}
{{- $root := default . .root -}}
{{- $component := default "nautobot" .component -}}
{{ include "nv-config-manager.labels" $root }}
app.kubernetes.io/component: {{ $component }}
{{- end -}}

{{/* Bundled NATS common labels. The historical helper name is retained for compatibility. */}}
{{- define "nv-config-manager.nautobot-nats.labels" -}}
{{ include "nv-config-manager.labels" . }}
app.kubernetes.io/component: nats
{{- end -}}

{{/*
=============================================================================
SPIFFE/Envoy Sidecar Helpers
=============================================================================
Supports both SPIRE and Teleport as SPIFFE providers.
- SPIRE: Uses CSI driver (csi.spiffe.io) to mount workload API socket
- Teleport: Uses hostPath to access Teleport Machine ID socket

Authentication modes:
- jwt: JWT-SVID based authentication (recommended, simpler)
- mtls: X.509-SVID based mutual TLS
=============================================================================
*/}}

{{/*
Get the full SPIFFE socket path (mount path + socket file)
*/}}
{{- define "nv-config-manager.spiffe.socketPath" -}}
{{- $spiffe := .Values.spiffe | default dict -}}
{{- $socket := index $spiffe "socket" | default dict -}}
{{- $mountPath := index $socket "mountPath" | default "/spiffe-workload-api" -}}
{{- $socketFile := index $socket "socketFile" | default "spire-agent.sock" -}}
{{- printf "%s/%s" $mountPath $socketFile -}}
{{- end -}}

{{/*
Return "true" if spiffe is enabled (nil-safe). Use in conditionals.
*/}}
{{- define "nv-config-manager.spiffe.enabled" -}}
{{- $spiffe := .Values.spiffe | default dict }}
{{- if eq (index $spiffe "enabled") true }}
true
{{- end }}
{{- end -}}

{{/*
SPIFFE pod label - added alongside the annotation on every pod that opts in
to SPIFFE identity.  Used as the ClusterSPIFFEID podSelector so the selector
exactly matches the set of pods that have the spiffe.io/spiffe-id annotation,
eliminating render failures for pods like CNPG clusters that share the
namespace but are not nv-config-manager workloads.
Only emitted for the SPIRE provider; Teleport uses join-token registration.
*/}}
{{- define "nv-config-manager.spiffe.podLabels" -}}
{{- if include "nv-config-manager.spiffe.enabled" . }}
{{- $provider := index (.Values.spiffe | default dict) "provider" | default "spire" }}
{{- if eq $provider "spire" }}
spiffe.nv-config-manager.io/inject: "true"
{{- end }}
{{- end }}
{{- end -}}

{{/*
SPIFFE pod annotations for workload registration
- For SPIRE: Uses spiffe.io annotations for spire-controller-manager
- For Teleport: No annotations needed (uses join token based registration)
Pass app (pod's app label value); defaults to "nv-config-manager".
*/}}
{{- define "nv-config-manager.spiffe.annotations" -}}
{{- if include "nv-config-manager.spiffe.enabled" .root }}
{{- $spiffe := .root.Values.spiffe | default dict }}
{{- $provider := index $spiffe "provider" | default "spire" }}
{{- $global := .root.Values.global | default dict }}
{{- $app := .app | default "nv-config-manager" }}
{{- if eq $provider "spire" }}
spiffe.io/spiffe-id: "spiffe://{{ index $spiffe "trustDomain" }}/ns/{{ index $global "namespace" }}/sa/{{ $app }}"
{{- else if eq $provider "teleport" }}
teleport.dev/workload-identity: "true"
{{- end }}
{{- end }}
{{- end -}}

{{/*
SPIFFE volume mounts for main container (if app needs direct SPIFFE access)
*/}}
{{- define "nv-config-manager.spiffe.volumeMounts" -}}
{{- if include "nv-config-manager.spiffe.enabled" . }}
{{- $socket := index (.Values.spiffe | default dict) "socket" | default dict }}
- name: spiffe-workload-api
  mountPath: {{ index $socket "mountPath" | default "/spiffe-workload-api" }}
  readOnly: true
{{- end }}
{{- end -}}

{{/*
Auth sidecar -- renders spiffe-helper for outbound JWT-SVID fetching.
API pods that receive inbound SPIFFE calls also get the Workload API socket
mounted so py-spiffe can validate incoming JWTs.
Usage: {{ include "nv-config-manager.authSidecar" (dict "root" . "serviceName" "render-service" "allowedGroups" (list "group1")) | nindent 6 }}
*/}}
{{- define "nv-config-manager.authSidecar" -}}
{{- $useExternalJwt := .root.Values.gateway.auth.jwt.enabled }}
{{- $spiffe := .root.Values.spiffe | default dict }}
{{- $useSpiffe := include "nv-config-manager.spiffe.enabled" .root }}
{{- $useSso := .root.Values.oidc.enabled }}
{{- $authMode := index $spiffe "authMode" | default "jwt" }}
{{- $spiffeHelper := index $spiffe "helper" | default dict }}
{{- $spiffeHelperImage := index $spiffeHelper "image" | default dict }}
{{- $spiffeSocket := index $spiffe "socket" | default dict }}
{{- $spiffeEnvoy := index $spiffe "envoy" | default dict }}
{{- $spiffeEnvoyImage := index $spiffeEnvoy "image" | default dict }}
{{- if or $useExternalJwt $useSso (and $useSpiffe (eq $authMode "jwt")) }}
{{- /* Use unified sidecar for external JWT or SPIFFE JWT mode */ -}}
{{- if and $useSpiffe (eq $authMode "jwt") }}
# SPIFFE Helper -- fetches JWT-SVIDs for outbound service-to-service calls
- name: spiffe-helper
  image: {{ index $spiffeHelperImage "repository" | default "ghcr.io/spiffe/spiffe-helper" }}:{{ index $spiffeHelperImage "tag" | default "0.12.3" }}
  imagePullPolicy: {{ index $spiffeHelperImage "pullPolicy" | default "IfNotPresent" }}
  args:
    - -config
    - /etc/spiffe-helper/helper.conf
  env:
    - name: SPIFFE_ENDPOINT_SOCKET
      value: "unix://{{ include "nv-config-manager.spiffe.socketPath" .root }}"
  resources:
    {{- if index $spiffeHelper "resources" }}
    {{- toYaml (index $spiffeHelper "resources") | nindent 4 }}
    {{- else }}
    requests:
      cpu: 10m
      memory: 32Mi
    limits:
      cpu: 100m
      memory: 64Mi
    {{- end }}
  volumeMounts:
    - name: spiffe-workload-api
      mountPath: {{ index $spiffeSocket "mountPath" | default "/spiffe-workload-api" }}
      readOnly: true
    - name: spiffe-helper-config
      mountPath: /etc/spiffe-helper
      readOnly: true
    - name: spiffe-jwt-svid
      mountPath: /var/run/secrets/spiffe
  securityContext:
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    runAsNonRoot: true
    runAsUser: 1000
    capabilities:
      drop:
        - ALL
{{- end }}
{{- end }}
{{- end -}}

{{/*
Auth sidecar volumes -- SPIFFE Workload API socket, helper config, JWT emptyDir.
No Envoy config volume needed (JWT validation is in-app).
Usage: {{ include "nv-config-manager.authSidecar.volumes" (dict "root" .) | nindent 6 }}
*/}}
{{- define "nv-config-manager.authSidecar.volumes" -}}
{{- $spiffe := .root.Values.spiffe | default dict }}
{{- $useSpiffe := include "nv-config-manager.spiffe.enabled" .root }}
{{- $authMode := index $spiffe "authMode" | default "jwt" }}
{{- if and $useSpiffe (eq $authMode "jwt") }}
{{- $provider := index $spiffe "provider" | default "spire" }}
{{- $spiffeMock := index $spiffe "mock" | default dict }}
{{- $spiffeSpire := index $spiffe "spire" | default dict }}
{{- $spiffeSocket := index $spiffe "socket" | default dict }}
- name: spiffe-workload-api
{{- if index $spiffeMock "enabled" }}
  emptyDir: {}
{{- else if eq $provider "spire" }}
  csi:
    driver: {{ index $spiffeSpire "csiDriver" | default "csi.spiffe.io" | quote }}
    readOnly: true
{{- else if eq $provider "teleport" }}
  hostPath:
    path: {{ index $spiffeSocket "hostPath" | default "/var/run/teleport" }}
    type: Directory
{{- end }}
- name: spiffe-helper-config
  configMap:
    name: spiffe-helper-config
- name: spiffe-jwt-svid
  emptyDir:
    medium: Memory
    sizeLimit: 1Mi
{{- end }}
{{- end -}}

{{/*
Auth sidecar inbound port (for Service targetPort, Envoy config). Default 8443.
Nil-safe when .Values.spiffe or .Values.spiffe.envoy is missing.
Usage: {{ include "nv-config-manager.authSidecar.inboundPort" . }}
*/}}
{{- define "nv-config-manager.authSidecar.inboundPort" -}}
9000
{{- end -}}

{{/*
SPIFFE client sidecar -- spiffe-helper only (no envoy).
Used by caller pods (consumers, workers, refresh jobs) that need to present
JWT-SVIDs when calling API services but don't receive inbound requests.
Pass "native" true to render it as a native sidecar (an initContainer with
restartPolicy: Always) so Jobs can still complete.
Usage: {{- include "nv-config-manager.spiffeClientSidecar" (dict "root" .) | nindent 8 }}
*/}}
{{- define "nv-config-manager.spiffeClientSidecar" -}}
{{- $spiffe := .root.Values.spiffe | default dict }}
{{- if and (index $spiffe "enabled") (eq (index $spiffe "authMode" | default "jwt") "jwt") }}
- name: spiffe-helper
  image: {{ (index $spiffe "helper" | default dict).image.repository | default "ghcr.io/spiffe/spiffe-helper" }}:{{ (index $spiffe "helper" | default dict).image.tag | default "0.12.3" }}
  imagePullPolicy: {{ (index $spiffe "helper" | default dict).image.pullPolicy | default "IfNotPresent" }}
  {{- if .native }}
  restartPolicy: Always
  {{- end }}
  args:
    - -config
    - /etc/spiffe-helper/helper.conf
  resources:
    requests:
      cpu: 10m
      memory: 32Mi
    limits:
      cpu: 100m
      memory: 64Mi
  volumeMounts:
    - name: spiffe-workload-api
      mountPath: {{ (index $spiffe "socket" | default dict).mountPath | default "/spiffe-workload-api" }}
      readOnly: true
    - name: spiffe-helper-config
      mountPath: /etc/spiffe-helper
      readOnly: true
    - name: spiffe-jwt-svid
      mountPath: /var/run/secrets/spiffe
  securityContext:
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    runAsNonRoot: true
    runAsUser: 1000
    capabilities:
      drop:
        - ALL
{{- end }}
{{- end -}}

{{/*
SPIFFE client volumes -- socket + helper config + JWT emptyDir.
Used alongside spiffeClientSidecar for caller pods that don't need envoy.
Usage: {{- include "nv-config-manager.spiffeClientVolumes" (dict "root" .) | nindent 6 }}
*/}}
{{- define "nv-config-manager.spiffeClientVolumes" -}}
{{- $spiffe := .root.Values.spiffe | default dict }}
{{- if and (index $spiffe "enabled") (eq (index $spiffe "authMode" | default "jwt") "jwt") }}
{{- $provider := index $spiffe "provider" | default "spire" }}
- name: spiffe-workload-api
{{- if eq $provider "spire" }}
  csi:
    driver: {{ index (index $spiffe "spire" | default dict) "csiDriver" | default "csi.spiffe.io" | quote }}
    readOnly: true
{{- else if eq $provider "teleport" }}
  hostPath:
    path: {{ index (index $spiffe "socket" | default dict) "hostPath" | default "/var/run/teleport" }}
    type: Directory
{{- end }}
- name: spiffe-helper-config
  configMap:
    name: spiffe-helper-config
- name: spiffe-jwt-svid
  emptyDir:
    medium: Memory
    sizeLimit: 1Mi
{{- end }}
{{- end -}}

{{/*
Volume mounts for the app container to read SPIFFE JWT-SVIDs (outbound)
and access the Workload API socket (inbound validation via py-spiffe).
Usage: {{- include "nv-config-manager.authVolumeMounts" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.authVolumeMounts" -}}
{{- if and .Values.spiffe.enabled (eq (.Values.spiffe.authMode | default "jwt") "jwt") }}
- name: spiffe-jwt-svid
  mountPath: /var/run/secrets/spiffe
  readOnly: true
- name: spiffe-workload-api
  mountPath: {{ .Values.spiffe.socket.mountPath | default "/spiffe-workload-api" }}
  readOnly: true
{{- end }}
{{- end -}}

{{/*
Return "true" or "false" for the AUTH_REQUIRED env var.
Auth is required when any auth layer (JWT, OIDC, SPIFFE) is enabled.
When no auth layer is configured, services should allow unauthenticated access.
Usage: value: {{ include "nv-config-manager.authRequired" . | quote }}
*/}}
{{- define "nv-config-manager.authRequired" -}}
{{- if or .Values.gateway.auth.jwt.enabled (include "nv-config-manager.spiffe.enabled" .) .Values.oidc.enabled -}}
true
{{- else -}}
false
{{- end -}}
{{- end -}}

{{/*
Return "true" or "false" for [auth] accept_request_headers.
An explicit auth.acceptRequestHeaders wins; otherwise headers stop being
trusted only when SPIFFE JWT-SVIDs are enabled. Internal callers have no other
credential: with OIDC alone or spiffe.authMode mtls they still send the
identity headers.
Usage: accept_request_headers = {{ include "nv-config-manager.acceptRequestHeaders" . }}
*/}}
{{- define "nv-config-manager.acceptRequestHeaders" -}}
{{- $configured := (.Values.auth | default dict).acceptRequestHeaders -}}
{{- $spiffe := .Values.spiffe | default dict -}}
{{- if kindIs "bool" $configured -}}
{{ $configured }}
{{- else if and (eq (index $spiffe "enabled") true) (eq (index $spiffe "authMode" | default "jwt") "jwt") -}}
false
{{- else -}}
true
{{- end -}}
{{- end -}}

{{/*
Auth INI sections for nv-config-manager.ini (replaces env-var–based auth config).
Generates [auth], [auth.jwt.*], and [auth.spiffe] sections.
Usage: {{ include "nv-config-manager.authIniSections" . }}
*/}}
{{- define "nv-config-manager.authIniSections" -}}
# -----------------------------------------------------------------
# Authentication Configuration
# -----------------------------------------------------------------
[auth]
required = {{ include "nv-config-manager.authRequired" . }}
accept_request_headers = {{ include "nv-config-manager.acceptRequestHeaders" . }}
{{- if .Values.oidc.enabled }}
cookie_name = {{ .Values.oidc.cookieName | default "NVConfigManagerAccessToken" }}
{{- end }}
{{- if .Values.oidc.enabled }}

[auth.jwt.oidc]
issuer = {{ .Values.oidc.issuerUrl }}
audiences = {{ (concat (list (.Values.oidc.clientId | default "account")) (.Values.oidc.audiences | default list)) | join "," }}
{{- if .Values.oidc.jwksUri }}
jwks_uri = {{ .Values.oidc.jwksUri }}
{{- else if .Values.oidc.internalIssuerUrl }}
jwks_uri = {{ printf "%s/protocol/openid-connect/certs" (trimSuffix "/" .Values.oidc.internalIssuerUrl) }}
{{- end }}
{{- if .Values.oidc.groupsClaim }}
claim_groups = {{ .Values.oidc.groupsClaim }}
{{- end }}
{{- end }}
{{- range .Values.gateway.auth.jwt.providers }}

[auth.jwt.{{ .name }}]
issuer = {{ .issuer }}
audiences = {{ .audiences | join "," }}
{{- if .jwksUri }}
jwks_uri = {{ .jwksUri }}
{{- end }}
{{- if .claimMappings }}
{{- if .claimMappings.email }}
claim_email = {{ .claimMappings.email }}
{{- end }}
{{- if .claimMappings.user }}
claim_user = {{ .claimMappings.user }}
{{- end }}
{{- if .claimMappings.groups }}
claim_groups = {{ .claimMappings.groups }}
{{- end }}
{{- end }}
{{- end }}
{{- if and (index (.Values.spiffe | default dict) "enabled") (eq (index (.Values.spiffe | default dict) "authMode" | default "jwt") "jwt") }}

[auth.spiffe]
jwks_uri = {{ .Values.spiffe.jwksUri | default "/var/run/secrets/spiffe/bundle.json" }}
audiences = spiffe://{{ .Values.spiffe.trustDomain }}
jwt_svid_path = /var/run/secrets/spiffe/jwt-svid

{{- if .Values.spiffe.rbac.groupPrefixes }}
[auth.spiffe.groups]
{{- range $prefix, $group := .Values.spiffe.rbac.groupPrefixes }}
{{ $prefix }} = {{ $group }}
{{- end }}
{{- end }}
{{- end }}
{{- end -}}

{{/*
Checksum annotation for the auth INI content.
Add to pod template annotations so pods restart when auth config changes.
Usage: {{ include "nv-config-manager.authIniChecksum" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.authIniChecksum" -}}
checksum/auth-ini: {{ include "nv-config-manager.authIniSections" . | sha256sum }}
{{- end -}}

{{/*
Opt out of AWS CloudWatch Application Signals / OTel operator auto-instrumentation.
Config Manager instruments its services with the OTel SDK directly, so the
platform auto-injector must not inject its own env vars: on the Go Temporal
server the injected http/protobuf vars prevent startup, and on the Python
services they collide with the SDK's OTLP export. Apply to any pod that sets up
manual OTel export (guard with `if .Values.observability.enabled`).
Usage: {{ include "nv-config-manager.otelOptOutAnnotations" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.otelOptOutAnnotations" -}}
instrumentation.opentelemetry.io/inject-java: "false"
instrumentation.opentelemetry.io/inject-python: "false"
instrumentation.opentelemetry.io/inject-dotnet: "false"
instrumentation.opentelemetry.io/inject-nodejs: "false"
cloudwatch.aws.amazon.com/auto-annotate-java: "false"
cloudwatch.aws.amazon.com/auto-annotate-python: "false"
cloudwatch.aws.amazon.com/auto-annotate-dotnet: "false"
cloudwatch.aws.amazon.com/auto-annotate-nodejs: "false"
{{- end -}}

{{/*
Generate a JSON array of JWT provider configs for the Nautobot
nv_config_manager_auth.jwt_authentication module.  Includes:
  - OIDC provider (user_provider: true) for browser users
  - gateway.auth.jwt.providers for service-to-service issuers
Usage: {{ include "nv-config-manager.nautobot.jwtProviders" . }}
*/}}
{{- define "nv-config-manager.nautobot.jwtProviders" -}}
{{- $providers := list }}
{{- /* OIDC provider (browser users) -- creates individual Django users */ -}}
{{- if .Values.oidc.enabled }}
{{- $oidcAudiences := concat (list (.Values.oidc.clientId | default "account")) (.Values.oidc.audiences | default list) }}
{{- $oidc := dict "name" "oidc" "issuer" .Values.oidc.issuerUrl "audiences" $oidcAudiences "user_provider" true }}
{{- if .Values.oidc.jwksUri }}
{{- $oidc = merge $oidc (dict "jwks_uri" .Values.oidc.jwksUri) }}
{{- else if .Values.oidc.internalIssuerUrl }}
{{- $oidc = merge $oidc (dict "jwks_uri" (printf "%s/protocol/openid-connect/certs" (trimSuffix "/" .Values.oidc.internalIssuerUrl))) }}
{{- end }}
{{- if .Values.oidc.groupsClaim }}
{{- $oidc = merge $oidc (dict "claim_groups" .Values.oidc.groupsClaim) }}
{{- end }}
{{- $providers = append $providers $oidc }}
{{- end }}
{{- /* Service JWT providers */ -}}
{{- range .Values.gateway.auth.jwt.providers }}
{{- $p := dict "name" .name "issuer" .issuer "audiences" .audiences }}
{{- if .jwksUri }}
{{- $p = merge $p (dict "jwks_uri" .jwksUri) }}
{{- end }}
{{- if .claimMappings }}
{{- if .claimMappings.email }}
{{- $p = merge $p (dict "claim_email" .claimMappings.email) }}
{{- end }}
{{- if .claimMappings.user }}
{{- $p = merge $p (dict "claim_user" .claimMappings.user) }}
{{- end }}
{{- if .claimMappings.groups }}
{{- $p = merge $p (dict "claim_groups" .claimMappings.groups) }}
{{- end }}
{{- end }}
{{- $providers = append $providers $p }}
{{- end }}
{{- $providers | toJson }}
{{- end -}}

{{/*
=============================================================================
Wait-For Init Container Helpers
=============================================================================
Init containers that wait for dependent services to be ready before
allowing the main containers to start.

Always give each connection attempt a timeout (nc -w, wget -T). Without one, an
attempt to an address that drops packets, such as a pod that has just stopped,
blocks for the kernel's TCP connect timeout (about 2 minutes) before the loop
retries.
=============================================================================
*/}}

{{/*
Wait-for-Nautobot init container
Waits for Nautobot service to be available via HTTP health check.
Usage: {{ include "nv-config-manager.waitForNautobot" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.waitForNautobot" -}}
- name: wait-for-nautobot
  image: "{{ .Values.global.images.busybox.repository }}:{{ .Values.global.images.busybox.tag }}"
  imagePullPolicy: {{ .Values.global.imagePullPolicy | default "IfNotPresent" }}
  command:
    - sh
    - -c
    - |
      {{- if .Values.externalServices.nautobot.local }}
      NAUTOBOT_HOST="{{ include "nv-config-manager.componentName" (dict "root" . "component" "nautobot") }}"
      NAUTOBOT_PORT="80"
      NAUTOBOT_SCHEME="http"
      {{- else }}
      # Extract host and port from server URL
      NAUTOBOT_URL="{{ tpl .Values.externalServices.nautobot.server . }}"
      NAUTOBOT_SCHEME=$(echo "$NAUTOBOT_URL" | sed -n 's|^\(https\?\)://.*|\1|p')
      NAUTOBOT_SCHEME=${NAUTOBOT_SCHEME:-http}
      # Remove protocol prefix
      NAUTOBOT_HOST=$(echo "$NAUTOBOT_URL" | sed -e 's|^https\?://||' -e 's|/.*||' -e 's|:.*||')
      # Extract port if present, default to 443 for https, 80 for http
      if echo "$NAUTOBOT_URL" | grep -q 'https://'; then
        NAUTOBOT_PORT=$(echo "$NAUTOBOT_URL" | sed -n 's|.*:\([0-9]*\).*|\1|p')
        NAUTOBOT_PORT=${NAUTOBOT_PORT:-443}
      else
        NAUTOBOT_PORT=$(echo "$NAUTOBOT_URL" | sed -n 's|.*:\([0-9]*\).*|\1|p')
        NAUTOBOT_PORT=${NAUTOBOT_PORT:-80}
      fi
      {{- end }}
      NAUTOBOT_HEALTH_URL="${NAUTOBOT_SCHEME}://${NAUTOBOT_HOST}:${NAUTOBOT_PORT}/health"
      echo "Waiting for Nautobot at ${NAUTOBOT_HEALTH_URL}..."
      until wget -q -T 10 -O- "$NAUTOBOT_HEALTH_URL" >/dev/null 2>&1; do
        echo "Nautobot not ready, waiting..."
        sleep 5
      done
      echo "Nautobot is ready!"
  securityContext:
    allowPrivilegeEscalation: false
    runAsNonRoot: true
    runAsUser: 65534
    capabilities:
      drop:
        - ALL
  resources:
    requests:
      cpu: 10m
      memory: 16Mi
    limits:
      cpu: 50m
      memory: 32Mi
{{- end -}}

{{/*
Wait-for-Redis init container
Waits for Redis service to be available via TCP check.
Usage: {{ include "nv-config-manager.waitForRedis" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.waitForRedis" -}}
- name: wait-for-redis
  image: "{{ .Values.global.images.busybox.repository }}:{{ .Values.global.images.busybox.tag }}"
  imagePullPolicy: {{ .Values.global.imagePullPolicy | default "IfNotPresent" }}
  command:
    - sh
    - -c
    - |
      {{- if .Values.externalServices.redis.local }}
      REDIS_HOST="{{ include "nv-config-manager.redisHost" . }}"
      REDIS_PORT="{{ .Values.externalServices.redis.port }}"
      {{- else }}
      REDIS_HOST="{{ .Values.externalServices.redis.host }}"
      REDIS_PORT="{{ .Values.externalServices.redis.port }}"
      {{- end }}
      echo "Waiting for Redis at ${REDIS_HOST}:${REDIS_PORT}..."
      until nc -z -w 5 "$REDIS_HOST" "$REDIS_PORT"; do
        echo "Redis not ready, waiting..."
        sleep 2
      done
      echo "Redis is ready!"
  securityContext:
    allowPrivilegeEscalation: false
    runAsNonRoot: true
    runAsUser: 65534
    capabilities:
      drop:
        - ALL
  resources:
    requests:
      cpu: 10m
      memory: 16Mi
    limits:
      cpu: 50m
      memory: 32Mi
{{- end -}}

{{/*
Wait-for-SPIFFE-JWT init container
Blocks until spiffe-helper has written the JWT-SVID. Must follow a native
spiffeClientSidecar; without a token, internal clients fall back to
X-Auth-Request-* headers, which services with allowed_groups reject.
Usage: {{- include "nv-config-manager.waitForSpiffeJwt" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.waitForSpiffeJwt" -}}
{{- $spiffe := .Values.spiffe | default dict }}
{{- if and (index $spiffe "enabled") (eq (index $spiffe "authMode" | default "jwt") "jwt") }}
- name: wait-for-spiffe-jwt
  image: "{{ .Values.global.images.busybox.repository }}:{{ .Values.global.images.busybox.tag }}"
  imagePullPolicy: {{ .Values.global.imagePullPolicy | default "IfNotPresent" }}
  command:
    - sh
    - -c
    - |
      echo "Waiting for JWT-SVID at /var/run/secrets/spiffe/jwt-svid..."
      for i in $(seq 1 90); do
        if [ -s /var/run/secrets/spiffe/jwt-svid ]; then
          echo "JWT-SVID is ready!"
          exit 0
        fi
        sleep 2
      done
      echo "Timed out waiting for JWT-SVID" >&2
      exit 1
  securityContext:
    allowPrivilegeEscalation: false
    runAsNonRoot: true
    runAsUser: 65534
    capabilities:
      drop:
        - ALL
  resources:
    requests:
      cpu: 10m
      memory: 16Mi
    limits:
      cpu: 50m
      memory: 32Mi
  volumeMounts:
    - name: spiffe-jwt-svid
      mountPath: /var/run/secrets/spiffe
      readOnly: true
{{- end }}
{{- end -}}

{{/*
Wait-for-NATS init container
Waits for NATS service to be available via health check endpoint.
Usage: {{ include "nv-config-manager.waitForNats" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.waitForNats" -}}
{{- $natsName := include "nv-config-manager.componentName" (dict "root" . "component" "nats") -}}
- name: wait-for-nats
  image: "{{ .Values.global.images.busybox.repository }}:{{ .Values.global.images.busybox.tag }}"
  imagePullPolicy: {{ .Values.global.imagePullPolicy | default "IfNotPresent" }}
  command:
    - sh
    - -c
    - |
      {{- if or .Values.externalServices.nats.local .Values.nautobot.enabled }}
      NATS_HOST="{{ $natsName }}"
      NATS_MONITOR_PORT="8222"
      {{- else }}
      # Extract host and port from NATS server URL (supports nats://, wss://, ws://)
      NATS_URL="{{ .Values.externalServices.nats.server }}"
      # Detect protocol for default port and health check scheme
      if echo "$NATS_URL" | grep -q '^wss://'; then
        DEFAULT_PORT="443"
        HEALTH_SCHEME="https"
      elif echo "$NATS_URL" | grep -q '^ws://'; then
        DEFAULT_PORT="80"
        HEALTH_SCHEME="http"
      else
        DEFAULT_PORT="8222"
        HEALTH_SCHEME="http"
      fi
      # Remove protocol prefix and extract host (strip path and port)
      NATS_HOST=$(echo "$NATS_URL" | sed -e 's|^[a-z]*://||' -e 's|/.*||' -e 's|:.*||')
      # Extract port if specified in URL, otherwise use default
      NATS_PORT=$(echo "$NATS_URL" | sed -e 's|^[a-z]*://||' -e 's|/.*||' | grep -o ':[0-9]*' | tr -d ':')
      NATS_MONITOR_PORT="${NATS_PORT:-$DEFAULT_PORT}"
      {{- end }}
      echo "Waiting for NATS at ${NATS_HOST}:${NATS_MONITOR_PORT}..."
      until wget -q -T 10 -O- "${HEALTH_SCHEME:-http}://${NATS_HOST}:${NATS_MONITOR_PORT}/healthz" 2>/dev/null | grep -q "ok"; do
        echo "NATS not ready, waiting..."
        sleep 2
      done
      echo "NATS is ready!"
  securityContext:
    allowPrivilegeEscalation: false
    runAsNonRoot: true
    runAsUser: 65534
    capabilities:
      drop:
        - ALL
  resources:
    requests:
      cpu: 10m
      memory: 16Mi
    limits:
      cpu: 50m
      memory: 32Mi
{{- end -}}

{{/*
Resources for the init containers that run the Temporal CLI.
The default repeats temporal.bootstrap.resources in values.yaml. It covers
helm upgrade --reuse-values from an older chart, whose stored values have no
temporal.bootstrap map; keep both in sync.
Usage: {{ include "nv-config-manager.temporalBootstrapResources" . | nindent 10 }}
*/}}
{{- define "nv-config-manager.temporalBootstrapResources" -}}
{{- $default := dict "requests" (dict "cpu" "50m" "memory" "256Mi") "limits" (dict "cpu" "50m" "memory" "256Mi") -}}
{{- toYaml (dig "bootstrap" "resources" $default .Values.temporal) -}}
{{- end -}}

{{/*
Wait-for-Temporal-namespace init container
Polls the Temporal frontend until the configured namespace is registered.
This must run after the nv-config-manager-worker "temporal-setup" init container has
created the namespace; use it in deployments that depend on the namespace
existing (e.g. the scheduler).
Usage: {{ include "nv-config-manager.waitForTemporalNamespace" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.waitForTemporalNamespace" -}}
{{- $temporalName := include "nv-config-manager.componentName" (dict "root" . "component" "temporal") -}}
- name: wait-for-temporal-namespace
  image: "{{ include "nv-config-manager.image" (dict "root" . "image" .Values.global.images.temporalBootstrap) }}"
  imagePullPolicy: {{ .Values.global.images.temporalBootstrap.pullPolicy }}
  command: ["/usr/local/bin/temporal-bootstrap", "wait-namespace"]
  env:
  - name: TEMPORAL_ADDR
    value: "{{ $temporalName }}-frontend-service.{{ .Values.global.namespace }}.svc.cluster.local:{{ .Values.temporal.services.frontend.port }}"
  - name: TEMPORAL_NAMESPACE
    value: {{ .Values.temporal.client.namespace | default "default" | quote }}
  resources:
    {{- include "nv-config-manager.temporalBootstrapResources" . | nindent 4 }}
  {{- include "nv-config-manager.containerSecurityContext" . | nindent 2 }}
{{- end -}}

{{/*
=============================================================================
Vault/ESO Secret Path Helpers
=============================================================================
*/}}

{{/*
Get the Vault secret path from secrets.vault.paths configuration
Usage: {{ include "nv-config-manager.vault.secretPath" (dict "root" . "secret" "nautobot") }}

Each secret must have an explicit path configured in values.
*/}}
{{- define "nv-config-manager.vault.secretPath" -}}
{{- if hasKey .root.Values.secrets.vault.paths .secret -}}
{{- $secretConfig := index .root.Values.secrets.vault.paths .secret -}}
{{- required (printf "secrets.vault.paths.%s.path is required" .secret) $secretConfig.path -}}
{{- else -}}
{{- fail (printf "Secret '%s' not found in secrets.vault.paths" .secret) -}}
{{- end -}}
{{- end -}}

{{/*
Keep optional Vault read-only token failures separate from the DCIM token.
Kubernetes-only installs retain the installer's existing combined secret.
*/}}
{{- define "nv-config-manager.nautobotReadOnlyTokenSecretName" -}}
{{- $tokenSecretName := .Values.dcim.tokenSecret.name | default "nautobot-token" -}}
{{- if eq .Values.secrets.method "kubernetes" -}}
{{- $tokenSecretName -}}
{{- else -}}
{{- $readerName := printf "%s-read-only" ($tokenSecretName | trunc 53 | trimSuffix "-") -}}
{{- if eq $readerName $tokenSecretName -}}
{{- printf "%s-ro-%s" ($tokenSecretName | trunc 51 | trimSuffix "-") ($tokenSecretName | sha256sum | trunc 8) -}}
{{- else -}}
{{- $readerName -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Get a key name from secrets.vault.paths configuration
Usage: {{ include "nv-config-manager.vault.keyName" (dict "root" . "secret" "nautobot" "key" "token") }}
*/}}
{{- define "nv-config-manager.vault.keyName" -}}
{{- $defaultKey := .key -}}
{{- if hasKey .root.Values.secrets.vault.paths .secret -}}
{{- $secretConfig := index .root.Values.secrets.vault.paths .secret -}}
{{- if and (hasKey $secretConfig "keys") (hasKey $secretConfig.keys .key) -}}
{{- index $secretConfig.keys .key -}}
{{- else -}}
{{- $defaultKey -}}
{{- end -}}
{{- else -}}
{{- $defaultKey -}}
{{- end -}}
{{- end -}}

{{/*
Get a configured Vault key name for optional fields. Unlike vault.keyName, this
does not fall back to the logical key name when the field is absent or empty.
*/}}
{{- define "nv-config-manager.vault.configuredKeyName" -}}
{{- if hasKey .root.Values.secrets.vault.paths .secret -}}
{{- $secretConfig := index .root.Values.secrets.vault.paths .secret -}}
{{- if and (hasKey $secretConfig "keys") (hasKey $secretConfig.keys .key) (index $secretConfig.keys .key) -}}
{{- index $secretConfig.keys .key -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
=============================================================================
Template Plugins Init Container Helper
=============================================================================
Installs template plugins from a PVC or plugin source images into a target
directory for discovery by the render service via Python entry points.
=============================================================================
*/}}

{{/*
Copy template plugin source images into the shared staging directory.
Usage: {{ include "nv-config-manager.copyTemplatePluginImages" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.copyTemplatePluginImages" -}}
{{- if and .Values.renderService.templatePlugins.enabled .Values.renderService.templatePlugins.images }}
{{- $mountPath := .Values.renderService.templatePlugins.mountPath -}}
{{- range .Values.renderService.templatePlugins.images }}
{{- $name := .name | lower | replace "_" "-" | trunc 45 | trimSuffix "-" }}
- name: copy-template-plugin-{{ $name }}
  resources:
    {{- include "nv-config-manager.globalResources" (dict "root" $ "key" "initContainerResources") | nindent 4 }}
  image: {{ required "renderService.templatePlugins.images[].image is required" .image }}
  imagePullPolicy: {{ .pullPolicy | default "IfNotPresent" }}
  command: ["/bin/sh", "-c"]
  args:
  - |
    set -e
    target="{{ $mountPath }}/{{ $name }}"
    mkdir -p "$target"
    if [ -d /plugin-wheels ]; then
      mkdir -p "$target/wheels"
      cp -R /plugin-wheels/. "$target/wheels/"
    fi
    if [ -d /plugin-source ]; then
      mkdir -p "$target/source"
      cp -R /plugin-source/. "$target/source/"
    fi
  volumeMounts:
  - name: template-plugins-source
    mountPath: {{ $mountPath }}
{{- end }}
{{- end }}
{{- end -}}

{{/*
Install template plugins init container
Uses a Python image with pip to install plugin wheels or source.
Usage: {{ include "nv-config-manager.installTemplatePlugins" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.installTemplatePlugins" -}}
{{- if .Values.renderService.templatePlugins.enabled }}
- name: install-template-plugins
  resources:
    {{- include "nv-config-manager.globalResources" (dict "root" $ "key" "initContainerResources") | nindent 4 }}
  image: {{ .Values.renderService.templatePlugins.installerImage | default "python:3.13-alpine" }}
  imagePullPolicy: IfNotPresent
  command: ["/bin/sh", "-c"]
  args:
  - |
    set -e
    echo "Installing template plugins from {{ .Values.renderService.templatePlugins.mountPath }}..."
{{ .Files.Get "files/python-tooling.sh" | indent 4 }}
    for plugin_dir in {{ .Values.renderService.templatePlugins.mountPath }}/*; do
      if [ ! -d "$plugin_dir" ]; then
        continue
      fi
      if ls "$plugin_dir"/wheels/*.whl >/dev/null 2>&1; then
        echo "Installing offline plugin wheel(s): $plugin_dir/wheels"
        pip install --no-index --target=/opt/plugins --no-deps "$plugin_dir"/wheels/*.whl
      elif ls "$plugin_dir"/dist/*.whl >/dev/null 2>&1; then
        echo "Installing offline plugin wheel(s): $plugin_dir/dist"
        pip install --no-index --target=/opt/plugins --no-deps "$plugin_dir"/dist/*.whl
      elif [ -f "$plugin_dir/source/pyproject.toml" ]; then
        nvcm_bootstrap_pip
        echo "Installing build dependencies..."
        pip install --quiet hatchling
        echo "Installing plugin source: $plugin_dir/source"
        pip install --target=/opt/plugins --no-deps "$plugin_dir/source"
      elif [ -f "$plugin_dir/pyproject.toml" ]; then
        nvcm_bootstrap_pip
        echo "Installing build dependencies..."
        pip install --quiet hatchling
        echo "Installing plugin source: $plugin_dir"
        pip install --target=/opt/plugins --no-deps "$plugin_dir"
      fi
    done
    echo "Template plugins installation complete"
    ls -la /opt/plugins/ 2>/dev/null || echo "No plugins installed"
  volumeMounts:
  - name: template-plugins-source
    mountPath: {{ .Values.renderService.templatePlugins.mountPath }}
    readOnly: true
  - name: template-plugins-installed
    mountPath: /opt/plugins
{{- end }}
{{- end -}}

{{/*
Template plugin source and install volumes.
Usage: {{ include "nv-config-manager.templatePluginVolumes" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.templatePluginVolumes" -}}
{{- if .Values.renderService.templatePlugins.enabled }}
- name: template-plugins-source
  {{- if .Values.renderService.templatePlugins.images }}
  emptyDir: {}
  {{- else }}
  persistentVolumeClaim:
    claimName: {{ .Values.renderService.templatePlugins.pvcName }}
  {{- end }}
- name: template-plugins-installed
  emptyDir: {}
{{- end }}
{{- end -}}

{{/*
=============================================================================
DCIM Provider Package Helpers
=============================================================================
External DCIM providers are installed into an isolated shared volume. The
provider image is the complete offline artifact: all provider and dependency
wheels must be present under /plugin-wheels.
=============================================================================
*/}}

{{- define "nv-config-manager.copyDCIMProviderImages" -}}
{{- if .Values.dcim.providerPackages.enabled -}}
{{- if not .Values.dcim.providerPackages.images -}}
{{- fail "dcim.providerPackages.images is required when dcim.providerPackages.enabled is true" -}}
{{- end -}}
{{- range .Values.dcim.providerPackages.images }}
{{- $name := required "dcim.providerPackages.images[].name is required" .name | lower | replace "_" "-" | trunc 45 | trimSuffix "-" }}
- name: copy-dcim-provider-{{ $name }}
  resources:
    {{- include "nv-config-manager.globalResources" (dict "root" $ "key" "initContainerResources") | nindent 4 }}
  image: {{ required "dcim.providerPackages.images[].image is required" .image }}
  imagePullPolicy: {{ .pullPolicy | default "IfNotPresent" }}
  command: ["/bin/sh", "-c"]
  args:
  - |
    set -e
    if ! ls /plugin-wheels/*.whl >/dev/null 2>&1; then
      echo "DCIM provider image does not contain /plugin-wheels/*.whl" >&2
      exit 1
    fi
    target="/opt/dcim-provider-packages/{{ $name }}/wheels"
    mkdir -p "$target"
    cp -R /plugin-wheels/. "$target/"
  volumeMounts:
  - name: dcim-provider-packages-source
    mountPath: /opt/dcim-provider-packages
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.installDCIMProviderPackages" -}}
{{- if .Values.dcim.providerPackages.enabled }}
- name: install-dcim-provider-packages
  resources:
    {{- include "nv-config-manager.globalResources" (dict "root" $ "key" "initContainerResources") | nindent 4 }}
  image: {{ .Values.dcim.providerPackages.installerImage | default "python:3.13-bookworm" }}
  imagePullPolicy: IfNotPresent
  command: ["/bin/sh", "-c"]
  args:
  - |
    set -e
    for package_dir in /opt/dcim-provider-packages/*; do
      if [ ! -d "$package_dir/wheels" ]; then
        continue
      fi
      echo "Installing offline DCIM provider wheels from $package_dir/wheels"
      pip install --no-index --find-links="$package_dir/wheels" --target=/opt/dcim-providers "$package_dir"/wheels/*.whl
    done
    test -d /opt/dcim-providers
  volumeMounts:
  - name: dcim-provider-packages-source
    mountPath: /opt/dcim-provider-packages
    readOnly: true
  - name: dcim-provider-packages-installed
    mountPath: /opt/dcim-providers
{{- end }}
{{- end -}}

{{- define "nv-config-manager.dcimProviderPackageVolumes" -}}
{{- if .Values.dcim.providerPackages.enabled }}
- name: dcim-provider-packages-source
  emptyDir: {}
- name: dcim-provider-packages-installed
  emptyDir: {}
{{- end }}
{{- end -}}

{{- define "nv-config-manager.dcimProviderPackageVolumeMount" -}}
{{- if .Values.dcim.providerPackages.enabled }}
- name: dcim-provider-packages-installed
  mountPath: /opt/dcim-providers
  readOnly: true
{{- end }}
{{- end -}}

{{- define "nv-config-manager.dcimProviderPythonPath" -}}
{{- if .Values.dcim.providerPackages.enabled }}
- name: PYTHONPATH
  value: "/opt/dcim-providers:${PYTHONPATH:-}"
{{- end }}
{{- end -}}

{{- define "nv-config-manager.pythonPluginPath" -}}
{{- $paths := list -}}
{{- if .Values.dcim.providerPackages.enabled -}}
{{- $paths = append $paths "/opt/dcim-providers" -}}
{{- end -}}
{{- if .Values.renderService.templatePlugins.enabled -}}
{{- $paths = append $paths "/opt/plugins" -}}
{{- end -}}
{{- if $paths }}
- name: PYTHONPATH
  value: "{{ join ":" $paths }}:${PYTHONPATH:-}"
{{- end -}}
{{- end -}}

{{/*
=============================================================================
Workflow Plugin Helpers
=============================================================================
Workflow plugins are installed into an isolated shared volume for every
process that builds the workflow registry: Temporal worker, API, scheduler
host, and MCP. Each plugin image carries the plugin wheel, and any wheel the
base image lacks, under /plugin-wheels. Wheels install with --no-deps so a
plugin cannot shadow a package that ships in the service image.
=============================================================================
*/}}

{{- define "nv-config-manager.copyWorkflowPluginImages" -}}
{{- if .Values.temporal.workflowPlugins.enabled -}}
{{- if not .Values.temporal.workflowPlugins.images -}}
{{- fail "temporal.workflowPlugins.images is required when temporal.workflowPlugins.enabled is true" -}}
{{- end -}}
{{- $seen := dict }}
{{- range .Values.temporal.workflowPlugins.images }}
{{- /* Container names are limited to 63 characters, minus the 21-character "copy-workflow-plugin-" prefix. */}}
{{- $name := required "temporal.workflowPlugins.images[].name is required" .name | lower | replace "_" "-" | trunc 42 | trimSuffix "-" }}
{{- if hasKey $seen $name }}
{{- fail (printf "temporal.workflowPlugins.images[].name %q collides with another image after normalizing and truncating to 42 characters" $name) }}
{{- end }}
{{- $_ := set $seen $name true }}
- name: copy-workflow-plugin-{{ $name }}
  resources:
    {{- include "nv-config-manager.globalResources" (dict "root" $ "key" "initContainerResources") | nindent 4 }}
  image: {{ required "temporal.workflowPlugins.images[].image is required" .image }}
  imagePullPolicy: {{ .pullPolicy | default "IfNotPresent" }}
  command: ["/bin/sh", "-c"]
  args:
  - |
    set -e
    if ! ls /plugin-wheels/*.whl >/dev/null 2>&1; then
      echo "Workflow plugin image does not contain /plugin-wheels/*.whl" >&2
      exit 1
    fi
    target="/opt/workflow-plugin-packages/{{ $name }}/wheels"
    mkdir -p "$target"
    cp -R /plugin-wheels/. "$target/"
  volumeMounts:
  - name: workflow-plugins-source
    mountPath: /opt/workflow-plugin-packages
  {{- include "nv-config-manager.containerSecurityContext" $ | nindent 2 }}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.installWorkflowPlugins" -}}
{{- if .Values.temporal.workflowPlugins.enabled }}
- name: install-workflow-plugins
  resources:
    {{- include "nv-config-manager.globalResources" (dict "root" $ "key" "initContainerResources") | nindent 4 }}
  image: {{ .Values.temporal.workflowPlugins.installerImage | default "python:3.13-bookworm" }}
  imagePullPolicy: IfNotPresent
  command: ["/bin/sh", "-c"]
  args:
  - |
    set -e
    # One pip call for all wheels, because separate --target installs skip
    # a top-level directory that an earlier wheel already created, which
    # drops modules of plugins that share a namespace package.
    set --
    for wheel in /opt/workflow-plugin-packages/*/wheels/*.whl; do
      if [ -e "$wheel" ]; then
        set -- "$@" "$wheel"
      fi
    done
    if [ "$#" -eq 0 ]; then
      echo "No workflow plugin wheels found under /opt/workflow-plugin-packages" >&2
      exit 1
    fi
    echo "Installing $# offline workflow plugin wheels"
    pip install --no-index --no-deps --target=/opt/workflow-plugins "$@"
  volumeMounts:
  - name: workflow-plugins-source
    mountPath: /opt/workflow-plugin-packages
    readOnly: true
  - name: workflow-plugins-installed
    mountPath: /opt/workflow-plugins
  {{- include "nv-config-manager.containerSecurityContext" . | nindent 2 }}
# Runs in the service image so the checks see the packages the plugin must not shadow.
- name: verify-workflow-plugins
  image: {{ include "nv-config-manager.image" (dict "root" . "image" .Values.global.images.nvConfigManager) }}
  imagePullPolicy: {{ .Values.global.images.nvConfigManager.pullPolicy }}
  command: ["python", "-c"]
  {{- if .Values.dcim.providerPackages.enabled }}
  env:
  {{- include "nv-config-manager.dcimProviderPythonPath" . | nindent 2 }}
  {{- end }}
  args:
  - |
    import importlib.machinery
    import importlib.metadata as md
    import sys
    from pathlib import Path

    PLUGIN_DIR = Path("/opt/workflow-plugins")
    MODULE_SUFFIXES = sorted(
        [".py", *importlib.machinery.EXTENSION_SUFFIXES], key=len, reverse=True
    )


    def canonical(name):
        return name.lower().replace("_", "-").replace(".", "-")


    def top_level_modules(directory):
        names = set()
        for entry in directory.iterdir():
            name = entry.name
            if name == "bin" or name == "__pycache__":
                continue
            if name.endswith((".dist-info", ".data", ".egg-info")):
                continue
            if entry.is_dir():
                names.add(name)
                continue
            for suffix in MODULE_SUFFIXES:
                if name.endswith(suffix):
                    names.add(name[: -len(suffix)])
                    break
        return names


    plugin_dists = list(md.distributions(path=[str(PLUGIN_DIR)]))
    base_names = {canonical(dist.metadata["Name"]) for dist in md.distributions()}
    shadowed = {
        canonical(dist.metadata["Name"])
        for dist in plugin_dists
        if canonical(dist.metadata["Name"]) in base_names
    }
    shadowed |= top_level_modules(PLUGIN_DIR) & set(md.packages_distributions())
    shadowed = sorted(shadowed)
    if shadowed:
        sys.exit(
            "Workflow plugin wheels shadow packages in the service image: "
            + ", ".join(shadowed)
            + ". Remove them from the plugin image."
        )

    declared = [
        entry_point.name
        for dist in plugin_dists
        for entry_point in dist.entry_points
        if entry_point.group == "nv_config_manager.workflows"
    ]
    if not declared:
        sys.exit(
            "No nv_config_manager.workflows entry point found in the plugin wheels. "
            "Check that the plugin image holds the plugin wheel under /plugin-wheels."
        )

    try:
        from nv_config_manager_workflows.registration import WorkflowRegistry
    except ImportError as error:
        sys.exit(
            "The service image has no workflow plugin support. "
            f"Workflow plugins require NVCM 1.4.0 or later: {error}"
        )

    sys.path.insert(0, str(PLUGIN_DIR))
    registry = WorkflowRegistry.build()
    loaded = sorted(diagnostic.name for diagnostic in registry.plugin_diagnostics)
    missing = sorted(set(declared) - set(loaded))
    if missing:
        sys.exit(f"Workflow plugins declared but not loaded: {', '.join(missing)}")
    print("Workflow plugins verified: " + ", ".join(loaded))
  volumeMounts:
  - name: workflow-plugins-installed
    mountPath: /opt/workflow-plugins
    readOnly: true
  {{- include "nv-config-manager.dcimProviderPackageVolumeMount" . | nindent 2 }}
  {{- include "nv-config-manager.containerSecurityContext" . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "nv-config-manager.workflowPluginVolumes" -}}
{{- if .Values.temporal.workflowPlugins.enabled }}
- name: workflow-plugins-source
  emptyDir: {}
- name: workflow-plugins-installed
  emptyDir: {}
{{- end }}
{{- end -}}

{{- define "nv-config-manager.workflowPluginVolumeMount" -}}
{{- if .Values.temporal.workflowPlugins.enabled }}
- name: workflow-plugins-installed
  mountPath: /opt/workflow-plugins
  readOnly: true
{{- end }}
{{- end -}}

{{/*
PYTHONPATH for processes that load DCIM providers and workflow plugins.
Both helpers would otherwise emit a PYTHONPATH entry of their own.
*/}}
{{- define "nv-config-manager.workflowPythonPath" -}}
{{- $paths := list -}}
{{- if .Values.dcim.providerPackages.enabled -}}
{{- $paths = append $paths "/opt/dcim-providers" -}}
{{- end -}}
{{- if .Values.temporal.workflowPlugins.enabled -}}
{{- $paths = append $paths "/opt/workflow-plugins" -}}
{{- end -}}
{{- if $paths }}
- name: PYTHONPATH
  value: "{{ join ":" $paths }}:${PYTHONPATH:-}"
{{- end -}}
{{- end -}}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to this (by the DNS naming spec).
If release name contains chart name it will be used as a full name.
*/}}
{{- define "nv-config-manager.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Generate a component resource name using the fullname pattern.
Usage: {{ include "nv-config-manager.componentName" (dict "root" . "component" "ui") }}

Result depends on configuration:
- Default: <release>-<chart>-<component> (e.g., "my-release-nv-config-manager-ui")
- With fullnameOverride: <override>-<component> (e.g., "custom-ui")
- With nameOverride: <release>-<nameOverride>-<component>

*/}}
{{- define "nv-config-manager.componentName" -}}
{{- $fullname := include "nv-config-manager.fullname" .root -}}
{{- printf "%s-%s" $fullname .component | trunc 63 | trimSuffix "-" -}}
{{- end }}

{{/*
Generate a chart-owned CNPG PodMonitor name.

Short names remain readable. If the release + cluster name exceeds the DNS
label limit, reserve space for a hash of the complete identity so truncation
cannot collapse monitors for different releases or clusters onto one name.
*/}}
{{- define "nv-config-manager.cnpgPodMonitorName" -}}
{{- $fullname := include "nv-config-manager.fullname" .root -}}
{{- $name := printf "%s-cnpg-%s" $fullname .clusterName -}}
{{- if gt (len $name) 63 -}}
{{- $hash := sha256sum (printf "%s/%s" $fullname .clusterName) | trunc 10 -}}
{{- printf "%s-%s" ($name | trunc 52 | trimSuffix "-") $hash -}}
{{- else -}}
{{- $name -}}
{{- end -}}
{{- end }}

{{/*
Name of the method-matched rule on the browser HTTPRoutes. Shared so the rule
and the BackendTrafficPolicy that targets it by sectionName cannot drift apart.
*/}}
{{- define "nv-config-manager.browserSafeMethodRuleName" -}}
safe-methods
{{- end }}

{{/*
True when the browser routes should carry a separate method-matched rule for
the safe-method retry. Requires oauth2-proxy to actually be in the request
path; the rule itself is plain Gateway API, and each controller attaches its
own policy to it - a BackendTrafficPolicy on Envoy Gateway, a TrafficPolicy on
kgateway - so it is emitted for both.
*/}}
{{- define "nv-config-manager.browserSafeMethodRetryEnabled" -}}
{{- $r := .Values.gateway.retry | default dict -}}
{{- $sm := $r.safeMethods | default dict -}}
{{- if and .Values.oidc.enabled $r.enabled $sm.enabled -}}
true
{{- end -}}
{{- end }}

{{/*
Address of the Prometheus this release deploys, for KEDA's render-autoscaling
trigger -- empty unless that in-cluster Prometheus is actually what KEDA will
query.

Returns nothing when renderService.autoscaling.prometheus.serverAddress is set
(KEDA queries that endpoint instead) or when the prometheus subchart is off.
Both the ScaledObject's serverAddress and the NetworkPolicy rule that lets KEDA
reach it derive from this, so the policy cannot grant cross-namespace access to
a Prometheus KEDA never talks to.

The FQDN is required because KEDA resolves it from its own namespace, not the
release's.

The service name comes from the subchart's own helper rather than being rebuilt
here, so every input it honours -- server.fullnameOverride, nameOverride,
server.name, and its rule that drops the chart-name segment when the release
name already contains it -- moves the trigger and the NetworkPolicy with it.
Rebuilding the name locally silently missed all but the first: a wrong name is
still a non-empty address, so the required guard passes, KEDA accepts the
ScaledObject, and it just never scales.

Subchart helpers are registered globally even while the subchart is disabled,
but expect subchart scope, hence the synthesised dict. Chart.Name must be
"prometheus" because that is what upstream falls back to for nameOverride.
*/}}
{{- define "nv-config-manager.inClusterPrometheusAddress" -}}
{{- if and .Values.prometheus.enabled (not .Values.renderService.autoscaling.prometheus.serverAddress) -}}
{{- $name := include "prometheus.server.fullname" (dict "Values" .Values.prometheus "Chart" (dict "Name" "prometheus") "Release" .Release) -}}
{{- printf "http://%s.%s.svc.cluster.local:9090" $name .Release.Namespace -}}
{{- end -}}
{{- end }}

{{/*
Common secret names
*/}}
{{- define "nv-config-manager.iniSecretName" -}}
{{- include "nv-config-manager.componentName" (dict "root" . "component" "ini") -}}
{{- end }}

{{- define "nv-config-manager.mcpAuthConfigMapName" -}}
{{- include "nv-config-manager.componentName" (dict "root" . "component" "mcp-auth") -}}
{{- end }}

{{/*
Public MCP OAuth metadata ConfigMap data.
*/}}
{{- define "nv-config-manager.configmap.mcp-auth" -}}
{{- $oauth := dig "auth" "oauth" (dict) .Values.mcp -}}
{{- $enabled := .Values.oidc.enabled -}}
{{- if hasKey $oauth "enabled" -}}
{{- $enabled = $oauth.enabled -}}
{{- end -}}
mcp-auth.ini: |
  [mcp.oauth]
  enabled = {{ $enabled }}
  {{- if $enabled }}
  {{- $resourceUrl := get $oauth "resourceUrl" | default (printf "https://%s/mcp" (tpl (.Values.mcp.gateway.svcHostname | default "") .)) -}}
  {{- $resourceUrl = trimSuffix "/" (tpl $resourceUrl .) -}}
  {{- $forwardResourceParameter := true -}}
  {{- if hasKey $oauth "forwardResourceParameter" -}}
  {{- $forwardResourceParameter = $oauth.forwardResourceParameter -}}
  {{- end -}}
  {{- $issuerUrl := get $oauth "issuerUrl" | default .Values.oidc.issuerUrl -}}
  {{- $issuerUrl = required "mcp.auth.oauth.issuerUrl or oidc.issuerUrl is required when MCP OAuth metadata is enabled" $issuerUrl -}}
  {{- $issuerUrl = trimSuffix "/" (tpl $issuerUrl .) -}}
  {{- $clientId := get $oauth "clientId" | default .Values.oidc.cliClientId | default .Values.oidc.clientId -}}
  {{- $clientId = required "mcp.auth.oauth.clientId or oidc.cliClientId/clientId is required when MCP OAuth metadata is enabled" $clientId -}}
  {{- $authorizationEndpoint := get $oauth "authorizationEndpoint" | default .Values.oidc.authorizationEndpoint -}}
  {{- if $authorizationEndpoint -}}
  {{- $authorizationEndpoint = trimSuffix "/" (tpl $authorizationEndpoint .) -}}
  {{- else -}}
  {{- $authorizationEndpoint = printf "%s/protocol/openid-connect/auth" $issuerUrl -}}
  {{- end -}}
  {{- $tokenEndpoint := get $oauth "tokenEndpoint" | default .Values.oidc.tokenEndpoint -}}
  {{- if $tokenEndpoint -}}
  {{- $tokenEndpoint = trimSuffix "/" (tpl $tokenEndpoint .) -}}
  {{- else -}}
  {{- $tokenEndpoint = printf "%s/protocol/openid-connect/token" $issuerUrl -}}
  {{- end -}}
  {{- $jwksUri := get $oauth "jwksUri" | default .Values.oidc.jwksUri -}}
  {{- if $jwksUri -}}
  {{- $jwksUri = trimSuffix "/" (tpl $jwksUri .) -}}
  {{- end -}}
  {{- $scopes := get $oauth "scopes" | default .Values.oidc.scopes -}}
  {{- if not $scopes -}}
  {{- $scopes = list "openid" "email" "profile" -}}
  {{- end }}
  resource_url = {{ $resourceUrl }}
  issuer_url = {{ $issuerUrl }}
  client_id = {{ $clientId }}
  scopes = {{ if kindIs "string" $scopes }}{{ $scopes }}{{ else }}{{ join " " $scopes }}{{ end }}
  authorization_endpoint = {{ $authorizationEndpoint }}
  token_endpoint = {{ $tokenEndpoint }}
  forward_resource_parameter = {{ $forwardResourceParameter }}
  {{- if $jwksUri }}
  jwks_uri = {{ $jwksUri }}
  {{- end }}
  {{- end }}
{{- end }}

{{- define "nv-config-manager.networkSecretsName" -}}
{{- include "nv-config-manager.componentName" (dict "root" . "component" "network-secrets") -}}
{{- end }}

{{- define "nv-config-manager.natsUser" -}}
{{- .Values.externalServices.nats.user | default "nv-config-manager" -}}
{{- end }}

{{- define "nv-config-manager.natsSecretName" -}}
{{- .Values.externalServices.nats.secretName | default (printf "nats-%s" (include "nv-config-manager.natsUser" .)) -}}
{{- end }}

{{- define "nv-config-manager.natsExternalSecretName" -}}
{{- .Values.externalServices.nats.externalSecretName | default (printf "%s-eso" (include "nv-config-manager.natsSecretName" .)) -}}
{{- end }}

{{- define "nv-config-manager.configManagerConsumerName" -}}
{{- required "externalServices.nats.streams.configManager.consumer.name is required" .Values.externalServices.nats.streams.configManager.consumer.name -}}
{{- end -}}

{{- define "nv-config-manager.archiveConsumerName" -}}
{{- required "externalServices.nats.streams.configManager.archiveConsumer.name is required" .Values.externalServices.nats.streams.configManager.archiveConsumer.name -}}
{{- end -}}

{{- define "nv-config-manager.archiveConsumerDeliverySubject" -}}
{{- required "externalServices.nats.streams.configManager.archiveConsumer.deliverySubject is required" .Values.externalServices.nats.streams.configManager.archiveConsumer.deliverySubject -}}
{{- end -}}

{{- define "nv-config-manager.nautobotConsumerName" -}}
{{- required "externalServices.nats.streams.nautobot.consumer.name is required" .Values.externalServices.nats.streams.nautobot.consumer.name -}}
{{- end -}}

{{- define "nv-config-manager.vaultSecretStoreName" -}}
{{- .Values.secrets.vault.secretStoreName | default "vault-secretstore-nv-config-manager" -}}
{{- end }}

{{- define "nv-config-manager.vaultNetworkSecretStoreName" -}}
{{- .Values.secrets.vault.networkSecretStoreName | default "vault-secretstore-nv-config-manager-network" -}}
{{- end }}

{{- define "nv-config-manager.temporalWorkerName" -}}
{{- if .Values.temporal.configManagerWorker.nameOverride -}}
{{- .Values.temporal.configManagerWorker.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $temporalName := include "nv-config-manager.componentName" (dict "root" . "component" "temporal") -}}
{{- $suffix := .Values.temporal.configManagerWorker.nameSuffix | default "nv-config-manager-worker" -}}
{{- printf "%s-%s" $temporalName $suffix | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end }}

{{/*
Renders "true" when the NVIDIA Config Manager Temporal worker should serve its
SDK metrics on a Prometheus endpoint (and a PodMonitor should scrape it), and
nothing otherwise. Scraping, unlike OTLP push, labels every series with the
pod's Kubernetes namespace. Port 8000 is already admitted from
monitoring.prometheus.namespace by the namespace-isolation NetworkPolicy.
Usage: {{- if include "nv-config-manager.temporalWorkerMetricsEnabled" . }}
*/}}
{{- define "nv-config-manager.temporalWorkerMetricsEnabled" -}}
{{- if and .Values.temporal.enabled .Values.monitoring.enabled .Values.monitoring.podMonitors.enabled -}}
true
{{- end -}}
{{- end }}

{{/*
Self-signed CA certificate environment variables for Python/Node.js
Usage: {{ include "nv-config-manager.selfSignedCA.env" . }}
*/}}
{{- define "nv-config-manager.selfSignedCA.env" -}}
{{- if .Values.gateway.certificates.selfSigned }}
# Trust self-signed CA certificate
- name: REQUESTS_CA_BUNDLE
  value: /etc/ssl/certs/nv-config-manager-ca.crt
- name: SSL_CERT_FILE
  value: /etc/ssl/certs/nv-config-manager-ca.crt
- name: CURL_CA_BUNDLE
  value: /etc/ssl/certs/nv-config-manager-ca.crt
- name: NODE_EXTRA_CA_CERTS
  value: /etc/ssl/certs/nv-config-manager-ca.crt
{{- end }}
{{- end -}}

{{/*
Self-signed CA certificate volume mount
Usage: {{ include "nv-config-manager.selfSignedCA.volumeMount" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.selfSignedCA.volumeMount" -}}
{{- if .Values.gateway.certificates.selfSigned }}
- name: ca-cert
  mountPath: /etc/ssl/certs/nv-config-manager-ca.crt
  subPath: ca.crt
  readOnly: true
{{- end }}
{{- end -}}

{{/*
Self-signed CA certificate volume definition
Usage: {{ include "nv-config-manager.selfSignedCA.volume" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.selfSignedCA.volume" -}}
{{- if .Values.gateway.certificates.selfSigned }}
{{- $tlsCertName := include "nv-config-manager.componentName" (dict "root" . "component" "gateway-tls") }}
- name: ca-cert
  secret:
    secretName: {{ $tlsCertName }}
    items:
    - key: ca.crt
      path: ca.crt
{{- end }}
{{- end -}}

{{/*
=============================================================================
Pod Scheduling Helpers (nodeSelector, affinity, topologySpreadConstraints)
=============================================================================
These helpers support multi-node deployments by allowing workloads to be
distributed across nodes based on labels and constraints.

Node labels expected (when using --size large):
  - nv-config-manager.nvidia.com/node-type=control-plane (Temporal, Gateway, etc.)
  - nv-config-manager.nvidia.com/node-type=worker (workers, consumers)
  - nv-config-manager.nvidia.com/node-type=database (CNPG clusters)
=============================================================================
*/}}

{{/*
Node selector helper
Renders nodeSelector if defined in the service configuration.
To disable nodeSelector, set it to `null` in your values override:
  networkZtp:
    nodeSelector: null
Usage: {{ include "nv-config-manager.nodeSelector" .Values.renderService.api | nindent 6 }}
*/}}
{{- define "nv-config-manager.nodeSelector" -}}
{{- if .nodeSelector }}
nodeSelector:
  {{- toYaml .nodeSelector | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Affinity helper
Renders affinity (nodeAffinity, podAffinity, podAntiAffinity) if defined.
Usage: {{ include "nv-config-manager.affinity" .Values.renderService.api | nindent 6 }}
*/}}
{{- define "nv-config-manager.affinity" -}}
{{- if .affinity }}
affinity:
  {{- toYaml .affinity | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Topology spread constraints helper
Renders topologySpreadConstraints if defined for even distribution across nodes.
Usage: {{ include "nv-config-manager.topologySpreadConstraints" .Values.renderService.api | nindent 6 }}
*/}}
{{- define "nv-config-manager.topologySpreadConstraints" -}}
{{- if .topologySpreadConstraints }}
topologySpreadConstraints:
  {{- toYaml .topologySpreadConstraints | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Combined scheduling helper (nodeSelector + affinity + topologySpreadConstraints)
Renders all scheduling constraints in one call.
Usage: {{ include "nv-config-manager.scheduling" .Values.renderService.api | nindent 6 }}
*/}}
{{- define "nv-config-manager.scheduling" -}}
{{- include "nv-config-manager.nodeSelector" . }}
{{- include "nv-config-manager.affinity" . }}
{{- include "nv-config-manager.topologySpreadConstraints" . }}
{{- end -}}

{{/*
Custom labels env var -- emits a NV_CONFIG_MANAGER_CUSTOM_LABELS env entry (JSON string)
when global.customLabels is non-empty.
Usage: {{ include "nv-config-manager.customLabelsEnv" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.customLabelsEnv" -}}
{{- if .Values.global.customLabels }}
- name: NV_CONFIG_MANAGER_CUSTOM_LABELS
  value: {{ .Values.global.customLabels | toJson | quote }}
{{- end }}
{{- end -}}

{{/*
FastAPI metrics env var -- controls whether response status labels are grouped
into classes such as 2xx and 5xx.
Usage: {{ include "nv-config-manager.fastApiMetricsEnv" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.fastApiMetricsEnv" -}}
- name: NV_CONFIG_MANAGER_GROUP_FASTAPI_STATUS_CODES
  value: {{ .Values.monitoring.groupFastApiStatusCodes | quote }}
{{- end -}}

{{/*
Network ZTP storage env vars. Only Ceph uses env refs because Rook generates
the endpoint and credentials Secret at runtime. Other storage settings render
into the main INI.
Usage: {{ include "nv-config-manager.networkZtpStorageEnv" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.networkZtp.s3CephUserSecretName" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
{{- $user := $ceph.objectStoreUser | default dict -}}
{{- $storeName := $user.store | default "ceph-objectstore" -}}
{{- $userName := $user.name | default "ztp-user" -}}
{{- $ceph.userSecretName | default (printf "rook-ceph-object-user-%s-%s" $storeName $userName) -}}
{{- end -}}

{{- define "nv-config-manager.networkZtp.s3EsoIniEnabled" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
{{- $ztpS3 := index (.Values.secrets.vault.paths | default dict) "ztpS3" | default dict -}}
{{- if and .Values.networkZtp.enabled (eq .Values.networkZtp.storage.type "s3") (eq .Values.secrets.method "eso") (not ($ceph.enabled | default false)) (not $s3.credentialsSecret) ($ztpS3.path | default "") -}}
true
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.networkZtp.s3VaultAgentIniEnabled" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
{{- $ztpS3 := index (.Values.secrets.vault.paths | default dict) "ztpS3" | default dict -}}
{{- if and .Values.networkZtp.enabled (eq .Values.networkZtp.storage.type "s3") (eq .Values.secrets.method "vault-agent") (not ($ceph.enabled | default false)) (not $s3.credentialsSecret) ($ztpS3.path | default "") -}}
true
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.networkZtp.s3ExistingSecretIniEnabled" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
{{- if and .Values.networkZtp.enabled (eq .Values.networkZtp.storage.type "s3") (eq .Values.secrets.method "kubernetes") (not ($ceph.enabled | default false)) $s3.credentialsSecret -}}
true
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.networkZtp.s3CredentialSource" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
{{- if $ceph.enabled | default false -}}
ceph
{{- else if eq (include "nv-config-manager.networkZtp.s3VaultAgentIniEnabled" .) "true" -}}
vault-agent
{{- else if $s3.credentialsSecret -}}
existing-secret
{{- else if eq (include "nv-config-manager.networkZtp.s3EsoIniEnabled" .) "true" -}}
eso
{{- else -}}
default
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.networkZtpIniStorageConfig" -}}
{{- $storage := .Values.networkZtp.storage | default dict -}}
{{- $storageType := $storage.type | default "s3" -}}
storage_type = {{ $storageType }}
{{ if eq $storageType "file" -}}
file_store_path = {{ $storage.file.mountPath | default "/mnt/images" }}
{{ else if eq $storageType "s3" -}}
{{- $s3 := $storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
s3_bucket = {{ $s3.bucketName | default "ngc-network-firmware-images" }}
{{ if and (not ($ceph.enabled | default false)) $s3.endpoint -}}
s3_endpoint = {{ $s3.endpoint }}
{{ end -}}
{{ if and (not ($ceph.enabled | default false)) $s3.region -}}
s3_region = {{ $s3.region }}
{{ end -}}
{{ end -}}
{{- end -}}

{{/*
Network ZTP download settings rendered into the main INI.
*/}}
{{- define "nv-config-manager.networkZtpIniDownloadConfig" -}}
{{- $downloads := .Values.networkZtp.downloads | default dict -}}
{{- $http := $downloads.http | default dict -}}
{{- $sftp := $downloads.sftp | default dict -}}
http_stream_chunk_bytes = {{ $http.chunkSizeBytes | default 67108864 | int }}
http_max_concurrent_downloads = {{ $http.maxConcurrentDownloads | default 16 | int }}
sftp_read_ahead_bytes = {{ $sftp.readAheadBytes | default 16777216 | int }}
sftp_max_concurrent_downloads = {{ $sftp.maxConcurrentDownloads | default 32 | int }}
sftp_metrics_port = {{ $sftp.metricsPort | default 9100 | int }}
{{- end -}}

{{- define "nv-config-manager.networkZtpExistingSecretIniConfig" -}}
{{- if eq (include "nv-config-manager.networkZtp.s3ExistingSecretIniEnabled" .) "true" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $mountPath := "/secrets/ztp-s3-credentials" -}}
{{- $endpointSecretKey := $s3.endpointSecretKey | default "CUSTOM_S3_ENDPOINT" -}}
{{- if and (not $s3.endpoint) $endpointSecretKey }}
s3_endpoint = $(cat {{ $mountPath }}/{{ $endpointSecretKey }})
{{- end }}
s3_access_key = $(cat {{ $mountPath }}/{{ $s3.accessKeySecretKey | default "CUSTOM_S3_ACCESS_KEY" }})
s3_secret_key = $(cat {{ $mountPath }}/{{ $s3.secretKeySecretKey | default "CUSTOM_S3_SECRET_KEY" }})
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.networkZtpStorageEnv" -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict }}
{{- $ceph := $s3.ceph | default dict }}
{{- $cephSecret := include "nv-config-manager.networkZtp.s3CephUserSecretName" . }}
{{- $credentialSource := include "nv-config-manager.networkZtp.s3CredentialSource" . }}
{{- if and (eq .Values.networkZtp.storage.type "s3") (eq $credentialSource "ceph") }}
- name: CUSTOM_S3_ENDPOINT
  valueFrom:
    secretKeyRef:
      name: {{ $cephSecret | quote }}
      key: {{ $ceph.endpointSecretKey | default "Endpoint" | quote }}
- name: CUSTOM_S3_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ $cephSecret | quote }}
      key: {{ $ceph.accessKeySecretKey | default "AccessKey" | quote }}
- name: CUSTOM_S3_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ $cephSecret | quote }}
      key: {{ $ceph.secretKeySecretKey | default "SecretKey" | quote }}
{{- end }}
{{- end -}}

{{- define "nv-config-manager.networkZtpEntrypoint" -}}
{{- $command := required "command is required" .command -}}
{{- $args := .args | default (list) -}}
command: {{ $command | toJson }}
{{- if hasKey . "args" }}
args: {{ $args | toJson }}
{{- end }}
{{- end -}}

{{/*
Custom pod labels -- emits global.customLabels as pod labels for
PodMonitor podTargetLabels to promote onto Prometheus metrics.
Usage: {{ include "nv-config-manager.customPodLabels" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.customPodLabels" -}}
{{- with .Values.global.customLabels }}
{{- toYaml . }}
{{- end }}
{{- end -}}

{{/*
PodMonitor podTargetLabels -- lists global.customLabels keys so Prometheus
copies them from the pod onto every scraped metric.
Usage: {{ include "nv-config-manager.podTargetLabels" . | nindent 2 }}
*/}}
{{- define "nv-config-manager.podTargetLabels" -}}
{{- if .Values.global.customLabels }}
podTargetLabels:
  {{- range $key, $val := .Values.global.customLabels }}
  - {{ $key | quote }}
  {{- end }}
{{- end }}
{{- end -}}

{{/*
PodMonitor podMetricsEndpoints metricRelabelings -- copies global.customLabels onto scraped samples
using sourceLabels job (same pattern as nv-config-manager-network-dhcp Helm chart).
Outputs list items only (no metricRelabelings: key).
Usage under each endpoint:
      {{- if .Values.global.customLabels }}
      metricRelabelings:
        {{- include "nv-config-manager.podMonitorMetricRelabelings" . | nindent 8 }}
      {{- end }}
*/}}
{{- define "nv-config-manager.podMonitorMetricRelabelings" }}
{{- range $k, $v := (.Values.global.customLabels | default dict) -}}
- action: replace
  sourceLabels: [job]
  regex: .*
  targetLabel: {{ $k | quote }}
  replacement: {{ $v | toString | quote }}
{{ end }}
{{- end }}

{{/*
Probe staticConfig labels -- emits global.customLabels under
spec.targets.staticConfig.labels so Prometheus attaches them to every
blackbox sample scraped from the Probe's static targets. The Probe CR's
metadata.labels are NOT propagated onto samples by Prometheus Operator, so
this helper is the only way to surface customLabels (e.g. `include_in_slo`,
`production`) on probe metrics. Yields nothing when global.customLabels is
empty/missing.

Usage (the `labels:` key lives at 6 spaces under the Probe spec, hence
`nindent 6`):
  targets:
    staticConfig:
      {{- include "nv-config-manager.probeStaticConfigLabels" . | nindent 6 }}
      static:
      - {{ ... }}
*/}}
{{- define "nv-config-manager.probeStaticConfigLabels" -}}
{{- with .Values.global.customLabels -}}
labels:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Yields the rendered nautobotNats.gateway.hostname when bundled NATS and the
gateway are both enabled, or nothing. The NATS HTTPRoute, its WebSocket
listener and its timeout policies all render exactly when this is non-empty.
*/}}
{{- define "nv-config-manager.natsGatewayHostname" -}}
{{- $gw := .Values.nautobotNats.gateway | default dict -}}
{{- $bundled := or .Values.nautobotNats.enabled .Values.externalServices.nats.local -}}
{{- if and $bundled .Values.gateway.enabled $gw.hostname -}}
{{- tpl $gw.hostname . -}}
{{- end -}}
{{- end -}}

{{/*
Yields the name of the chart-created Gateway's first HTTPS listener, or
nothing. The NATS route attaches only to that listener so NATS credentials
never cross plain HTTP; a shared Gateway (gateway.create=false) or an explicit
gateway.sectionName keeps the usual parentRef.
*/}}
{{- define "nv-config-manager.natsHttpsListener" -}}
{{- if and .Values.gateway.create (not .Values.gateway.sectionName) -}}
{{- $names := list -}}
{{- range .Values.gateway.listeners | default list -}}
{{- if eq .protocol "HTTPS" -}}
{{- $names = append $names .name -}}
{{- end -}}
{{- end -}}
{{- first $names | default "" -}}
{{- end -}}
{{- end -}}

{{/*
Yields "true" when the bundled NATS blackbox Probe is rendered.
*/}}
{{- define "nv-config-manager.natsProbeEnabled" -}}
{{- $probes := .Values.monitoring.probes | default dict -}}
{{- $nats := $probes.nats | default dict -}}
{{- $bundled := or .Values.nautobotNats.enabled .Values.externalServices.nats.local -}}
{{- if and .Values.monitoring.enabled $probes.enabled $probes.blackboxExporterUrl $bundled ($nats.enabled | default false) -}}
true
{{- end -}}
{{- end -}}

{{/*
Yields "true" when the NATS Probe targets the in-cluster monitoring endpoint
rather than an explicit target or the NATS gateway route. The
namespace-isolation NetworkPolicy uses it to open the NATS monitoring port to
the exporter.
*/}}
{{- define "nv-config-manager.natsProbeInCluster" -}}
{{- $nats := (.Values.monitoring.probes | default dict).nats | default dict -}}
{{- if and (include "nv-config-manager.natsProbeEnabled" .) (not $nats.target) (not (include "nv-config-manager.natsGatewayHostname" .)) -}}
true
{{- end -}}
{{- end -}}

{{/*
Blackbox Probe CR for a single target URL.

The job label is `<monitoring.probes.jobNamePrefix><name>-probe`, so site
alerting regexes keyed on the job prefix match every Probe the chart renders.

Params:
  root      - chart root context
  name      - Probe metadata.name (also the job name stem)
  component - app.kubernetes.io/component label
  scheme    - scheme Prometheus uses to reach the blackbox exporter
  target    - full URL the exporter probes
*/}}
{{- define "nv-config-manager.blackboxProbe" -}}
---
apiVersion: monitoring.coreos.com/v1
kind: Probe
metadata:
  name: {{ .name }}
  namespace: {{ .root.Values.global.namespace }}
  labels:
    {{- include "nv-config-manager.labels" .root | nindent 4 }}
    app.kubernetes.io/component: {{ .component }}
    {{- with .root.Values.global.customLabels }}
    {{- toYaml . | nindent 4 }}
    {{- end }}
spec:
  interval: 30s
  module: http_2xx
  jobName: {{ .root.Values.monitoring.probes.jobNamePrefix | default "" }}{{ .name }}-probe
  prober:
    scheme: {{ .scheme }}
    url: {{ .root.Values.monitoring.probes.blackboxExporterUrl }}
  targets:
    staticConfig:
      {{- include "nv-config-manager.probeStaticConfigLabels" .root | nindent 6 }}
      static:
      - {{ .target }}
{{- end -}}

{{/*
=============================================================================
Security Context Helpers
=============================================================================
Standard pod and container security contexts for NVIDIA Config Manager workloads.
Apply to all Deployments/Jobs that don't have specific overrides.
=============================================================================
*/}}

{{/*
Pod-level securityContext — applies seccomp profile.
Usage: {{- include "nv-config-manager.podSecurityContext" . | nindent 6 }}
*/}}
{{- define "nv-config-manager.podSecurityContext" -}}
securityContext:
  fsGroup: 1000
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{/*
Container-level securityContext for distroless (nonroot) containers.
Drops all capabilities, prevents privilege escalation.
Usage: {{- include "nv-config-manager.containerSecurityContext" . | nindent 8 }}
*/}}
{{- define "nv-config-manager.containerSecurityContext" -}}
securityContext:
  allowPrivilegeEscalation: false
  runAsNonRoot: true
  runAsUser: 1000
  runAsGroup: 1000
  capabilities:
    drop:
      - ALL
{{- end -}}

{{/*
Validate secrets configuration.
Call once at the top of any template that branches on secrets.method.
Fails with a clear message when method is missing or unrecognised,
which is the symptom of a duplicate top-level `secrets:` key in the
generated values file.
*/}}
{{/*
Resolve the external-dns hostname for a service's ingress configuration.
Checks nlb.dns_name, cilium.hostname, and metallb.hostname in order.
Usage: {{ include "nv-config-manager.externalDnsHostname" .Values.networkZtp.ingress }}
*/}}
{{- define "nv-config-manager.externalDnsHostname" -}}
{{- $hostname := "" -}}
{{- if and .nlb .nlb.dns_name -}}
  {{- $hostname = .nlb.dns_name -}}
{{- else if and .cilium .cilium.hostname -}}
  {{- $hostname = .cilium.hostname -}}
{{- else if and .metallb .metallb.hostname -}}
  {{- $hostname = .metallb.hostname -}}
{{- end -}}
{{- if $hostname }}
    external-dns.alpha.kubernetes.io/hostname: {{ $hostname }}
{{- end -}}
{{- end -}}

{{- define "nv-config-manager.validateSecrets" -}}
{{- if not .Values.secrets.method -}}
  {{- fail "secrets.method is not set. This usually means values-generated.yaml contains a duplicate top-level 'secrets:' key — check installer-generated values output." -}}
{{- end -}}
{{- if not (or (eq .Values.secrets.method "eso") (eq .Values.secrets.method "kubernetes") (eq .Values.secrets.method "vault-agent")) -}}
  {{- fail (printf "secrets.method must be 'eso', 'kubernetes', or 'vault-agent', got '%s'" .Values.secrets.method) -}}
{{- end -}}
{{- if and (eq .Values.secrets.method "vault-agent") .Values.secrets.vault.tokenAuth.enabled -}}
  {{- fail "secrets.method=vault-agent requires Kubernetes auth to Vault (set secrets.vault.tokenAuth.enabled=false)" -}}
{{- end -}}
{{- if and (eq .Values.secrets.method "vault-agent") .Values.customConfig.enabled .Values.customConfig.vaultSecrets -}}
  {{- fail "customConfig.vaultSecrets is not supported when secrets.method=vault-agent (remove vaultSecrets or use secrets.method=eso)" -}}
{{- end -}}
{{- if and (eq .Values.secrets.method "vault-agent") (eq (.Values.secrets.vaultAgent.autoAuthMethod | default "kubernetes") "jwt") (not .Values.secrets.vaultAgent.serviceAccountTokenAudience) -}}
  {{- fail "secrets.vaultAgent.serviceAccountTokenAudience is required when secrets.vaultAgent.autoAuthMethod=jwt (projected SA token / ESO kubernetesServiceAccountToken audiences)" -}}
{{- end -}}
{{- $s3 := .Values.networkZtp.storage.s3 | default dict -}}
{{- $ceph := $s3.ceph | default dict -}}
{{- if and .Values.networkZtp.enabled (eq .Values.networkZtp.storage.type "s3") $s3.credentialsSecret (not ($ceph.enabled | default false)) (ne .Values.secrets.method "kubernetes") -}}
  {{- fail "networkZtp.storage.s3.credentialsSecret now uses the Kubernetes secret-assembler and requires secrets.method=kubernetes; use secrets.vault.paths.ztpS3 with secrets.method=eso or vault-agent" -}}
{{- end -}}
{{- end -}}

{{/*
OTel app-container env shared by every instrumented service (the HTTP APIs
config-store/dhcp/ztp/render/mcp and the Temporal worker/api/scheduler/archive).
Call sites guard the include with `if .Values.observability.enabled`.

Points the OTel SDK at an existing OTLP collector:
  - observability.otlpEndpoint when set (managed or external collector), else
  - the in-cluster Grafana Alloy service, but only when the bundled Alloy is
    enabled (alloy.enabled, e.g. via values-observability.yaml).
Fails fast when neither is available so pods never point at a dead OTLP target.

  Context: (dict "root" $ "serviceName" "<service.name>").
*/}}
{{- define "nv-config-manager.otelAppEnv" -}}
{{- $endpoint := .root.Values.observability.otlpEndpoint -}}
{{- $alloy := .root.Values.alloy | default dict -}}
{{- if and (not $endpoint) ($alloy.enabled | default false) -}}
{{- $endpoint = printf "http://alloy.%s.svc.cluster.local:4317" .root.Values.global.namespace -}}
{{- end -}}
{{- if not $endpoint -}}
{{- fail "observability.enabled=true requires observability.otlpEndpoint to be set, or the bundled Alloy collector enabled (alloy.enabled=true, e.g. values-observability.yaml)" -}}
{{- end -}}
- name: OTEL_EXPORTER_OTLP_ENDPOINT
  value: {{ $endpoint | quote }}
- name: OTEL_SERVICE_NAME
  value: {{ .serviceName | quote }}
{{- end -}}

{{/*
Convert a Kubernetes CPU quantity to whole millicores.

Accepts decimal cores ("1", "1.5", "+1"), exponent cores ("1e0", "1.5e0"), and
millicore quantities ("500m", "1500m"). An exponent and a suffix together,
such as "1e3m", are not a valid quantity.
*/}}
{{- define "nv-config-manager.dhcp.cpuMillicores" -}}
{{- $raw := . | toString | trim -}}
{{- if not (regexMatch `^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)(([eE][+-]?[0-9]+)|m)?$` $raw) -}}
{{- fail (printf "networkDhcp.resources.dhcp.requests.cpu %q is not a valid CPU quantity" $raw) -}}
{{- end -}}
{{- if hasSuffix "m" $raw -}}
{{- $millis := trimSuffix "m" $raw | float64 | ceil | int -}}
{{- if le $millis 0 -}}
{{- fail (printf "networkDhcp.resources.dhcp.requests.cpu %q must request a positive amount of CPU" $raw) -}}
{{- end -}}
{{- $millis -}}
{{- else -}}
{{- $millis := mulf ($raw | float64) 1000.0 | ceil | int -}}
{{- if le $millis 0 -}}
{{- fail (printf "networkDhcp.resources.dhcp.requests.cpu %q must request a positive amount of CPU" $raw) -}}
{{- end -}}
{{- $millis -}}
{{- end -}}
{{- end -}}

{{/*
Return an explicit multi-threading override, or an empty value when unset.

The chart default is an empty string. A missing key or a null override is
treated the same way. threadPoolSize may be zero; packetQueueSize may not.
Context: (dict "root" . "name" "threadPoolSize|packetQueueSize" "allowZero" true)
*/}}
{{- define "nv-config-manager.dhcp.threadingOverride" -}}
{{- $kea := .root.Values.networkDhcp.kea | default dict -}}
{{- $threading := $kea.multiThreading | default dict -}}
{{- $raw := "" -}}
{{- if hasKey $threading .name -}}
{{- $value := index $threading .name -}}
{{- /* Values files decode numbers as float64. toString then prints 1000000 as 1e+06, which is not an integer. --set keeps the same number as an int and prints it in decimal. */ -}}
{{- if or (kindIs "float64" $value) (kindIs "int" $value) (kindIs "int64" $value) -}}
{{- $number := $value | float64 -}}
{{- if ne $number (floor $number) -}}
{{- fail (printf "networkDhcp.kea.multiThreading.%s must be %s" .name (ternary "zero or a positive integer" "a positive integer" .allowZero)) -}}
{{- end -}}
{{- $raw = printf "%.0f" $number -}}
{{- else -}}
{{- $raw = $value | toString | trim -}}
{{- end -}}
{{- end -}}
{{- if or (eq $raw "") (eq $raw "<no value>") (eq $raw "<nil>") -}}
{{- "" -}}
{{- else if not (regexMatch (ternary `^(0|[1-9][0-9]*)$` `^[1-9][0-9]*$` .allowZero) $raw) -}}
{{- fail (printf "networkDhcp.kea.multiThreading.%s must be %s" .name (ternary "zero or a positive integer" "a positive integer" .allowZero)) -}}
{{- else -}}
{{- $raw -}}
{{- end -}}
{{- end -}}

{{/*
True when the chart should size workers from the DHCP CPU request.

Accepts a boolean or the strings "true" and "false". A quoted "false" must
stay off; any other type or string fails the render.
*/}}
{{- define "nv-config-manager.dhcp.sizeFromCpuRequest" -}}
{{- $kea := .Values.networkDhcp.kea | default dict -}}
{{- $threading := $kea.multiThreading | default dict -}}
{{- if hasKey $threading "sizeFromCpuRequest" -}}
{{- $flag := index $threading "sizeFromCpuRequest" -}}
{{- if or (kindIs "invalid" $flag) (eq ($flag | toString | trim) "<nil>") (eq ($flag | toString | trim) "<no value>") -}}
{{- else if kindIs "bool" $flag -}}
{{- if $flag }}true{{ end -}}
{{- else if kindIs "string" $flag -}}
{{- $normalized := $flag | trim | lower -}}
{{- if eq $normalized "true" -}}
true
{{- else if ne $normalized "false" -}}
{{- fail (printf "networkDhcp.kea.multiThreading.sizeFromCpuRequest must be a boolean, got %q" $flag) -}}
{{- end -}}
{{- else -}}
{{- fail (printf "networkDhcp.kea.multiThreading.sizeFromCpuRequest must be a boolean, got %q" ($flag | toString)) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Kea worker count. An empty threadPoolSize keeps Kea auto-detection (0) unless
sizeFromCpuRequest is set, in which case the DHCP CPU request is rounded up
to at least one thread. Setting both is ambiguous, so the render fails; an
explicit threadPoolSize of 0 counts as set.
*/}}
{{- define "nv-config-manager.dhcp.threadPoolSize" -}}
{{- $override := include "nv-config-manager.dhcp.threadingOverride" (dict "root" . "name" "threadPoolSize" "allowZero" true) -}}
{{- $sizeFromCpu := include "nv-config-manager.dhcp.sizeFromCpuRequest" . -}}
{{- if and (ne $override "") $sizeFromCpu -}}
{{- fail "networkDhcp.kea.multiThreading.sizeFromCpuRequest and threadPoolSize are mutually exclusive; set only one" -}}
{{- else if ne $override "" -}}
{{- $override -}}
{{- else if $sizeFromCpu -}}
{{- $resources := .Values.networkDhcp.resources | default dict -}}
{{- $dhcpResources := index $resources "dhcp" | default dict -}}
{{- $requests := index $dhcpResources "requests" | default dict -}}
{{- $cpu := index $requests "cpu" -}}
{{- if or (not (hasKey $requests "cpu")) (kindIs "invalid" $cpu) (eq ($cpu | toString | trim) "") (eq ($cpu | toString | trim) "<nil>") (eq ($cpu | toString | trim) "<no value>") -}}
{{- fail "networkDhcp.resources.dhcp.requests.cpu is required when networkDhcp.kea.multiThreading.sizeFromCpuRequest is true" -}}
{{- end -}}
{{- $millis := include "nv-config-manager.dhcp.cpuMillicores" $cpu | int -}}
{{- div (add $millis 999) 1000 -}}
{{- else -}}
{{- 0 -}}
{{- end -}}
{{- end -}}

{{/*
Kea packet queue. An empty packetQueueSize keeps 64 while the pool is
auto-detected, and otherwise defaults to eight packets per worker.
*/}}
{{- define "nv-config-manager.dhcp.packetQueueSize" -}}
{{- $override := include "nv-config-manager.dhcp.threadingOverride" (dict "root" . "name" "packetQueueSize" "allowZero" false) -}}
{{- if ne $override "" -}}
{{- $override -}}
{{- else -}}
{{- $threads := include "nv-config-manager.dhcp.threadPoolSize" . | int -}}
{{- if eq $threads 0 -}}
{{- 64 -}}
{{- else -}}
{{- mul $threads 8 -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
A positive networkDhcp.kea timeout in seconds, or the default when unset.

A missing key (such as after helm upgrade --reuse-values from a release that
predates it), null, or a blank string renders the default.
Context: (dict "root" . "name" "clientTimeoutSeconds" "default" 10)
*/}}
{{- define "nv-config-manager.dhcp.keaTimeoutSeconds" -}}
{{- $kea := .root.Values.networkDhcp.kea | default dict -}}
{{- $raw := "" -}}
{{- if hasKey $kea .name -}}
{{- $value := index $kea .name -}}
{{- /* Values files decode numbers as float64, which toString prints as 1e+06 from a million up. */ -}}
{{- if or (kindIs "float64" $value) (kindIs "int" $value) (kindIs "int64" $value) -}}
{{- $number := $value | float64 -}}
{{- $raw = ternary (printf "%.0f" $number) (toString $number) (eq $number (floor $number)) -}}
{{- else -}}
{{- $raw = $value | toString | trim -}}
{{- end -}}
{{- end -}}
{{- if or (eq $raw "") (eq $raw "<no value>") (eq $raw "<nil>") -}}
{{- .default -}}
{{- else if or (not (regexMatch `^[0-9]+(\.[0-9]+)?$` $raw)) (le ($raw | float64) 0.0) -}}
{{- fail (printf "networkDhcp.kea.%s must be a positive number of seconds, got %q" .name $raw) -}}
{{- else -}}
{{- $raw -}}
{{- end -}}
{{- end -}}

{{/*
Render one container probe (livenessProbe / readinessProbe / startupProbe) from
a chart-provided default handler plus operator-supplied values.

  Context: (dict "kind" "liveness" "handler" <dict> "probes" <values map> "indent" <int>
                 ["defaults" <dict>])

  kind     liveness | readiness | startup; rendered as "<kind>Probe:".
  handler  The probe's default action as a dict, e.g.
           (dict "httpGet" (dict "path" "/healthcheck" "port" 9000)). Owned by the
           template because it is tied to what the container actually serves.
  probes   The container's values map holding the liveness / readiness / startup
           entries (e.g. .Values.networkDhcp.probes.api); the entry named by
           `kind` is used. May be nil/empty (the probe is then rendered with the
           default handler and no timing fields, unless `defaults` is given).
  indent   Spaces to indent the rendered block (it starts on a new line).
  defaults Optional. The entry's values.yaml defaults, e.g.
           (dict "periodSeconds" 10 "timeoutSeconds" 5). Callers that pass this
           must set `chartDefaults: true` on the probes map in values.yaml. A map
           without it did not come from those defaults: helm upgrade
           --reuse-values from an older chart renders with that chart's values,
           so the map is missing or holds only what the upgrade passed with
           -f / --set. Each entry of such a map gets every default field it
           lacks, whatever its `enabled`. In a marked map only a missing or
           null entry gets the defaults (--reuse-values can keep a stored
           null), so a field set to null in an override stays removed.

Entry in the probes map:
  enabled  false omits the probe entirely (default true when the key is absent).
  Any other key is copied verbatim onto the Kubernetes probe, so every field the
  Kubernetes API supports is available (initialDelaySeconds, periodSeconds,
  timeoutSeconds, successThreshold, failureThreshold,
  terminationGracePeriodSeconds, ...). Zero values are honored.
  httpGet / tcpSocket / exec / grpc
           When set, replaces the chart's default handler. If the chosen handler is
           the same type as the default, its sub-keys are merged over the default's
           (e.g. override only `httpGet.path`; `port` is kept). A different handler
           type replaces the default one outright.

Renders nothing when the probe is disabled.
*/}}
{{- define "nv-config-manager.probe" -}}
{{- $handlerKeys := list "httpGet" "tcpSocket" "exec" "grpc" -}}
{{- $probes := .probes | default dict -}}
{{- $user := deepCopy (get $probes .kind | default dict) -}}
{{- $defaults := get . "defaults" -}}
{{- if and $defaults (or (not (get $probes "chartDefaults")) (not (hasKey $probes .kind)) (kindIs "invalid" (get $probes .kind))) -}}
{{- range $k, $v := $defaults -}}
{{- if not (hasKey $user $k) -}}
{{- $_ := set $user $k $v -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- $enabled := true -}}
{{- if hasKey $user "enabled" -}}
{{- $enabled = $user.enabled -}}
{{- $_ := unset $user "enabled" -}}
{{- end -}}
{{- if $enabled -}}
{{- $userHandler := false -}}
{{- range $k := $handlerKeys -}}
{{- if hasKey $user $k -}}
{{- $userHandler = true -}}
{{- end -}}
{{- end -}}
{{- $probe := dict -}}
{{- if not $userHandler -}}
{{- $probe = deepCopy .handler -}}
{{- end -}}
{{- range $k, $v := $user -}}
{{- if and (has $k $handlerKeys) (kindIs "map" $v) (kindIs "map" (get $.handler $k)) -}}
{{- $merged := deepCopy (get $.handler $k) -}}
{{- range $hk, $hv := $v -}}
{{- if eq $hv nil -}}
{{- $_ := unset $merged $hk -}}
{{- else -}}
{{- $_ := set $merged $hk $hv -}}
{{- end -}}
{{- end -}}
{{- $_ := set $probe $k $merged -}}
{{- else -}}
{{- $_ := set $probe $k $v -}}
{{- end -}}
{{- end -}}
{{- printf "%sProbe:\n%s" .kind (toYaml $probe | indent 2) | nindent (int .indent) -}}
{{- end -}}
{{- end -}}
