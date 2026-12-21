# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
"""Exercise the installed Config Store client inside the candidate Linux image."""

import asyncio
import http.client
import os
import select
import ssl
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from nv_config_manager_clients.config_store import ConfigStoreClient

HYBRID = "X25519MLKEM768"
CLASSICAL = "X25519"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/whoami":
            self.send_error(404)
            return
        body = b'{"user":"tls-fixture","roles":[]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(directory: Path) -> None:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = tls.maximum_version = ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain(directory / "cert.pem", directory / "key.pem")
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        print(server.server_port, flush=True)
        server.serve_forever()


def make_identity(directory: Path) -> None:
    # A trusted self-signed endpoint, valid only for this loopback fixture.
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Config Store test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    (directory / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (directory / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


def group_env(directory: Path, groups: str) -> dict[str, str]:
    # OpenSSL reads this at process startup. Only fixture peers and probes get
    # an override. The SDK under test inherits the reference image's policy.
    conf = directory / f"{groups}.cnf"
    conf.write_text(
        "openssl_conf = init\n[init]\nssl_conf = ssl\n[ssl]\nsystem_default = policy\n"
        f"[policy]\nGroups = {groups}\n"
    )
    return {**os.environ, "OPENSSL_CONF": str(conf)}


@contextmanager
def peer(directory: Path, groups: str) -> Iterator[int]:
    with subprocess.Popen(
        [sys.executable, __file__, "serve", str(directory)],
        env=group_env(directory, groups),
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdout is not None
        try:
            if not select.select([process.stdout], [], [], 10)[0]:
                raise TimeoutError(f"{groups} TLS peer did not start")
            line = process.stdout.readline()
            if not line:
                raise RuntimeError(f"{groups} TLS peer exited before listening")
            yield int(line)
        finally:
            process.terminate()


async def whoami(port: int, trust: str | bool) -> None:
    url = f"https://127.0.0.1:{port}"
    async with asyncio.timeout(10), ConfigStoreClient(url, "intended", url, verify=trust) as client:
        response = await client.whoami()
        if response["user"] != "tls-fixture":
            raise AssertionError("unexpected Config Store identity")


def probe(context: ssl.SSLContext, port: int) -> None:
    connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=5, context=context)
    try:
        connection.request("GET", "/whoami")
        response = connection.getresponse()
        response.read()
        if response.status != 200:
            raise AssertionError(f"unexpected fixture HTTP status {response.status}")
    finally:
        connection.close()


def check_peer_groups(directory: Path, allowed: int, forbidden: int) -> None:
    context = ssl.create_default_context(cafile=str(directory / "cert.pem"))
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    probe(context, allowed)
    try:
        probe(context, forbidden)
    except ssl.SSLError as error:
        if error.reason != "SSLV3_ALERT_HANDSHAKE_FAILURE":
            raise
    else:
        raise AssertionError("a single-group fixture accepted the opposite group")


async def check(directory: Path) -> None:
    make_identity(directory)
    cert = str(directory / "cert.pem")
    with peer(directory, HYBRID) as hybrid, peer(directory, CLASSICAL) as classical:
        for group, allowed, forbidden in (
            (HYBRID, hybrid, classical),
            (CLASSICAL, classical, hybrid),
        ):
            subprocess.run(
                [sys.executable, __file__, "probe", str(directory), str(allowed), str(forbidden)],
                env=group_env(directory, group),
                check=True,
                timeout=15,
            )
        await whoami(hybrid, cert)
        await whoami(classical, cert)
        try:
            await whoami(hybrid, True)
        except aiohttp.ClientConnectorCertificateError:
            pass
        else:
            raise AssertionError("Config Store trusted an unrelated certificate")
    with peer(directory, f"{HYBRID}:{CLASSICAL}") as mixed:
        await whoami(mixed, cert)
    print(
        f"Config Store TLS checks passed for hybrid, classical and mixed peers ({ssl.OPENSSL_VERSION})"
    )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        with TemporaryDirectory() as temp:
            asyncio.run(check(Path(temp)))
    elif sys.argv[1] == "serve":
        serve(Path(sys.argv[2]))
    elif sys.argv[1] == "probe":
        check_peer_groups(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
    else:
        raise SystemExit("expected serve or probe")
