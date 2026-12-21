#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Inspect the exported CA store. Optional checks use the image's own runtime.
set -eu

usage() {
    echo "Usage: $0 IMAGE [--node|--check-config-store-tls]" >&2
    exit 2
}

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    usage
fi
runtime_check=${2:-}
if [ "$#" -eq 2 ]; then
    case "$runtime_check" in
        --node|--check-config-store-tls) ;;
        --config-store) runtime_check=--check-config-store-tls ;;
        *) usage ;;
    esac
fi

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
export_dir=$(mktemp -d)
container_id=""
cleanup() {
    if [ -n "$container_id" ]; then docker rm "$container_id" >/dev/null; fi
    rm -rf "$export_dir"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$1")
echo "Auditing $1 ($platform)"
container_id=$(docker create --platform "$platform" "$1" /unused)
mkdir -p "$export_dir/etc/ssl" "$export_dir/usr/share" "$export_dir/usr/local/share"
docker cp -L "$container_id:/etc/ssl/certs" "$export_dir/etc/ssl/certs"
# Include Go's other Linux trust paths and locally installed anchors.
# Follow source links so the audit sees the same contents as the image runtime.
# Only Docker's known missing-path error is optional; unknown errors fail closed.
for ca_path in /usr/share/ca-certificates /usr/local/share/ca-certificates \
    /etc/pki/tls/certs /etc/pki/tls/cacert.pem \
    /etc/pki/ca-trust/extracted/pem /etc/ssl/ca-bundle.pem /etc/ssl/cert.pem; do
    mkdir -p "$export_dir$(dirname "$ca_path")"
    if ! docker cp -L "$container_id:$ca_path" "$export_dir$ca_path" 2>"$export_dir/copy-error"; then
        case "$(cat "$export_dir/copy-error")" in
            *"Could not find the file $ca_path in container"*) ;;
            *) cat "$export_dir/copy-error" >&2; exit 1 ;;
        esac
    fi
done
uv run --no-project --python python3 python "$script_dir/python-ca.py" --directory "$export_dir"
if [ "$runtime_check" = --node ]; then
    docker run --rm --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges --platform "$platform" --entrypoint node "$1" \
        -p 'require("node:tls").rootCertificates.join("\n")' > "$export_dir/node-roots.pem"
    uv run --no-project --python python3 python "$script_dir/python-ca.py" --bundle "$export_dir/node-roots.pem"
    echo "$1: Node bundled CA store verified"
elif [ "$runtime_check" = --check-config-store-tls ]; then
    # Stream the test to the container so this also works with a remote Docker
    # daemon. Its TLS peers re-execute that file with separate OpenSSL configs.
    docker run --rm -i --network none --read-only --cap-drop ALL --platform "$platform" \
        --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,noexec,size=16m \
        --entrypoint /code/nv-config-manager/.venv/bin/python "$1" -c '
import os
import sys
from pathlib import Path
script = Path("/tmp/check_config_store_image_tls.py")
script.write_bytes(sys.stdin.buffer.read())
os.execl(sys.executable, sys.executable, script)
' < "$script_dir/../ci/tests/check_config_store_image_tls.py"
fi
echo "$1: system CA bundle and individual trust anchors verified"
