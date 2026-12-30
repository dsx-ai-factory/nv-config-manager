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
import { setupServer } from "msw/node";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { createConfigStoreHandlers } from "@/mocks/handlers/configStoreHandlers";
import { createDhcpHandlers } from "@/mocks/handlers/dhcpHandlers";
import { createHash } from "node:crypto";
import type { ConfigFile } from "@/types/config-store.types";

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
beforeEach(() =>
  server.resetHandlers(...createConfigStoreHandlers(), ...createDhcpHandlers()),
);
afterAll(() => server.close());
const get = async (path: string) => {
  const response = await fetch(`http://localhost:9000${path}`);
  expect(response.status).toBe(200);
  return response.json();
};

it("browses both config types and keeps file, history and diff responses consistent", async () => {
  const devices = await get("/v1/admin/devices/search");
  expect(devices).toHaveLength(3);
  expect(await get("/v1/admin/devices/search?q=LEAF")).toMatchObject([
    { name: "leaf-001" },
  ]);
  expect(
    await get("/v1/admin/devices/search?include_inactive=true"),
  ).toHaveLength(4);
  for (const fileType of ["intended", "backup"]) {
    const files = await get(
      `/v1/config/device/device-uuid-2?file_type=${fileType}`,
    );
    expect(files).toHaveLength(3);
    const latest = files.reduce((left: ConfigFile, right: ConfigFile) =>
      left.created_at > right.created_at ? left : right,
    );
    expect(
      (await get(`/v1/admin/devices/search?file_type=${fileType}&q=leaf`))[0],
    ).toMatchObject({
      latest_update: latest.created_at,
      latest_author: latest.author,
      latest_message: latest.commit_message,
    });
    for (const file of files) {
      expect(file.file_type).toBe(fileType);
      expect(file.device.name).toBe("leaf-001");
      expect(file.content_hash).toBe(
        createHash("sha256").update(file.content).digest("hex"),
      );
      const path = `/v1/config/device-uuid-2/${file.filename}`;
      expect(await get(`${path}?file_type=${fileType}`)).toEqual(file);
      const history = await get(`${path}/versions?file_type=${fileType}`);
      expect(history.versions[0].version).toBe(file.version);
      const old = await get(`${path}?file_type=${fileType}&version=1`);
      const diff = await get(
        `${path}/diff?file_type=${fileType}&from_version=1&to_version=${file.version}`,
      );
      expect(diff.old_content).toBe(old.content);
      expect(diff.new_content).toBe(file.content);
      expect(diff.diff).toContain(`+++ b/${file.filename}`);
    }
  }
  expect(
    (await fetch("http://localhost:9000/v1/config/device-uuid-2/missing.txt"))
      .status,
  ).toBe(404);
});

it("hashes identical bytes consistently across file types and counts actual diff lines", async () => {
  const base = "/v1/config/device-uuid-1/running-config.txt";
  const intended = await get(`${base}?file_type=intended&version=2`);
  const backup = await get(`${base}?file_type=backup&version=2`);
  const frr = await get("/v1/config/device-uuid-1/frr.conf?version=2");
  expect(backup.content_hash).toBe(intended.content_hash);
  expect(frr.content_hash).not.toBe(intended.content_hash);
  const diff = await get(`${base}/diff?from_version=2&to_version=3`);
  expect(diff.diff_stats).toEqual({
    from_lines: 4,
    to_lines: 4,
    additions: 1,
    deletions: 1,
  });
  expect(diff.diff).toContain(" hostname spine-001\n");
  expect(diff.diff).toContain(
    "-  ip address 10.0.0.2/24\n+  ip address 10.0.0.3/24",
  );
  expect(
    (await get(`${base}/diff?from_version=2&to_version=2`)).diff_stats,
  ).toMatchObject({ additions: 0, deletions: 0 });
});

it("serves a long boot script with a small diff between versions", async () => {
  const base = "/v1/config/device-uuid-1/boot-script";
  const { content } = await get(base);
  expect(content.split("\n").length).toBeGreaterThan(150);
  expect(content).toContain("/v1/device/device-uuid-1/firmware");
  const diff = await get(`${base}/diff?from_version=1&to_version=2`);
  expect(diff.diff_stats).toMatchObject({ additions: 1, deletions: 1 });
  // One changed line with three unchanged lines on each side, as the backend returns.
  expect(diff.diff.match(/^@@ -\d+,7 \+\d+,7 @@$/gm)).toHaveLength(1);
  expect(diff.diff.match(/^ /gm)).toHaveLength(6);
});

it("keeps a deleted device absent from searches and detail requests until reset", async () => {
  const response = await fetch(
    "http://localhost:9000/v1/admin/devices/device-uuid-4",
    { method: "DELETE" },
  );
  expect(response.ok).toBe(true);
  expect(
    await get("/v1/admin/devices/search?include_inactive=true"),
  ).toHaveLength(3);
  expect(
    (await fetch("http://localhost:9000/v1/config/device/device-uuid-4"))
      .status,
  ).toBe(404);
});

it("serves searchable DHCP collections and updates summary and pagination after clearing leases", async () => {
  const summary = await get("/summary?ip_version=4");
  const first = await get("/lease?limit=1");
  expect(first.leases).toHaveLength(1);
  expect(first.next_cursor).not.toBeNull();
  const second = await get(`/lease?limit=1&cursor=${first.next_cursor}`);
  expect(second.leases[0].ip_address).not.toBe(first.leases[0].ip_address);
  expect(Date.parse(first.leases[0].expires_at)).toBeGreaterThan(Date.now());
  expect((await get("/lease?search=0200.0000.0010")).leases).toHaveLength(1);
  expect((await get("/lease?search=7200")).leases).toHaveLength(0);
  expect(
    (await get("/lease?search=%20%200200.0000.0010%20%20")).leases,
  ).toHaveLength(1);
  expect((await get("/reservation?search=spine-02")).reservations).toHaveLength(
    1,
  );
  expect((await get("/pool?search=10.0.0")).pools).toHaveLength(
    summary.pool_count,
  );
  expect((await get("/lease?search=no-such-device")).leases).toHaveLength(0);
  expect(
    (
      await fetch(`http://localhost:9000/lease/${first.leases[0].ip_address}`, {
        method: "DELETE",
      })
    ).status,
  ).toBe(204);
  expect((await get("/summary")).active_lease_count).toBe(
    summary.active_lease_count - 1,
  );
  expect((await get("/lease")).leases).toEqual(second.leases);
  expect(await (await fetch("http://localhost:9000/metrics")).text()).toContain(
    'ip_version="4"',
  );
});

it("excludes expired DHCP leases on subsequent requests", async () => {
  const { leases } = await get("/lease");
  const [first, second] = leases;
  const expiresAt = Date.parse(first.expires_at);
  const now = vi.spyOn(Date, "now");
  try {
    now.mockReturnValue(expiresAt - 1);
    expect((await get("/lease")).leases).toEqual(leases);

    now.mockReturnValue(expiresAt);
    expect(await get("/lease")).toMatchObject({
      leases: [second],
      total_count: 1,
    });
    expect((await get("/summary")).active_lease_count).toBe(1);
    expect(
      (
        await fetch(`http://localhost:9000/lease/${first.ip_address}`, {
          method: "DELETE",
        })
      ).status,
    ).toBe(404);
  } finally {
    now.mockRestore();
  }
});
