{{/*
Device traffic always uses one Service per backend address family. Keep the
legacy IPv4 name and allocate an independent IPv6 VIP/NLB only when opted in.
*/}}
{{- define "nv-config-manager.deviceServices" -}}
{{- $root := .root -}}
{{- $config := .config -}}
{{- $name := .name -}}
{{- $dhcp := eq .component "dhcp" -}}
{{- $v6 := $config.ipv6 -}}
{{- if $dhcp }}{{ $v6 = $config.dhcp6 }}{{ end -}}
{{- $v6 = $v6 | default dict -}}
{{- $externalDns := $root.Values.externalDns | default dict -}}
{{- $aliasRecordTypes := $externalDns.aliasRecordTypesSupported | default false -}}
{{- if not (kindIs "bool" $aliasRecordTypes) -}}
{{- fail "externalDns.aliasRecordTypesSupported must be a boolean" -}}
{{- end -}}
{{- $v4Ingress := $config.ingress | default dict -}}
{{- $v6Ingress := $v6.ingress | default dict -}}
{{- if and $v6.enabled (not $dhcp) $config.listenHost (ne $config.listenHost "::") -}}
{{- fail "networkZtp.ipv6.enabled requires listenHost to be empty (automatic) or ::" -}}
{{- end -}}
{{- if and (not $dhcp) $config.listenHost (not (has $config.listenHost (list "0.0.0.0" "::"))) -}}
{{- fail "networkZtp.listenHost must be empty (automatic), 0.0.0.0, or :: so localhost health probes can reach SFTP" -}}
{{- end -}}
{{- $v4Provider := or $v4Ingress.nlb $v4Ingress.cilium $v4Ingress.metallb -}}
{{- $v6Provider := or $v6Ingress.nlb $v6Ingress.cilium $v6Ingress.metallb -}}
{{- if and $v6.enabled $v4Provider (not $v6Provider) -}}
{{- fail (printf "%s IPv6 is enabled: configure its own ingress.nlb, ingress.cilium, or ingress.metallb under dhcp6/ipv6" .component) -}}
{{- end -}}
{{- if and $v6.enabled $v4Ingress.nlb $v6Ingress.nlb -}}
{{- if and $v4Ingress.nlb.name (eq $v4Ingress.nlb.name $v6Ingress.nlb.name) -}}
{{- fail "IPv4 and IPv6 NLB names must be different" -}}
{{- end -}}
{{- end -}}
{{- range $family := list "IPv4" "IPv6" }}
{{- $six := eq $family "IPv6" -}}
{{- $ingress := $v4Ingress -}}
{{- if $six }}{{ $ingress = $v6Ingress }}{{ end -}}
{{- $providers := 0 -}}
{{- range $provider := list "nlb" "cilium" "metallb" }}
{{- if index $ingress $provider }}{{ $providers = add1 $providers }}{{ end -}}
{{- end -}}
{{- if gt (int $providers) 1 }}{{ fail "Choose exactly one load-balancer provider per device Service" }}{{ end -}}
{{- if and (or (not $six) $v6.enabled) (gt (int $providers) 0) }}
{{- $provider := "metallb" -}}
{{- if $ingress.nlb }}{{ $provider = "nlb" }}{{ else if $ingress.cilium }}{{ $provider = "cilium" }}{{ end -}}
{{- $settings := index $ingress $provider -}}
{{- $static := $settings.staticIP | default "" -}}
{{- if and $static (or (contains "," $static) (ne (contains ":" $static) $six)) -}}
{{- fail (printf "%s staticIP must contain one %s address" $provider $family) -}}
{{- end -}}
{{- range $prefix := $settings.allowedPrefixes | default list }}
{{- if ne (contains ":" $prefix) $six }}{{ fail (printf "allowedPrefixes must match %s" $family) }}{{ end -}}
{{- end -}}
{{- if and $six $ingress.nlb (ne ($settings.target_type | default "ip") "ip") }}
{{- fail "IPv6 NLB device Services require IP targets" }}
{{- end }}
---
apiVersion: v1
kind: Service
metadata:
  name: {{ $name }}-service{{ if $six }}-v6{{ end }}
  namespace: {{ $root.Values.global.namespace }}
  labels:
    app: {{ $name }}
    component: {{ $.component }}
    ip-family: {{ $family }}
    {{- if eq $provider "cilium" }}
    bgp.scp.nvidia.com/scope: site-local
    {{- end }}
  annotations:
    {{- if eq $provider "nlb" }}
    service.beta.kubernetes.io/aws-load-balancer-type: {{ $settings.type | default "external" | quote }}
    service.beta.kubernetes.io/aws-load-balancer-nlb-target-type: {{ $settings.target_type | default "ip" | quote }}
    service.beta.kubernetes.io/aws-load-balancer-ip-address-type: {{ ternary "dualstack" "ipv4" $six | quote }}
    service.beta.kubernetes.io/aws-load-balancer-scheme: {{ $settings.scheme | default "internal" | quote }}
    {{- with $settings.name }}
    service.beta.kubernetes.io/aws-load-balancer-name: {{ . | quote }}
    {{- end }}
    service.beta.kubernetes.io/aws-load-balancer-target-group-attributes: "preserve_client_ip.enabled=true"
    {{- with $settings.sg }}
    service.beta.kubernetes.io/aws-load-balancer-security-groups: {{ . | quote }}
    {{- end }}
    {{- if and $settings.sg (hasKey $settings "manage_backend_security_group_rules") }}
    service.beta.kubernetes.io/aws-load-balancer-manage-backend-security-group-rules: {{ $settings.manage_backend_security_group_rules | quote }}
    {{- end }}
    {{- with $settings.subnets }}
    service.beta.kubernetes.io/aws-load-balancer-subnets: {{ . | quote }}
    {{- end }}
    {{- with $settings.ips }}
    service.beta.kubernetes.io/aws-load-balancer-private-ipv4-addresses: {{ . | quote }}
    {{- end }}
    {{- if $six }}
    {{- with $settings.ipv6_addresses }}
    service.beta.kubernetes.io/aws-load-balancer-ipv6-addresses: {{ . | quote }}
    {{- end }}
    {{- if $dhcp }}
    service.beta.kubernetes.io/aws-load-balancer-enable-prefix-for-ipv6-source-nat: "on"
    {{- with $settings.source_nat_ipv6_prefixes }}
    service.beta.kubernetes.io/aws-load-balancer-source-nat-ipv6-prefixes: {{ . | quote }}
    {{- end }}
    {{- end }}
    {{- end }}
    service.beta.kubernetes.io/aws-load-balancer-healthcheck-protocol: "HTTP"
    service.beta.kubernetes.io/aws-load-balancer-healthcheck-port: {{ ternary "9090" "8000" $dhcp | quote }}
    service.beta.kubernetes.io/aws-load-balancer-healthcheck-path: /healthcheck
    service.beta.kubernetes.io/aws-load-balancer-cross-zone-load-balancing-enabled: {{ dig "cross_zone_load_balancing_enabled" true $settings | quote }}
    {{- else if $static }}
    {{ ternary "lbipam.cilium.io/ips" "metallb.io/loadBalancerIPs" (eq $provider "cilium") }}: {{ $static | quote }}
    {{- end }}
    {{- $hostname := $settings.hostname | default ($settings.dns_name | default "") }}
    {{- if and $hostname $six (eq $provider "nlb") (not $aliasRecordTypes) }}
    {{- fail "IPv6 NLB hostname automation requires externalDns.aliasRecordTypesSupported=true after verifying ExternalDNS >=0.22.0, Route53, and the alpha annotation prefix; otherwise omit the hostname and manage A/AAAA records explicitly" }}
    {{- end }}
    {{- if $hostname }}
    external-dns.alpha.kubernetes.io/hostname: {{ $hostname | quote }}
    {{- if and (eq $provider "nlb") $aliasRecordTypes }}
    external-dns.alpha.kubernetes.io/alias: {{ ternary "AAAA" "A" $six | quote }}
    {{- end }}
    {{- end }}
spec:
  type: LoadBalancer
  ipFamilyPolicy: SingleStack
  ipFamilies: [{{ $family }}]
  externalTrafficPolicy: Local
  {{- if eq $provider "cilium" }}
  loadBalancerClass: io.cilium/bgp-control-plane
  {{- end }}
  {{- with $settings.allowedPrefixes }}
  loadBalancerSourceRanges:
    {{- toYaml . | nindent 4 }}
  {{- end }}
  ports:
  {{- if $dhcp }}
  - name: {{ ternary "dhcp6" "dhcp" $six }}
    port: {{ ternary 547 67 $six }}
    targetPort: {{ ternary 547 67 $six }}
    protocol: UDP
  - name: healthcheck
    port: 80
    targetPort: 9090
    protocol: TCP
  {{- else }}
  - name: http
    port: 80
    targetPort: 8000
    protocol: TCP
  - name: https
    port: 443
    targetPort: 8443
    protocol: TCP
  - name: sftp
    port: 2222
    targetPort: 2222
    protocol: TCP
  {{- end }}
  selector:
    app: {{ $name }}{{ if and $dhcp $six }}-v6{{ end }}
{{ "\n" }}
{{- end }}
{{- end }}
{{- end }}
