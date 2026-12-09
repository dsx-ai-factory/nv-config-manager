# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# NVIDIA Config Manager UI - Next.js Application
#
# Uses NVIDIA distroless Node.js image for minimal attack surface.
# Multi-stage build: deps/builder stages use the official Node.js image,
# runtime uses NVIDIA distroless.

# =============================================================================
# Dependencies stage - install npm packages
# =============================================================================
FROM docker.io/library/node:24.22.3-bookworm-slim@sha256:873f586f3794f52281bd039bf02c048a0be08fde619338f9941bad1eb6b34530 AS deps

WORKDIR /app

# Install dependencies based on the preferred package manager
# Note: Build context is ui/
COPY package.json package-lock.json* ./
RUN npm ci

# =============================================================================
# Builder stage - build the Next.js application
# =============================================================================
FROM deps AS builder
WORKDIR /app
COPY next-env.d.ts next.config.mjs postcss.config.mjs tailwind.config.ts tsconfig.json tsconfig.build.json ./
COPY public/ ./public/
COPY src/ ./src/

# Next.js telemetry disabled
ENV NEXT_TELEMETRY_DISABLED=1

RUN npm run build

# =============================================================================
# Runtime stage - NVIDIA distroless Node.js
# =============================================================================
FROM nvcr.io/nvidia/distroless/node:24-v4.2.1@sha256:51d7d06cba96c09730909a5209f9f9c6657d2474b0fea62efeadf0e43e4430c2 AS runner

WORKDIR /app

ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# Copy public assets
COPY --from=builder --chown=1000:1000 /app/public ./public

# Copy the standalone build output
COPY --from=builder --chown=1000:1000 /app/.next/standalone ./
COPY --from=builder --chown=1000:1000 /app/.next/static ./.next/static

USER nvs

EXPOSE 3000

ENV PORT=3000
ENV HOSTNAME="0.0.0.0"

CMD ["node", "server.js"]
