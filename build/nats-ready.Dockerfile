# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# NVIDIA Config Manager - NATS Ready Check
#
# Uses NVIDIA distroless Go image for minimal attack surface.
# Multi-stage build: builder compiles the binary on Ubuntu, runtime uses distroless.

# =============================================================================
# Builder stage - compile the Go binary
# =============================================================================
FROM nvcr.io/nvidia/base/ubuntu:noble-20261120.1@sha256:83f1b064a50512287718d82b40a56aa22f8bf79d3031aa966cc82ae863bfa01d AS builder

ARG APT_MIRROR=""
ARG APT_MIRROR_GPG_KEY_URL=""

# Official SHA256 checksums from https://go.dev/dl/
ARG GO_VERSION=1.27.5
ARG GO_SHA256_AMD64=174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91
ARG GO_SHA256_ARM64=6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb

# Install Go with checksum verification
COPY --from=scripts configure-apt-mirror.sh /tmp/configure-apt-mirror.sh
RUN set -eux; \
    /tmp/configure-apt-mirror.sh "$APT_MIRROR" "$APT_MIRROR_GPG_KEY_URL" ubuntu && \
    apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl && \
    { dpkg --compare-versions "$(dpkg-query -W -f='${Version}' ca-certificates)" ge 20260816ubuntu0.24.04.1 || \
        { echo "ca-certificates < 20260816ubuntu0.24.04.1" >&2; exit 1; }; } && \
    ARCH=$(dpkg --print-architecture) && \
    TARBALL="go${GO_VERSION}.linux-${ARCH}.tar.gz" && \
    if [ "$ARCH" = "amd64" ]; then EXPECTED="$GO_SHA256_AMD64"; \
    elif [ "$ARCH" = "arm64" ]; then EXPECTED="$GO_SHA256_ARM64"; \
    else echo "Unsupported architecture: $ARCH" >&2; exit 1; fi && \
    curl -fsSL -o /tmp/${TARBALL} "https://go.dev/dl/${TARBALL}" && \
    echo "${EXPECTED}  /tmp/${TARBALL}" | sha256sum -c - && \
    tar -C /usr/local -xzf /tmp/${TARBALL} && \
    rm /tmp/${TARBALL} && \
    rm -rf /var/lib/apt/lists/*

ENV PATH="/usr/local/go/bin:$PATH"
ENV CGO_ENABLED=0

# Note: Build context is components/nats-ready/
WORKDIR /build
COPY go.mod go.sum ./
COPY cmd/nats-ready/ ./cmd/nats-ready/
COPY internal/nats-ready/ ./internal/nats-ready/

# Build static binary
RUN go build -ldflags="-s -w" -o bin/nats-ready ./cmd/nats-ready

# =============================================================================
# Runtime stage - NVIDIA distroless Go image (minimal, no shell)
# =============================================================================
FROM nvcr.io/nvidia/distroless/go:v4.2.6@sha256:f3b845a60f1ccccffb8e13b05b89e8c9a7dd0d785a6295a7654f56106da0fce8

COPY --from=builder /build/bin/nats-ready /nats-ready
USER nvs
ENTRYPOINT ["/nats-ready"]
