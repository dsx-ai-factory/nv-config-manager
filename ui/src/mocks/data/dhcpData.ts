/*
 * SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import type { DhcpLease, DhcpReservation, DhcpPool } from "@/types/dhcp.types";

// Shared dashboard fixtures, originally defined in tests/e2e/shared/apiMocks.ts.
export const DHCP_LEASES: DhcpLease[] = [
  {
    ip_address: "10.0.0.10",
    hostname: "leaf-01",
    hw_address: "02:00:00:00:00:10",
    subnet: "10.0.0.0/24",
    state: 0,
    cltt: 1783700000,
    valid_lft: 7200,
    expires_at: "2026-07-10T18:00:00Z",
  },
  {
    ip_address: "10.0.0.11",
    hostname: "leaf-02",
    client_id: "01:02:03:04:05",
    subnet: null,
    state: 0,
    cltt: 1783700300,
    valid_lft: 7200,
    expires_at: "2026-07-10T18:05:00Z",
  },
];

export const DHCP_RESERVATIONS: DhcpReservation[] = [
  {
    ip_address: "10.0.0.2",
    hostname: "spine-01",
    identifier_type: "hw-address",
    identifier: "02:00:00:00:00:01",
  },
  {
    ip_address: "10.0.0.3",
    hostname: "spine-02",
    identifier_type: "client-id",
    identifier: "01:02:03:04",
    subnet: "10.0.0.0/24",
  },
];

export const DHCP_POOLS: DhcpPool[] = [
  {
    subnet: "10.0.0.0/24",
    pool: "10.0.0.10-10.0.0.19",
  },
];
