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
"""Exercise IPv4 DORA through the lab load balancer as a synthetic relay."""

from __future__ import annotations

import argparse
import ipaddress
import json
import secrets
import socket
import struct

MAGIC = bytes.fromhex("63825363")
MAC = bytes.fromhex("020000000601")


def packet(transaction: bytes, relay: str, message_type: int, extra: bytes = b"") -> bytes:
    header = struct.pack(
        "!BBBB4sHH4s4s4s4s16s64s128s",
        1,
        1,
        6,
        1,
        transaction,
        0,
        0,
        bytes(4),
        bytes(4),
        bytes(4),
        ipaddress.IPv4Address(relay).packed,
        MAC.ljust(16, b"\x00"),
        bytes(64),
        bytes(128),
    )
    return header + MAGIC + bytes([53, 1, message_type, 61, 7, 1]) + MAC + extra + b"\xff"


def parse_options(data: bytes) -> dict[int, bytes]:
    result = {}
    while data:
        code = data[0]
        data = data[1:]
        if code == 255:
            break
        if code == 0:
            continue
        if not data or len(data) < data[0] + 1:
            raise ValueError("Truncated DHCP option")
        length = data[0]
        result[code] = data[1 : length + 1]
        data = data[length + 1 :]
    return result


def exchange(sock: socket.socket, server: str, request: bytes, expected_type: int) -> bytes:
    for _ in range(3):
        sock.sendto(request, (server, 67))
        try:
            data, _ = sock.recvfrom(4096)
        except TimeoutError:
            continue
        if len(data) < 240 or data[0] != 2 or data[4:8] != request[4:8] or data[236:240] != MAGIC:
            continue
        if parse_options(data[240:]).get(53) != bytes([expected_type]):
            raise ValueError("Unexpected DHCP message type")
        return data
    raise TimeoutError(f"No DHCP type {expected_type} response from {server}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, type=ipaddress.IPv4Address)
    parser.add_argument("--relay", default="10.100.1.2", type=ipaddress.IPv4Address)
    parser.add_argument("--expected-ip", default="10.100.1.101", type=ipaddress.IPv4Address)
    args = parser.parse_args()
    transaction = secrets.token_bytes(4)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(5)
        sock.bind((str(args.relay), 67))
        offer = exchange(sock, str(args.server), packet(transaction, str(args.relay), 1), 2)
        server_id = parse_options(offer[240:])[54]
        extra = bytes([50, 4]) + offer[16:20] + bytes([54, 4]) + server_id
        ack = exchange(sock, str(args.server), packet(transaction, str(args.relay), 3, extra), 5)
    address = str(ipaddress.IPv4Address(ack[16:20]))
    if address != str(args.expected_ip):
        raise ValueError(f"Expected {args.expected_ip}, received {address}")
    print(
        json.dumps(
            {"exchange": ["Discover", "Offer", "Request", "Ack"], "address": address}, indent=2
        )
    )


if __name__ == "__main__":
    main()
