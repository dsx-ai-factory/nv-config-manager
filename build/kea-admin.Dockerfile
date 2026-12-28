# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# NVIDIA Config Manager - Kea Database Admin Image
# Build with: docker build -t nv-config-manager-kea-admin -f Dockerfile.kea-admin .
#
# This image uses the official ISC kea-admin tool for database initialization
# and upgrades. Using the official tool avoids licensing concerns and ensures
# compatibility with the Kea version in use.
#
# Reference: https://kea.readthedocs.io/en/kea-2.6.2/arm/admin.html
#
# NOTE: This image uses Ubuntu base instead of distroless because:
# - ISC kea-admin package requires apt/dpkg installation
# - Entrypoint shell script requires bash

FROM nvcr.io/nvidia/base/ubuntu:noble-20261120.1@sha256:83f1b064a50512287718d82b40a56aa22f8bf79d3031aa966cc82ae863bfa01d

ARG APT_MIRROR=""
ARG APT_MIRROR_GPG_KEY_URL=""

# Install kea-admin from ISC Cloudsmith repository
# The isc-kea-admin package contains the database administration tools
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
        postgresql-client && \
    { dpkg --compare-versions "$(dpkg-query -W -f='${Version}' ca-certificates)" ge 20260816ubuntu0.24.04.1 || \
        { echo "ca-certificates < 20260816ubuntu0.24.04.1" >&2; exit 1; }; } && \
    # Add ISC Cloudsmith repository for Kea 2.6
    bash /tmp/setup.kea.deb.sh && \
    rm /tmp/setup.kea.deb.sh && \
    # Install only the admin tools (not the full DHCP server)
    apt-get update && \
    apt-get install -y --no-install-recommends isc-kea-admin && \
    for package in libc6 libc-bin; do \
        dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$package")" ge 2.39-0ubuntu8.14 || \
            { echo "$package < 2.39-0ubuntu8.14" >&2; exit 1; }; \
    done && \
    # Cleanup
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy the entrypoint script
COPY build/kea-admin/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# Database initialization only requires config-file reads and network access.
USER 1000:1000

ENTRYPOINT ["/entrypoint.sh"]
