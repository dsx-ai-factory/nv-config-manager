# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# Accepts a desired Nautobot version as build argument, default to 2.4.5
ARG NAUTOBOT_VER="2.4.5"

# Accepts a desired Python version as build argument, default to 3.11
ARG PYTHON_VER="3.11"

# Retrieve published development image of Nautobot base which should include most CI dependencies
FROM ghcr.io/nautobot/nautobot-dev:${NAUTOBOT_VER}-py${PYTHON_VER}

# Runtime argument and environment setup
ARG NAUTOBOT_ROOT=/opt/nautobot
ENV NAUTOBOT_ROOT=${NAUTOBOT_ROOT}

COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /uvx /usr/local/bin/

WORKDIR /source

# Copy package metadata first; this image installs from pyproject.toml.
COPY pyproject.toml /source/

# Copy only the package inputs required for the editable install.
COPY README.md hatch_build.py /source/

# Keep the root license available when Compose bind-mounts /source.
COPY --from=nvcm-source /LICENSE /LICENSE
COPY nautobot_app_overlays/ /source/nautobot_app_overlays/

# Install dependencies
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --system --group dev -r pyproject.toml -e .

# Copy the nautobot_config.py file
COPY development/nautobot_config.py ${NAUTOBOT_ROOT}/nautobot_config.py

# Copy the entrypoint script for installing local plugins
COPY development/entrypoint.sh /opt/entrypoint.sh
RUN chmod +x /opt/entrypoint.sh

USER nautobot
