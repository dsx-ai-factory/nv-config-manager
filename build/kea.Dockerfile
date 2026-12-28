# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# NVIDIA Config Manager - KEA DHCP Server Image
# Build with: docker build -t nv-config-manager-kea -f Dockerfile.kea .
# This image contains the ISC Kea DHCP4 server with Stork agent for monitoring
#
# NOTE: This image uses Ubuntu base instead of distroless because:
# - ISC Kea packages require apt/dpkg installation
# - Supervisor is needed for process management (kea-dhcp4 + stork-agent)
# - Stork agent requires shell scripts and dynamic configuration

FROM nvcr.io/nvidia/base/ubuntu:noble-20261120.1@sha256:83f1b064a50512287718d82b40a56aa22f8bf79d3031aa966cc82ae863bfa01d

ARG APT_MIRROR=""
ARG APT_MIRROR_GPG_KEY_URL=""

# Install dependencies, Kea DHCP4, and create kea user
COPY --from=scripts configure-apt-mirror.sh /tmp/configure-apt-mirror.sh
COPY build/setup.kea.deb.sh /tmp/setup.kea.deb.sh
RUN set -eux; \
    /tmp/configure-apt-mirror.sh "$APT_MIRROR" "$APT_MIRROR_GPG_KEY_URL" ubuntu && \
    apt-get update && apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        gnupg \
        supervisor && \
    { dpkg --compare-versions "$(dpkg-query -W -f='${Version}' ca-certificates)" ge 20260816ubuntu0.24.04.1 || \
        { echo "ca-certificates < 20260816ubuntu0.24.04.1" >&2; exit 1; }; } && \
    # Add ISC Cloudsmith repository for Kea 2.6
    bash /tmp/setup.kea.deb.sh && \
    rm /tmp/setup.kea.deb.sh && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        isc-kea-ctrl-agent \
        isc-kea-dhcp4 \
        isc-kea-hooks && \
    for package in libc6 libc-bin; do \
        dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$package")" ge 2.39-0ubuntu8.14 || \
            { echo "$package < 2.39-0ubuntu8.14" >&2; exit 1; }; \
    done && \
    { dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libexpat1)" ge 2.6.1-2ubuntu0.10 || \
        { echo "libexpat1 < 2.6.1-2ubuntu0.10" >&2; exit 1; }; } && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    # Create the kea group and user if they don't exist
    { getent group kea >/dev/null || groupadd -r kea; } && \
    { id -u kea >/dev/null 2>&1 || useradd -r -g kea kea; }

# Install Stork agent (upstream 2.6.2 includes patched Go dependencies)
COPY build/setup.stork.deb.sh /tmp/setup.stork.deb.sh
RUN bash /tmp/setup.stork.deb.sh && \
    apt-get install -y --no-install-recommends isc-stork-agent=2.6.2* && \
    rm /tmp/setup.stork.deb.sh && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy supervisor and kea configuration. Keep this explicit list in sync with build/kea/.
COPY build/kea/etc/kea/kea-ctrl-agent.conf /etc/kea/kea-ctrl-agent.conf
COPY build/kea/etc/kea/kea-dhcp4.conf /etc/kea/kea-dhcp4.conf
COPY build/kea/etc/supervisor/supervisord.conf /etc/supervisor/supervisord.conf
COPY build/kea/etc/supervisor/conf.d/kea-ctrl-agent.conf /etc/supervisor/conf.d/kea-ctrl-agent.conf
COPY build/kea/etc/supervisor/conf.d/kea-dhcp4.conf /etc/supervisor/conf.d/kea-dhcp4.conf
COPY build/kea/etc/supervisor/conf.d/stork-agent.conf /etc/supervisor/conf.d/stork-agent.conf

# Ensure kea and supervisor directories exist with correct permissions
# Update hooks library path for architecture (Ubuntu uses arch-specific paths like
# /usr/lib/aarch64-linux-gnu/kea/hooks or /usr/lib/x86_64-linux-gnu/kea/hooks)
RUN mkdir -p /var/run/kea /var/log/kea /var/lib/kea /var/log/supervisor && \
    chown -R kea:kea /var/run/kea /var/log/kea /var/lib/kea /etc/kea && \
    chmod 644 /etc/kea/kea-dhcp4.conf /etc/kea/kea-ctrl-agent.conf && \
    KEA_HOOKS_PATH=$(ls -d /usr/lib/*/kea/hooks 2>/dev/null | head -1) && \
    sed -i "s|/usr/lib/kea/hooks|${KEA_HOOKS_PATH}|g" /etc/kea/kea-dhcp4.conf

# Expose ports: DHCP (67/UDP), Kea Control Agent (8000/TCP), Stork Agent (9457/TCP)
EXPOSE 67/udp 8000 9457

# Start supervisord which manages kea-dhcp4 and stork-agent
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/supervisord.conf"]
