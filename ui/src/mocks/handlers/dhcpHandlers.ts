/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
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
  const activeLeases = () =>
    leases.filter((lease) => !cleared.has(lease.ip_address));

  function collection<T extends object>(
    request: Request,
    rows: T[],
    key: string,
  ) {
    const query = new URL(request.url).searchParams;
    const search = (query.get("search") ?? "").toLowerCase();
    const compactSearch = search.replaceAll(/[:.-]/g, "");
    const filtered = rows.filter((row) =>
      Object.values(row).some((value) => {
        const text = String(value ?? "").toLowerCase();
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
      collection(request, activeLeases(), "leases"),
    ),
    http.get("*/reservation", ({ request }) =>
      collection(request, DHCP_RESERVATIONS, "reservations"),
    ),
    http.get("*/pool", ({ request }) =>
      collection(request, DHCP_POOLS, "pools"),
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
