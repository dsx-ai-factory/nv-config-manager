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
"""Run a DHCPv6 SARR exchange through a unicast load balancer as a test relay.

Run as root on oob-mgmt-server while no other relay owns UDP 547. The link
address selects the synthetic Nautobot subnet. This tests the DHCP data plane;
it does not configure a local interface or claim to test Cumulus factory ZTP.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import secrets
import socket
import struct
import time
from collections.abc import Iterator


def option(code: int, value: bytes) -> bytes:
    return struct.pack("!HH", code, len(value)) + value


def options(packet: bytes) -> Iterator[tuple[int, bytes]]:
    while packet:
        if len(packet) < 4:
            raise ValueError("Truncated DHCPv6 option header")
        code, length = struct.unpack("!HH", packet[:4])
        if len(packet) < length + 4:
            raise ValueError("Truncated DHCPv6 option value")
        yield code, packet[4 : 4 + length]
        packet = packet[4 + length :]


def check_status(packet: bytes) -> None:
    for code, value in options(packet):
        if code == 13 and (len(value) < 2 or value[:2] != b"\x00\x00"):
            raise ValueError(f"DHCPv6 server rejected the request: {value.hex()}")


def exchange(
    sock: socket.socket, server: str, relay_header: bytes, message: bytes, expected: int
) -> bytes:
    for _ in range(3):
        sock.sendto(relay_header + option(9, message), (server, 547))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            sock.settimeout(max(0.01, deadline - time.monotonic()))
            try:
                packet, _ = sock.recvfrom(65535)
            except TimeoutError:
                break
            if len(packet) < 34 or packet[0] != 13:
                continue
            inner = dict(options(packet[34:])).get(9, b"")
            if len(inner) < 4 or inner[1:4] != message[1:4]:
                continue
            if inner[0] != expected:
                raise ValueError(f"Expected DHCPv6 type {expected}, received {inner[0]}")
            check_status(inner[4:])
            return inner
    raise TimeoutError(f"No DHCPv6 type {expected} response from {server}")


def run(server: str, link_address: str, duid: bytes, expected_ip: str) -> dict[str, object]:
    transaction_id = secrets.token_bytes(3)
    relay_header = (
        b"\x0c\x00"
        + ipaddress.IPv6Address(link_address).packed
        + ipaddress.IPv6Address("fe80::2").packed
    )
    client_id = option(1, duid)
    ia_na = option(3, struct.pack("!III", 1, 0, 0))
    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as sock:
        sock.bind((link_address, 547))
        advertise = exchange(
            sock, server, relay_header, b"\x01" + transaction_id + client_id + ia_na, 2
        )
        advertised_options = dict(options(advertise[4:]))
        offered_ia = advertised_options[3]
        check_status(offered_ia[12:])
        request = (
            b"\x03"
            + transaction_id
            + client_id
            + option(2, advertised_options[2])
            + option(3, offered_ia)
        )
        reply = exchange(sock, server, relay_header, request, 7)
    lease_ia = dict(options(reply[4:]))[3]
    check_status(lease_ia[12:])
    addresses = [
        str(ipaddress.IPv6Address(value[:16]))
        for code, value in options(lease_ia[12:])
        if code == 5 and len(value) >= 24
    ]
    expected_ip = str(ipaddress.IPv6Address(expected_ip))
    if expected_ip not in addresses:
        raise ValueError(f"Expected {expected_ip}, received {addresses}")
    return {
        "server": server,
        "duid": duid.hex(":"),
        "exchange": ["Solicit", "Advertise", "Request", "Reply"],
        "addresses": addresses,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, type=ipaddress.IPv6Address)
    parser.add_argument("--link-address", required=True, type=ipaddress.IPv6Address)
    parser.add_argument(
        "--duid", required=True, help="Colon-separated hex DUID matching the Nautobot reservation"
    )
    parser.add_argument("--expected-ip", required=True, type=ipaddress.IPv6Address)
    args = parser.parse_args()
    print(
        json.dumps(
            run(
                str(args.server),
                str(args.link_address),
                bytes.fromhex(args.duid.replace(":", "")),
                str(args.expected_ip),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
