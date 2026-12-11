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
import { http, HttpResponse } from "msw";
import {
  DHCP_LEASES,
  DHCP_POOLS,
  DHCP_RESERVATIONS,
} from "@/mocks/data/dhcpData";

/** Each handler set owns its deletions; a browser reload restores the fixtures. */
export function createDhcpHandlers() {
  const cleared = new Set<string>();
  const now = Math.floor(Date.now() / 1000);
  const leases = DHCP_LEASES.map((lease, index) => ({
    ...lease,
    cltt: now - 600 + index * 60,
    expires_at: new Date(
      (now - 600 + index * 60 + lease.valid_lft) * 1000,
    ).toISOString(),
  }));
  const activeLeases = () => {
    const currentTime = Date.now();
    return leases.filter(
      (lease) =>
        !cleared.has(lease.ip_address) &&
        Date.parse(lease.expires_at) > currentTime,
    );
  };

  function collection<T extends object>(
    request: Request,
    rows: T[],
    key: string,
    searchFields: Array<keyof T>,
  ) {
    const query = new URL(request.url).searchParams;
    const search = (query.get("search") ?? "").trim().toLowerCase();
    const compactSearch = search.replaceAll(/[:.-]/g, "");
    const filtered = rows.filter((row) =>
      searchFields.some((field) => {
        const text = String(row[field] ?? "").toLowerCase();
        return (
          text.includes(search) ||
          (/^[0-9a-f]{12}$/.test(compactSearch) &&
            text.replaceAll(/[:.-]/g, "") === compactSearch)
        );
      }),
    );
    const offset = Math.max(0, Number(query.get("cursor")) || 0);
    const limit = Math.max(1, Number(query.get("limit")) || 100);
    return HttpResponse.json({
      [key]: filtered.slice(offset, offset + limit),
      total_count: filtered.length,
      next_cursor:
        offset + limit < filtered.length ? String(offset + limit) : null,
    });
  }

  // Match service paths so runtime DHCP_URL overrides work in development too.
  return [
    http.get("*/lease", ({ request }) =>
      collection(request, activeLeases(), "leases", [
        "ip_address", "hostname", "hw_address", "client_id", "duid", "subnet",
      ]),
    ),
    http.get("*/reservation", ({ request }) =>
      collection(request, DHCP_RESERVATIONS, "reservations", [
        "ip_address", "hostname", "identifier", "subnet",
      ]),
    ),
    http.get("*/pool", ({ request }) =>
      collection(request, DHCP_POOLS, "pools", ["subnet", "pool"]),
    ),
    http.get("*/summary", () =>
      HttpResponse.json({
        active_lease_count: activeLeases().length,
        reservation_count: DHCP_RESERVATIONS.length,
        pool_count: DHCP_POOLS.length,
      }),
    ),
    http.get("*/metrics", () =>
      HttpResponse.text(
        `nv_config_manager_dhcp_cache_last_refresh_timestamp_seconds{ip_version="4"} ${now - 240}\n`,
        { headers: { "Content-Type": "text/plain; version=0.0.4" } },
      ),
    ),
    http.delete("*/lease/:ip", ({ params }) => {
      const ip = String(params.ip);
      if (!activeLeases().some((lease) => lease.ip_address === ip)) {
        return HttpResponse.json(
          { detail: "Lease not found" },
          { status: 404 },
        );
      }
      cleared.add(ip);
      return new HttpResponse(null, { status: 204 });
    }),
  ];
}

export const dhcpHandlers = createDhcpHandlers();
