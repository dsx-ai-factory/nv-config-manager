# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Refresh OAuth2 Proxy's public CA bundle while awaiting a patched upstream
# release: https://github.com/oauth2-proxy/oauth2-proxy/issues/3578.
# Version 7.15.6 also updates the Go toolchain and golang.org/x/net.
FROM debian:13.7@sha256:2dc419c6d7fe3dad0a2f9fd469c34cc90b0f9ba642d8fde837fe3d7d34a0e7f1 AS trust-source
ARG APT_MIRROR_DEBIAN=""
ARG APT_MIRROR_GPG_KEY_URL=""
COPY build/python-ca.py /tmp/python-ca.py
COPY build/configure-apt-mirror.sh /tmp/configure-apt-mirror.sh
RUN /tmp/configure-apt-mirror.sh "$APT_MIRROR_DEBIAN" "$APT_MIRROR_GPG_KEY_URL" debian && \
    apt-get update && \
    apt-get install --no-install-recommends -y ca-certificates python3 && \
    python3 /tmp/python-ca.py && \
    rm -rf /var/lib/apt/lists/*

# Rebuild the version-matched proxy until an upstream release includes the patched
# Go toolchain and dependency versions. The module embeds the same web assets as
# the upstream image.
FROM golang:1.26.12-alpine@sha256:d8fb4fff81351d1107e8cf6e1e542e556dcb78bb55e70631c65813e4a4e685dd AS proxy-builder
ARG OAUTH2_PROXY_VERSION=v7.15.6
WORKDIR /src
RUN go mod download github.com/oauth2-proxy/oauth2-proxy/v7@${OAUTH2_PROXY_VERSION} && \
    cp -R /go/pkg/mod/github.com/oauth2-proxy/oauth2-proxy/v7@${OAUTH2_PROXY_VERSION}/. . && \
    chmod -R u+w . && \
    go get golang.org/x/crypto@v0.60.0 \
        golang.org/x/net@v0.64.0 \
        golang.org/x/text@v0.44.0 && \
    CGO_ENABLED=0 go build -trimpath \
        -ldflags="-s -w -X github.com/oauth2-proxy/oauth2-proxy/v7/pkg/version.VERSION=${OAUTH2_PROXY_VERSION}" \
        -o /out/oauth2-proxy .

# This exact upstream image has only the combined CA bundle. The existing
# final-image trust audit checks the resulting image before publication.
FROM quay.io/oauth2-proxy/oauth2-proxy:v7.15.6@sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048
COPY --from=trust-source /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=proxy-builder /out/oauth2-proxy /bin/oauth2-proxy
# Match the non-root runtime identity enforced by the Helm deployment.
USER 65532:65532
