# syntax=docker/dockerfile:1.7
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# NVIDIA Config Manager Nautobot Dockerfile - Pared down version for external customers
#
# Uses NVIDIA distroless Python image for minimal attack surface.
#
# TROUBLESHOOTING:
# Distroless images have no shell. To debug, use ephemeral debug containers:
#   kubectl debug -it <pod-name> --image=busybox --target=nautobot

# =============================================================================
# Builder stage - use official uv image with Python
# =============================================================================
FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim@sha256:4f5d923c9dcea037f57bda425dd209f3ec643da2f0b74227f68d09dab0b3bb36 AS builder

# Use the emSign remediation release instead of the base image's bundled uv.
COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /uvx /usr/local/bin/

ARG APT_MIRROR_DEBIAN=""
ARG APT_MIRROR_GPG_KEY_URL=""

# Install build dependencies for native extensions + git (required by Nautobot's GitPython)
COPY --from=scripts configure-apt-mirror.sh python-ca.py /tmp/
RUN set -eux; \
    /tmp/configure-apt-mirror.sh "$APT_MIRROR_DEBIAN" "$APT_MIRROR_GPG_KEY_URL" debian && \
    apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    g++ \
    gcc \
    git=1:2.39.5-0+deb12u3 \
    libffi-dev \
    libjpeg-dev \
    libldap2-dev \
    libpq-dev \
    libsasl2-dev \
    libssl-dev \
    libxml2-dev \
    libxslt1-dev \
    zlib1g-dev && \
    python /tmp/python-ca.py && \
    uv pip install --system 'pip>=26.2.2' && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /opt/nautobot
ARG NAUTOBOT_APP_OVERLAYS_VERSION=""
ARG NAUTOBOT_NV_CONFIG_MANAGER_VERSION=""

# Copy configuration and dependencies
# Note: Build context is components/nautobot/
COPY pyproject.toml uv.lock /opt/nautobot/
COPY nautobot-app-overlays/pyproject.toml nautobot-app-overlays/README.md nautobot-app-overlays/hatch_build.py /opt/nautobot/nautobot-app-overlays/
COPY --from=nvcm-source /LICENSE /opt/nautobot/nautobot-app-overlays/LICENSE
COPY nautobot-app-overlays/nautobot_app_overlays/ /opt/nautobot/nautobot-app-overlays/nautobot_app_overlays/
COPY nautobot-nv-config-manager/pyproject.toml nautobot-nv-config-manager/README.md /opt/nautobot/nautobot-nv-config-manager/
COPY nautobot-nv-config-manager/nv_config_manager/ /opt/nautobot/nautobot-nv-config-manager/nv_config_manager/
COPY nautobot_config.py /opt/nautobot/nautobot_config.py
COPY nv_config_manager_jobs /opt/nautobot/jobs/nv_config_manager_jobs
COPY nv_config_manager_auth /opt/nautobot/nv_config_manager_auth

# Create venv and install dependencies (--no-editable ensures packages are in site-packages).
# Refresh local path packages so the shared BuildKit cache cannot reuse wheels built from older source.
RUN uv venv /opt/nautobot/.venv
RUN --mount=type=cache,id=nvcm-uv-cache,target=/root/.cache/uv \
    set -eux; \
    if [ -n "$NAUTOBOT_APP_OVERLAYS_VERSION" ]; then \
        export SETUPTOOLS_SCM_PRETEND_VERSION="$NAUTOBOT_APP_OVERLAYS_VERSION"; \
        export SETUPTOOLS_SCM_PRETEND_VERSION_FOR_NAUTOBOT_APP_OVERLAYS="$NAUTOBOT_APP_OVERLAYS_VERSION"; \
    fi; \
    if [ -n "$NAUTOBOT_NV_CONFIG_MANAGER_VERSION" ]; then \
        export SETUPTOOLS_SCM_PRETEND_VERSION="$NAUTOBOT_NV_CONFIG_MANAGER_VERSION"; \
        export SETUPTOOLS_SCM_PRETEND_VERSION_FOR_NAUTOBOT_NV_CONFIG_MANAGER="$NAUTOBOT_NV_CONFIG_MANAGER_VERSION"; \
    fi; \
    uv sync --frozen --no-dev --no-editable \
        --refresh-package nautobot-app-overlays \
        --refresh-package nautobot-nv-config-manager

RUN mkdir -p /opt/nautobot/static \
    /opt/nautobot/media \
    /opt/nautobot/media/devicetype-images \
    /opt/nautobot/media/image-attachments \
    /opt/nautobot/git \
    /opt/nautobot/.cache \
    /prom_cache && \
    chmod -R a+rX /opt/nautobot/.venv /opt/nautobot/nautobot_config.py /opt/nautobot/nv_config_manager_auth

# =============================================================================
# Runtime stage - NVIDIA distroless Python
# =============================================================================
FROM nvcr.io/nvidia/distroless/python:3.11-v4.2.1@sha256:3b342e1e55d104be799172d1d706345f3e28088546d806e64cb7d3a135533c90

# Replace the pinned runtime's trust store, including hashed certificate paths.
# Copying only the bundle would leave distrusted roots reachable through capath.
USER 0:0
COPY --from=scripts python-ca.py /tmp/python-ca.py
RUN ["python", "/tmp/python-ca.py", "--reset"]
COPY --from=builder /etc/ssl/certs/ /etc/ssl/certs/
COPY --from=builder /usr/share/ca-certificates/ /usr/share/ca-certificates/
# Check the actual runtime bundle, including the affected cross-sign trust anchor.
RUN ["python", "/tmp/python-ca.py"]

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV NAUTOBOT_ROOT=/opt/nautobot
ENV NAUTOBOT_CONFIG=/opt/nautobot/nautobot_config.py
# Prometheus multiprocess mode. These variables only enable multiprocess mode and
# name the shared metrics directory -- they do not themselves create a registry.
# The /metrics handler must still build an isolated CollectorRegistry and register
# a MultiProcessCollector on it; Nautobot core already does this when either
# spelling is set (NautobotMetricsView, nautobot/core/views/__init__.py), so no
# application-side change is needed. That per-request registry uses
# auto_describe=False, so register() never calls collect() while holding the
# non-reentrant registry lock that deadlocks the first /metrics scrape against the
# global REGISTRY, and metrics aggregate across all uWSGI workers. Nautobot accepts
# either spelling; the stock Nautobot image bakes the lower-case one, so both are set.
ENV prometheus_multiproc_dir=/prom_cache
ENV PROMETHEUS_MULTIPROC_DIR=/prom_cache

WORKDIR /opt/nautobot

# Copy virtual environment and application
COPY --from=builder /opt/nautobot/.venv /opt/nautobot/.venv
COPY --from=builder /opt/nautobot/nautobot_config.py /opt/nautobot/nautobot_config.py
COPY --from=builder /opt/nautobot/nv_config_manager_auth /opt/nautobot/nv_config_manager_auth
COPY --from=builder --chown=root:root --chmod=0755 /opt/nautobot/static /opt/nautobot/static
COPY --from=builder --chown=1000:1000 /opt/nautobot/media /opt/nautobot/media
COPY --from=builder --chown=1000:1000 /opt/nautobot/git /opt/nautobot/git
# Writable dir for prometheus_client multiprocess metric files (see ENV above).
COPY --from=builder --chown=1000:1000 /prom_cache /prom_cache
COPY --from=builder --chown=root:root --chmod=0755 /opt/nautobot/jobs /opt/nautobot/jobs
COPY --from=builder --chown=1000:1000 /opt/nautobot/.cache /opt/nautobot/.cache

# Copy required shared libraries for native extensions (psycopg2, ldap, xml, etc.)
COPY --from=builder /usr/lib/*-linux-gnu/libpq.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/libxml2.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/libxslt.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/libexslt.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/libldap*.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/liblber*.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/libsasl2.so* /usr/lib/
COPY --from=builder /usr/lib/*-linux-gnu/libjpeg.so* /usr/lib/

# Copy git + git-core + templates.
COPY --from=builder /usr/bin/git /usr/bin/git
COPY --from=builder /usr/lib/git-core /usr/lib/git-core
COPY --from=builder /usr/share/git-core /usr/share/git-core

# Copy git HTTPS runtime dependency chain 
COPY --from=builder /lib/*-linux-gnu/libbrotlicommon.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libbrotlidec.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libcom_err.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libcrypto.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libcurl-gnutls.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libffi.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libgmp.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libgnutls.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libgssapi_krb5.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libhogweed.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libidn2.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libk5crypto.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libkeyutils.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libkrb5.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libkrb5support.so* /usr/lib/

COPY --from=builder /lib/*-linux-gnu/libnettle.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libnghttp2.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libp11-kit.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libpcre2-8.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libpsl.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/librtmp.so* /usr/lib/

COPY --from=builder /lib/*-linux-gnu/libssh2.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libtasn1.so* /usr/lib/
COPY --from=builder /lib/*-linux-gnu/libunistring.so* /usr/lib/
# Use the runtime's security-patched libz.so.1 instead of the builder's copy.
COPY --from=builder /lib/*-linux-gnu/libzstd.so* /usr/lib/

## The following dependencies are required by git HTTPS but are already covered by an earlier COPY statement
# COPY --from=builder /lib/*-linux-gnu/libsasl2.so* /usr/lib/
# COPY --from=builder /lib/*-linux-gnu/liblber-2.5.so* /usr/lib/
# COPY --from=builder /lib/*-linux-gnu/libldap-2.5.so* /usr/lib/

# Set PATH to include the venv executables
ENV PATH="/opt/nautobot/.venv/bin:$PATH"

USER nvs

# Expose Nautobot port
EXPOSE 8080

# Default command - can be overridden
CMD ["nautobot-server", "runserver", "0.0.0.0:8080"]
