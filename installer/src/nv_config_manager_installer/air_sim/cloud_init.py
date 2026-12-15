# SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Cloud-init generation for nvcm-air-simulation."""

from __future__ import annotations

import logging
import shlex
import textwrap
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml

from nv_config_manager_installer.air_sim.constants import (
    CONFIG_MANAGER_NAMESPACE,
    CONFIG_MANAGER_REMOTE_DIR,
    NVCM_BOX_USER,
    _BlockStyleDumper,
)

LOG = logging.getLogger(__name__)
GIT_TOKEN_FILE = "/opt/nvcm-git-token"


def _git_token_username(repo_url: str, git_token: str | None) -> str | None:
    """Return the Git credential username to use when *git_token* applies."""
    token = (git_token or "").strip()
    if not token:
        return None

    parts = urlsplit(repo_url)
    if parts.scheme not in {"http", "https"}:
        return None

    host = parts.netloc.rsplit("@", 1)[-1]
    return "x-access-token" if "github.com" in host.lower() else "oauth2"


def _repo_url_without_credentials(repo_url: str) -> str:
    """Return *repo_url* with any HTTPS credentials removed."""
    parts = urlsplit(repo_url)
    if parts.scheme not in {"http", "https"}:
        return repo_url

    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


# ==============================================================================
# Cloud-init setup script template
# ==============================================================================
# Placeholders (__VARNAME__) are substituted at generation time.
# This runs as root during cloud-init, so no sudo needed.

_SETUP_SCRIPT_TEMPLATE = textwrap.dedent("""\
    #!/bin/bash
    set -euo pipefail
    exec > >(tee -a /var/log/nvcm-setup.log) 2>&1
    export HOME=/root
    GIT_TOKEN_FILE=__GIT_TOKEN_FILE__

    cleanup_nvcm_secrets() {
        rm -f "$GIT_TOKEN_FILE"
    }
    trap cleanup_nvcm_secrets EXIT

    DEPLOY_SIZE=__DEPLOY_SIZE__
    INTERNAL_IP=__INTERNAL_IP__
    INTERNAL_MAC=__INTERNAL_MAC__
    OOB_SWITCH_GW=__OOB_SWITCH_GW__
    BGP_ASN=__BGP_ASN__
    BGP_PASSWORD=__BGP_PASSWORD__
    RELAY_RETURN_NETWORKS=(__RELAY_RETURN_NETWORKS__)
    echo "========================================"
    echo "  NVCM DSX Air Setup"
    echo "========================================"
    echo "Started: $(date)"
    echo "Deploy size: $DEPLOY_SIZE"
    echo ""

    # ==========================================================================
    # PREREQUISITES
    # ==========================================================================
    export DEBIAN_FRONTEND=noninteractive
    APT_OPTS='-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold -o DPkg::Lock::Timeout=600'

    wait_for_apt() {
        echo ">>> Waiting for apt/dpkg locks..."
        for _i in $(seq 1 120); do
            if ! fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock \\
                /var/cache/apt/archives/lock /var/lib/apt/lists/lock \\
                >/dev/null 2>&1; then
                echo ">>> Apt locks released."
                return 0
            fi
            sleep 5
        done
        echo "Timed out waiting for apt/dpkg locks." >&2
        return 1
    }

    apt_update() {
        wait_for_apt || return 1
        apt-get $APT_OPTS -o Acquire::Retries=3 -o Acquire::http::No-Cache=true \\
            -o Acquire::https::No-Cache=true -o APT::Update::Error-Mode=any update "$@"
    }

    apt_transaction() {
        for _apt_attempt in 1 2 3; do
            # Refresh metadata on every attempt: retrying a stale package URL
            # alone cannot recover when a mirror has replaced that version.
            if apt_update && wait_for_apt && apt-get $APT_OPTS -o Acquire::Retries=3 "$@"; then
                return 0
            fi
            if [ "$_apt_attempt" -lt 3 ]; then
                echo "APT transaction failed; refreshing package metadata before retry $_apt_attempt..." >&2
                sleep 10
            fi
        done
        echo "APT transaction failed after 3 attempts." >&2
        return 1
    }

    apt_install() {
        apt_transaction install -y "$@"
    }

    apt_upgrade() {
        apt_transaction upgrade -y
    }

    echo ">>> Updating system packages..."
    apt_upgrade

    echo ">>> Installing Docker..."
    if ! command -v docker &>/dev/null; then
        apt_install ca-certificates curl gnupg
        install -m 0755 -d /etc/apt/keyrings
        curl -fsSL https://download.docker.com/linux/ubuntu/gpg \\
            | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
        chmod a+r /etc/apt/keyrings/docker.gpg
        . /etc/os-release
        echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \\
            https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \\
            > /etc/apt/sources.list.d/docker.list
        apt_install docker-ce docker-ce-cli containerd.io \\
            docker-buildx-plugin docker-compose-plugin
        usermod -aG docker nvcm
    else
        echo "  Docker already installed"
    fi

    echo ">>> Installing kubectl..."
    if ! command -v kubectl &>/dev/null; then
        curl -LO "https://dl.k8s.io/release/$(curl -Ls \\
            https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
        install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl
        rm -f kubectl
    fi

    echo ">>> Installing Helm..."
    if ! command -v helm &>/dev/null; then
        curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 \\
            | bash
    fi

    echo ">>> Installing Kind..."
    if ! command -v kind &>/dev/null; then
        curl -Lo /usr/local/bin/kind \\
            https://kind.sigs.k8s.io/dl/v0.25.0/kind-linux-amd64
        chmod +x /usr/local/bin/kind
    fi

    echo ">>> Installing uv..."
    if ! command -v uv &>/dev/null; then
        curl -LsSf https://astral.sh/uv/install.sh \\
            | env UV_INSTALL_DIR=/usr/local/bin sh
    fi

    echo ">>> Installing dev tools..."
    apt_install git jq htop yq isc-dhcp-relay sshpass
    systemctl disable isc-dhcp-relay
    systemctl stop isc-dhcp-relay

    # ==========================================================================
    # SYSTEM LIMITS
    # ==========================================================================
    echo ">>> Configuring system limits..."
    if ! grep -q "fs.inotify.max_user_watches" /etc/sysctl.conf 2>/dev/null; then
        cat >> /etc/sysctl.conf <<'SYSCTL'
    fs.inotify.max_user_watches=1048576
    fs.inotify.max_user_instances=8192
    fs.file-max=2097152
    SYSCTL
        sysctl -p
    fi

    # ==========================================================================
    # INTERNAL NETWORK (resolve by MAC)
    # ==========================================================================
    echo ">>> Configuring internal network (MAC: $INTERNAL_MAC)..."
    INT_IFACE=$(ip -o link | grep -i "$INTERNAL_MAC" \\
        | awk -F': ' '{print $2}' | head -1)
    if [[ -n "$INT_IFACE" ]]; then
        echo "  Resolved internal interface: $INT_IFACE"
        ip -4 addr flush dev "$INT_IFACE" 2>/dev/null || true
        ip addr add "$INTERNAL_IP" dev "$INT_IFACE" 2>/dev/null || true
        ip link set "$INT_IFACE" up
        INTERNAL_NETWORK=$(echo "$INTERNAL_IP" | sed 's|\\.[0-9]*/|.0/|')
        ip route add "$INTERNAL_NETWORK" dev "$INT_IFACE" 2>/dev/null || true
        for _rr_net in "${RELAY_RETURN_NETWORKS[@]}"; do
            ip route replace "$_rr_net" via "$OOB_SWITCH_GW" \\
                dev "$INT_IFACE" 2>/dev/null || true
        done
    else
        echo "  WARNING: Could not find interface with MAC $INTERNAL_MAC"
    fi

    # ==========================================================================
    # KIND CLUSTER
    # ==========================================================================
    echo ">>> Creating Kind cluster..."
    kind delete cluster --name nvcm 2>/dev/null || true
    kind create cluster --name nvcm --config /opt/kind-config.yaml --wait 5m
    echo "  Kind cluster created"

    echo ">>> Setting up kubeconfig for nvcm..."
    mkdir -p /home/nvcm/.kube
    kind get kubeconfig --name nvcm > /home/nvcm/.kube/config
    chown -R nvcm:nvcm /home/nvcm/.kube

    # ==========================================================================
    # METALLB
    # ==========================================================================
    echo ">>> Installing MetalLB..."
    helm repo add metallb https://metallb.github.io/metallb 2>/dev/null || true
    helm repo update
    helm upgrade --install metallb metallb/metallb \\
        --namespace metallb-system \\
        --create-namespace \\
        --set frr-k8s.prometheus.serviceMonitor.enabled=false \\
        --wait

    kubectl wait --for=condition=ready pod -n metallb-system \\
        -l app.kubernetes.io/component=controller --timeout=120s

    KIND_SUBNET=$(docker network inspect kind \\
        -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null \\
        | grep -oE '([0-9]+\\.){3}[0-9]+/[0-9]+' | head -1)
    if [[ -n "$KIND_SUBNET" ]]; then
        KIND_PREFIX=$(echo "$KIND_SUBNET" | cut -d'.' -f1-2)
        METALLB_RANGE="${KIND_PREFIX}.255.200-${KIND_PREFIX}.255.220"
    else
        METALLB_RANGE="172.18.255.200-172.18.255.220"
    fi

    kubectl apply -f - <<METALLB_EOF
    apiVersion: metallb.io/v1beta1
    kind: IPAddressPool
    metadata:
      name: kind-pool
      namespace: metallb-system
    spec:
      addresses:
      - ${METALLB_RANGE}
    ---
    apiVersion: metallb.io/v1beta1
    kind: L2Advertisement
    metadata:
      name: kind-l2
      namespace: metallb-system
    METALLB_EOF

    echo "  MetalLB configured with range: $METALLB_RANGE"
    echo "$METALLB_RANGE" > /home/nvcm/.nvcm-metallb-range
    chown nvcm:nvcm /home/nvcm/.nvcm-metallb-range

    CONTROL_PLANE=$(kubectl get nodes \\
        -l node-role.kubernetes.io/control-plane \\
        -o jsonpath='{.items[0].metadata.name}')
    kubectl taint nodes "$CONTROL_PLANE" \\
        node-role.kubernetes.io/control-plane:NoSchedule- 2>/dev/null || true

    # IP forwarding
    echo ">>> Configuring IP forwarding..."
    grep -q "net.ipv4.ip_forward=1" /etc/sysctl.conf || \\
        echo "net.ipv4.ip_forward=1" >> /etc/sysctl.conf
    sysctl -w net.ipv4.ip_forward=1
    # Preserve device/relay source IPs through the Kind load balancers.
    # Remove the broad destination SNAT rule installed by older lab bootstraps;
    # Docker's source-scoped outbound masquerade rules remain in place.
    while iptables -t nat -C POSTROUTING -d 172.18.0.0/16 -j MASQUERADE \\
        2>/dev/null; do
        iptables -t nat -D POSTROUTING -d 172.18.0.0/16 -j MASQUERADE
    done

    # ==========================================================================
    # FRR (BGP peering with OOB switch)
    # ==========================================================================
    echo ">>> Installing FRR for BGP peering with OOB switch..."
    curl -s https://deb.frrouting.org/frr/keys.gpg \\
        | tee /usr/share/keyrings/frrouting.gpg >/dev/null
    FRRVER="frr-stable"
    echo "deb [signed-by=/usr/share/keyrings/frrouting.gpg] \\
        https://deb.frrouting.org/frr $(lsb_release -s -c) $FRRVER" \\
        | tee /etc/apt/sources.list.d/frr.list
    apt_install -qq frr frr-pythontools

    sed -i 's/^bgpd=no/bgpd=yes/' /etc/frr/daemons

    if [[ -n "${KIND_PREFIX:-}" ]]; then
        FRR_METALLB_PREFIX="${KIND_PREFIX}.255.0/24"
    else
        FRR_METALLB_PREFIX="172.18.255.0/24"
    fi

    BRIDGE_ID=$(docker network inspect kind \\
        -f '{{.Id}}' 2>/dev/null | cut -c1-12)
    # Admit only device service traffic from OOB to the lab VIP pool. Docker's
    # bridge isolation otherwise drops routed clients before they reach Kind.
    allow_lb_forwarding() {
        local table="$1"
        shift
        "$table" -C DOCKER-USER -i "$INT_IFACE" -o "br-${BRIDGE_ID}" "$@" -j ACCEPT \\
            2>/dev/null || \\
            "$table" -I DOCKER-USER -i "$INT_IFACE" -o "br-${BRIDGE_ID}" "$@" -j ACCEPT
    }
    allow_lb_forwarding iptables -m iprange --dst-range "$METALLB_RANGE" \\
        -p tcp -m multiport --dports 80,443,2222
    allow_lb_forwarding iptables -m iprange --dst-range "$METALLB_RANGE" -p udp --dport 67
    # IPv6 LB forwarding rules are inserted only for dual-stack labs.

    ip route add "$FRR_METALLB_PREFIX" dev "br-${BRIDGE_ID}" \\
        2>/dev/null || true

    __IPV6_ROUTES__
    cat > /etc/frr/frr.conf << FRREOF
    frr version 10
    frr defaults traditional
    hostname oob-mgmt-server
    log syslog informational
    service integrated-vtysh-config
    !
    ip prefix-list PL-METALLB seq 10 permit ${FRR_METALLB_PREFIX}
    ip prefix-list PL-METALLB seq 9999 deny any
    !
    route-map RM-EXPORT permit 10
     match ip address prefix-list PL-METALLB
    route-map RM-EXPORT deny 9999
    !
    __IPV6_FRR_POLICY__
    router bgp ${BGP_ASN}
     bgp router-id __ZTP_URL_HOST__
     no bgp ebgp-requires-policy
     neighbor ${OOB_SWITCH_GW} remote-as external
     !
     address-family ipv4 unicast
      redistribute kernel route-map RM-EXPORT
      neighbor ${OOB_SWITCH_GW} route-map RM-EXPORT out
     exit-address-family
    __IPV6_FRR_PEER__
    !
    FRREOF

    systemctl enable frr
    systemctl restart frr
    echo "  FRR BGP configured: ASN ${BGP_ASN}, neighbor ${OOB_SWITCH_GW}"
    echo "  Advertising ${FRR_METALLB_PREFIX}"

    # ==========================================================================
    # REFRESH KUBECONFIG FOR NVCM USER
    # ==========================================================================
    echo ">>> Setting up kubeconfig for nvcm..."
    mkdir -p /home/nvcm/.kube
    kind get kubeconfig --name nvcm > /home/nvcm/.kube/config
    chown -R nvcm:nvcm /home/nvcm/.kube

    # ==========================================================================
    # CLONE REPOSITORIES
    # ==========================================================================
    echo ">>> Ensuring /home/nvcm ownership..."
    chown nvcm:nvcm /home/nvcm

    echo ">>> Preparing repository workspace..."
    __CLONE_COMMANDS__

    # ==========================================================================
    # DONE
    # ==========================================================================
    echo ""
    echo "========================================"
    echo "  NVCM DSX Air Setup Complete!"
    echo "========================================"
    echo "Finished: $(date)"
    echo ""
    echo "Cluster status:"
    kubectl get nodes -o wide
    echo ""
    echo "Next step: run nv-config-manager-installer deploy"
    echo "  sudo KUBECONFIG=/home/nvcm/.kube/config uv run --python 3.13 \\\\"
    echo "    --directory /home/nvcm/nv-config-manager \\\\"
    echo "    --project /home/nvcm/nv-config-manager/installer \\\\"
    echo "    nv-config-manager-installer deploy /home/nvcm/nv-config-manager-install.yaml \\\\"
    echo "    --chart-dir /home/nvcm/nv-config-manager/deploy/helm \\\\"
    echo "    --kind-cluster nvcm \\\\"
    echo "    --install-envoy-gateway --install-cnpg-operator --install-cert-manager"
""")


def generate_kind_config(deploy_size: str, *, ipv6_enabled: bool = False) -> str:
    """Generate a single-node Kind cluster config.

    A single control-plane node avoids MetalLB L2 / pod affinity
    issues where traffic lands on a different node than the pod.
    """
    if deploy_size == "medium":
        mem_system = "2Gi"
        mem_kube = "2Gi"
        eviction = "memory.available<1Gi"
    else:
        mem_system = "1Gi"
        mem_kube = "1Gi"
        eviction = "memory.available<500Mi"

    cp_patch = (
        "kind: InitConfiguration\n"
        "nodeRegistration:\n"
        "  kubeletExtraArgs:\n"
        f"    system-reserved: cpu=50m,memory={mem_system}\n"
        f"    kube-reserved: cpu=50m,memory={mem_kube}\n"
        f"    eviction-hard: {eviction}\n"
    )

    port_mappings = [
        {"containerPort": 30080, "hostPort": 80, "protocol": "TCP"},
        {"containerPort": 30443, "hostPort": 443, "protocol": "TCP"},
    ]
    nodes: list[dict[str, Any]] = [
        {
            "role": "control-plane",
            "extraPortMappings": port_mappings,
            "kubeadmConfigPatches": [cp_patch],
        },
    ]

    config: dict[str, Any] = {
        "kind": "Cluster",
        "apiVersion": "kind.x-k8s.io/v1alpha4",
        "nodes": nodes,
    }
    if ipv6_enabled:
        config["networking"] = {
            "ipFamily": "dual",
            "podSubnet": "10.244.0.0/16,fd00:6e76:636d:10::/56",
            "serviceSubnet": "10.96.0.0/16,fd00:6e76:636d:20::/112",
        }
    return yaml.dump(
        config,
        Dumper=_BlockStyleDumper,
        default_flow_style=False,
        sort_keys=False,
    )


def generate_setup_script(
    *,
    deploy_size: str,
    git_token: str | None,
    config_manager_repo: str,
    config_manager_ref: str,
    internal_ip: str,
    internal_mac: str,
    site_name: str,
    oob_gateway: str | None,
    lb_allowed_prefixes: str,
    relay_return_networks: str,
    bgp_asn: str,
    clone_repository: bool = True,
    ipv6_enabled: bool = False,
) -> str:
    """Build the full OOB-server setup bash script from the template.

    Substitutes placeholder tokens in ``_SETUP_SCRIPT_TEMPLATE`` with
    concrete values so the script can run unattended via cloud-init.
    """

    def _quote_shell_words(words: str) -> str:
        return " ".join(shlex.quote(word) for word in words.split())

    git_token_username = _git_token_username(config_manager_repo, git_token)
    clone_repo = (
        _repo_url_without_credentials(config_manager_repo)
        if git_token_username
        else config_manager_repo
    )
    tokenless_clone = (
        f'su - nvcm -c "git clone -b {shlex.quote(config_manager_ref)}'
        f' {shlex.quote(clone_repo)} {shlex.quote(CONFIG_MANAGER_REMOTE_DIR)}"'
    )
    if not clone_repository:
        clone_lines = (
            f"install -d -o {NVCM_BOX_USER} -g {NVCM_BOX_USER} "
            f"{shlex.quote(CONFIG_MANAGER_REMOTE_DIR)}"
        )
    elif git_token_username:
        quoted_ref = shlex.quote(config_manager_ref)
        quoted_repo = shlex.quote(clone_repo)
        quoted_remote_dir = shlex.quote(CONFIG_MANAGER_REMOTE_DIR)
        clone_lines = textwrap.dedent(f"""\
            if [[ -s "$GIT_TOKEN_FILE" ]]; then
                git_credential_helper='!f() {{
                    echo username={git_token_username}
                    printf "password=%s\\n" "$(cat {GIT_TOKEN_FILE})"
                }}; f'
                git -c credential.helper="$git_credential_helper" \\
                    clone -b {quoted_ref} {quoted_repo} {quoted_remote_dir}
                rm -f "$GIT_TOKEN_FILE"
                chown -R nvcm:nvcm {quoted_remote_dir}
            else
                {tokenless_clone}
            fi
        """).rstrip()
    else:
        clone_lines = tokenless_clone

    script = _SETUP_SCRIPT_TEMPLATE
    ipv6_parts = {
        "__IPV6_ROUTES__": "\n".join(
            [
                'ip -6 route replace fd00:6e76:636d:18::ff00/120 dev "br-${BRIDGE_ID}"',
                "kind_ipv6_gateway=$(docker network inspect kind | jq -er "
                '\'.[0].IPAM.Config[] | select(.Subnet == "fd00:6e76:636d:18::/64") '
                '| .Gateway | select(type == "string" and length > 0)\') || { '
                "echo 'Cannot determine the kind network IPv6 gateway' >&2; exit 1; }",
                "for kind_node in $(kind get nodes --name nvcm); do",
                '    docker exec "$kind_node" ip -6 route replace fd00:6e76:636d::/48 via "$kind_ipv6_gateway"',
                "done",
            ]
        ),
        "__IPV6_FRR_POLICY__": "\n".join(
            [
                "ipv6 prefix-list PL-METALLB-V6 seq 10 permit fd00:6e76:636d:18::ff00/120",
                "ipv6 prefix-list PL-METALLB-V6 seq 9999 deny any",
                "route-map RM-EXPORT-V6 permit 10",
                " match ipv6 address prefix-list PL-METALLB-V6",
                "route-map RM-EXPORT-V6 deny 9999",
                "!",
            ]
        ),
        "__IPV6_FRR_PEER__": "\n".join(
            [
                " neighbor fd00:6e76:636d:1::1 remote-as external",
                " address-family ipv6 unicast",
                "  redistribute kernel route-map RM-EXPORT-V6",
                "  neighbor fd00:6e76:636d:1::1 activate",
                "  neighbor fd00:6e76:636d:1::1 route-map RM-EXPORT-V6 out",
                " exit-address-family",
            ]
        ),
    }
    for marker, content in ipv6_parts.items():
        script = script.replace(marker + "\n", content + "\n" if ipv6_enabled else "")
    script = script.replace("__GIT_TOKEN_FILE__", shlex.quote(GIT_TOKEN_FILE))
    script = script.replace("__DEPLOY_SIZE__", shlex.quote(deploy_size))
    script = script.replace("__INTERNAL_IP__", shlex.quote(internal_ip))
    script = script.replace("__INTERNAL_MAC__", shlex.quote(internal_mac))
    ztp_url_host = internal_ip.split("/")[0]
    script = script.replace("__ZTP_URL_HOST__", ztp_url_host)
    script = script.replace("__SITE_NAME__", site_name)
    script = script.replace("__CONFIG_MANAGER_NAMESPACE__", CONFIG_MANAGER_NAMESPACE)
    script = script.replace("__OOB_SWITCH_GW__", shlex.quote(oob_gateway or "UNSET"))
    script = script.replace("__LB_ALLOWED_PREFIXES__", _quote_shell_words(lb_allowed_prefixes))
    script = script.replace("__RELAY_RETURN_NETWORKS__", _quote_shell_words(relay_return_networks))
    script = script.replace("__BGP_ASN__", shlex.quote(bgp_asn))
    script = script.replace("__CLONE_COMMANDS__", clone_lines)
    return script


def generate_server_cloud_init(
    *,
    internal_mac: str,
    oob_ssh_password: str,
    git_token: str | None = None,
    config_manager_repo: str = "",
    config_manager_ref: str = "main",
    deploy_size: str = "medium",
    internal_ip: str,
    site_name: str,
    oob_gateway: str | None,
    lb_allowed_prefixes: str = "0.0.0.0/0",
    relay_return_networks: str = "",
    bgp_asn: str = "4266000000",
    local_config_manager_repo: bool = False,
    ipv6_enabled: bool = False,
) -> str:
    """Generate cloud-init user-data for the oob-mgmt-server.

    eth0 is the DSX Air exit interface (auto-DHCP by DSX Air, no config needed).
    eth1 is the internal OOB interface configured here with a static IP
    matched by MAC address.
    ``oob_ssh_password`` sets the ``nvcm`` account password for SSH access to
    the OOB management server.

    When *config_manager_repo* is supplied, or *local_config_manager_repo* is
    true, produces a full-setup cloud-init that installs all prerequisites and
    creates a Kind cluster with MetalLB. Remote repositories are cloned;
    local repositories are uploaded by the orchestrator after cloud-init.
    ``git_token`` is optional and is written to a root-only token file for
    private clones, keeping public GitHub clones tokenless by default.
    """
    netplan_yaml = yaml.dump(
        {
            "network": {
                "version": 2,
                "ethernets": {
                    "eth1-internal": {
                        "match": {"macaddress": internal_mac},
                        "dhcp4": False,
                        "addresses": [internal_ip]
                        + (["fd00:6e76:636d:1::2/64"] if ipv6_enabled else []),
                        "optional": True,
                    },
                },
            }
        },
        Dumper=_BlockStyleDumper,
        default_flow_style=False,
        sort_keys=False,
    )

    write_files: list[dict[str, Any]] = [
        {
            "path": "/etc/netplan/99-air-config.yaml",
            "permissions": "0600",
            "content": netplan_yaml,
        },
        {
            "path": "/etc/sudoers.d/99-nvcm-nopasswd",
            "content": "nvcm ALL=(ALL) NOPASSWD:ALL\n",
        },
    ]

    runcmd: list[list[str]] = [
        ["netplan", "apply"],
    ]

    if config_manager_repo or local_config_manager_repo:
        git_token_username = _git_token_username(config_manager_repo, git_token)
        setup_script = generate_setup_script(
            deploy_size=deploy_size,
            git_token=git_token,
            config_manager_repo=config_manager_repo,
            config_manager_ref=config_manager_ref,
            internal_ip=internal_ip,
            internal_mac=internal_mac,
            site_name=site_name,
            oob_gateway=oob_gateway,
            lb_allowed_prefixes=lb_allowed_prefixes,
            relay_return_networks=relay_return_networks,
            bgp_asn=bgp_asn,
            clone_repository=not local_config_manager_repo,
            ipv6_enabled=ipv6_enabled,
        )
        kind_config = generate_kind_config(deploy_size, ipv6_enabled=ipv6_enabled)
        if ipv6_enabled:
            setup_script = (
                setup_script.replace(
                    "kind create cluster --name nvcm",
                    "sysctl -w net.ipv6.conf.all.forwarding=1\n"
                    "if docker network inspect kind >/dev/null 2>&1; then\n"
                    "  if [ \"$(docker network inspect --format '{{.EnableIPv6}}' kind)\" != true ]; then\n"
                    "    echo 'Existing kind network lacks IPv6; recreate it before retrying' >&2\n"
                    "    exit 1\n"
                    "  fi\n"
                    "  subnets=$(docker network inspect --format '{{range .IPAM.Config}}{{.Subnet}} {{end}}' kind)\n"
                    '  case " $subnets " in\n'
                    "    *' fd00:6e76:636d:18::/64 '*) ;;\n"
                    "    *) echo 'Existing kind network has incompatible IPv6 subnet; recreate it before retrying' >&2; exit 1 ;;\n"
                    "  esac\n"
                    "else\n"
                    "  docker network create --driver bridge --ipv6 "
                    "--subnet 172.18.0.0/16 --subnet fd00:6e76:636d:18::/64 kind\n"
                    "fi\n"
                    "kind create cluster --name nvcm",
                )
                .replace(
                    "# IPv6 LB forwarding rules are inserted only for dual-stack labs.",
                    "allow_lb_forwarding ip6tables -d fd00:6e76:636d:18::ff00/120 "
                    "-p tcp -m multiport --dports 80,443,2222\n"
                    "allow_lb_forwarding ip6tables -d fd00:6e76:636d:18::ff00/120 "
                    "-p udp --dport 547",
                )
                .replace(
                    "  - ${METALLB_RANGE}",
                    "  - ${METALLB_RANGE}\n  - fd00:6e76:636d:18::ff00/120",
                )
            )

        if git_token_username:
            write_files.append(
                {
                    "path": GIT_TOKEN_FILE,
                    "owner": "root:root",
                    "permissions": "0600",
                    "content": (git_token or "").strip(),
                }
            )
        write_files.extend(
            [
                {
                    "path": "/opt/nvcm-setup.sh",
                    "owner": "root:root",
                    "permissions": "0700",
                    "content": setup_script,
                },
                {
                    "path": "/opt/kind-config.yaml",
                    "content": kind_config,
                },
            ]
        )
        runcmd.append(["bash", "/opt/nvcm-setup.sh"])

    cloud_config: dict[str, Any] = {
        "users": [
            {
                "name": NVCM_BOX_USER,
                "gecos": "NVCM Demo User",
                "groups": "sudo,adm",
                "shell": "/bin/bash",
                "lock_passwd": False,
            },
        ],
        "ssh_pwauth": True,
        "chpasswd": {
            "expire": False,
            "list": f"{NVCM_BOX_USER}:{oob_ssh_password}\n",
        },
        "write_files": write_files,
        "runcmd": runcmd,
    }

    return "#cloud-config\n" + yaml.dump(
        cloud_config,
        Dumper=_BlockStyleDumper,
        default_flow_style=False,
        sort_keys=False,
    )
