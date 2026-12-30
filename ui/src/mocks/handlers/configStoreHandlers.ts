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
import { bootScript } from "@/mocks/data/bootScript";
import { CONFIG_STORE_DEVICES } from "@/mocks/data/configStoreData";
import type {
  ConfigFile,
  DeviceWithLatestConfig,
} from "@/types/config-store.types";

const filenames = ["running-config.txt", "frr.conf", "boot-script"];

// Reuse the running-config and FRR examples from the Config Store browser tests.
async function configFile(
  device: DeviceWithLatestConfig,
  filename: string,
  fileType: "intended" | "backup",
  version: number,
): Promise<ConfigFile> {
  const hostname = version === 1 ? `${device.name}-old` : device.name;
  const content =
    filename === "boot-script"
      ? bootScript(device.uuid, version === 1 ? "5.10.0" : "5.11.0")
      : filename === "frr.conf"
        ? `! FRR configuration\nrouter bgp ${65000 + version}\n`
        : `! Sample running config\nhostname ${hostname}\ninterface eth0\n  ip address 10.0.0.${version}/24\n`;
  return {
    id: `${device.uuid}-${filename}-${fileType}-${version}`,
    device_uuid: device.uuid,
    filename,
    file_type: fileType,
    version,
    content,
    content_hash: Array.from(
      new Uint8Array(
        await crypto.subtle.digest(
          "SHA-256",
          new TextEncoder().encode(content),
        ),
      ),
      (byte) => byte.toString(16).padStart(2, "0"),
    ).join(""),
    author: version === 2 ? "automation" : "admin",
    commit_message:
      version === 1
        ? "Initial config backup"
        : version === 3
          ? device.latest_message
          : `Configuration version ${version}`,
    created_at: new Date(
      Date.parse(device.latest_update) - (3 - version) * 3600000,
    ).toISOString(),
    device: {
      name: device.name,
      site: device.site,
      platform: "Cumulus Linux",
      role: device.name.split("-")[0],
      rack: "A01",
      primary_ip4: "10.0.0.1",
      device_url: null,
      nautobot_url: `https://nautobot.example.com/devices/${device.uuid}`,
      last_updated: device.latest_update,
    },
  };
}

// Like the backend, keep three unchanged lines around each change.
function diffHunks(changes: string[], context = 3) {
  const near = (index: number) =>
    changes
      .slice(Math.max(0, index - context), index + context + 1)
      .some((line) => !line.startsWith(" "));
  const range = (start: number, count: number) =>
    `${count ? start : start - 1},${count}`;
  const hunks: string[] = [];
  let oldLine = 1;
  let newLine = 1;
  for (let i = 0; i < changes.length; ) {
    if (!near(i)) {
      i++;
      oldLine++;
      newLine++;
      continue;
    }
    const start = i;
    while (i < changes.length && near(i)) i++;
    const lines = changes.slice(start, i);
    const oldCount = lines.filter((line) => !line.startsWith("+")).length;
    const newCount = lines.filter((line) => !line.startsWith("-")).length;
    hunks.push(
      `@@ -${range(oldLine, oldCount)} +${range(newLine, newCount)} @@`,
      ...lines,
    );
    oldLine += oldCount;
    newLine += newCount;
  }
  return hunks.join("\n");
}

function lineChanges(oldLines: string[], newLines: string[]): string[] {
  const lengths = Array.from({ length: oldLines.length + 1 }, () =>
    Array<number>(newLines.length + 1).fill(0),
  );
  for (let oldIndex = oldLines.length - 1; oldIndex >= 0; oldIndex--) {
    for (let newIndex = newLines.length - 1; newIndex >= 0; newIndex--) {
      lengths[oldIndex][newIndex] =
        oldLines[oldIndex] === newLines[newIndex]
          ? lengths[oldIndex + 1][newIndex + 1] + 1
          : Math.max(
              lengths[oldIndex + 1][newIndex],
              lengths[oldIndex][newIndex + 1],
            );
    }
  }
  const changes: string[] = [];
  let oldIndex = 0;
  let newIndex = 0;
  while (oldIndex < oldLines.length || newIndex < newLines.length) {
    if (
      oldIndex < oldLines.length &&
      newIndex < newLines.length &&
      oldLines[oldIndex] === newLines[newIndex]
    ) {
      changes.push(` ${oldLines[oldIndex++]}`);
      newIndex++;
    } else if (
      oldIndex < oldLines.length &&
      (newIndex === newLines.length ||
        lengths[oldIndex + 1][newIndex] >= lengths[oldIndex][newIndex + 1])
    ) {
      changes.push(`-${oldLines[oldIndex++]}`);
    } else {
      changes.push(`+${newLines[newIndex++]}`);
    }
  }
  return changes;
}

/** State lives in this development session, without writing to a backend. */
export function createConfigStoreHandlers() {
  const deleted = new Set<string>();
  const findDevice = (uuid: string) =>
    CONFIG_STORE_DEVICES.find(
      (device) => device.uuid === uuid && !deleted.has(uuid),
    );
  const notFound = () =>
    HttpResponse.json({ detail: "Configuration not found" }, { status: 404 });
  const latestVersion = (filename: string) => (filename === "running-config.txt" ? 3 : 2);
  const fileType = (request: Request) =>
    new URL(request.url).searchParams.get("file_type") === "backup"
      ? "backup"
      : "intended";

  return [
    http.get("*/v1/admin/devices/search", async ({ request }) => {
      const query = new URL(request.url).searchParams;
      const search = (query.get("q") ?? "").toLowerCase();
      const devices = CONFIG_STORE_DEVICES.filter(
        (device) =>
          !deleted.has(device.uuid) &&
          (device.active || query.get("include_inactive") === "true") &&
          device.name.toLowerCase().includes(search),
      );
      return HttpResponse.json(
        await Promise.all(
          devices
            .slice(0, Math.max(1, Number(query.get("limit")) || 100))
            .map(async (device) => {
              const files = await Promise.all(
                filenames.map((filename) =>
                  configFile(
                    device,
                    filename,
                    fileType(request),
                    latestVersion(filename),
                  ),
                ),
              );
              const latest = files.reduce((left, right) =>
                left.created_at >= right.created_at ? left : right,
              );
              return {
                ...device,
                latest_update: latest.created_at,
                latest_author: latest.author,
                latest_message: latest.commit_message,
              };
            }),
        ),
      );
    }),
    http.delete("*/v1/admin/devices/:uuid", ({ params }) => {
      const device = findDevice(String(params.uuid));
      if (!device) return notFound();
      deleted.add(device.uuid);
      return HttpResponse.json({
        device_uuid: device.uuid,
        deleted_versions: 14,
        message: "Permanently deleted 14 config version(s)",
      });
    }),
    http.get("*/v1/config/device/:uuid", async ({ params, request }) => {
      const device = findDevice(String(params.uuid));
      return device
        ? HttpResponse.json(
            await Promise.all(
              filenames.map((filename) =>
                configFile(
                  device,
                  filename,
                  fileType(request),
                  latestVersion(filename),
                ),
              ),
            ),
          )
        : notFound();
    }),
    http.get(
      "*/v1/config/:uuid/:filename/versions",
      async ({ params, request }) => {
        const device = findDevice(String(params.uuid));
        const filename = String(params.filename);
        if (!device || !filenames.includes(filename)) return notFound();
        const versions = await Promise.all(
          Array.from({ length: latestVersion(filename) }, async (_, index) => {
            const {
              version,
              file_type,
              author,
              commit_message,
              created_at,
              content_hash,
            } = await configFile(
              device,
              filename,
              fileType(request),
              latestVersion(filename) - index,
            );
            return {
              version,
              file_type,
              author,
              commit_message,
              created_at,
              content_hash,
            };
          }),
        );
        return HttpResponse.json({
          device_uuid: device.uuid,
          filename,
          versions,
          device: (await configFile(device, filename, fileType(request), 1))
            .device,
        });
      },
    ),
    http.get(
      "*/v1/config/:uuid/:filename/diff",
      async ({ params, request }) => {
        const device = findDevice(String(params.uuid));
        const filename = String(params.filename);
        const query = new URL(request.url).searchParams;
        const from = Number(query.get("from_version"));
        const to = Number(query.get("to_version"));
        if (
          !device ||
          !filenames.includes(filename) ||
          ![from, to].every(
            (v) =>
              Number.isInteger(v) && v >= 1 && v <= latestVersion(filename),
          )
        )
          return notFound();
        const oldFile = await configFile(
          device,
          filename,
          fileType(request),
          from,
        );
        const newFile = await configFile(
          device,
          filename,
          fileType(request),
          to,
        );
        const oldLines = oldFile.content.trimEnd().split("\n");
        const newLines = newFile.content.trimEnd().split("\n");
        const changed = oldFile.content !== newFile.content;
        const changes = lineChanges(oldLines, newLines);
        const diff = changed
          ? `--- a/${filename}\n+++ b/${filename}\n${diffHunks(changes)}\n`
          : "";
        return HttpResponse.json({
          device_uuid: device.uuid,
          filename,
          from_version: from,
          to_version: to,
          diff,
          old_content: oldFile.content,
          new_content: newFile.content,
          device: newFile.device,
          diff_stats: {
            from_lines: oldLines.length,
            to_lines: newLines.length,
            additions: changes.filter((line) => line.startsWith("+")).length,
            deletions: changes.filter((line) => line.startsWith("-")).length,
          },
        });
      },
    ),
    http.get("*/v1/config/:uuid/:filename", async ({ params, request }) => {
      const device = findDevice(String(params.uuid));
      const filename = String(params.filename);
      const query = new URL(request.url).searchParams;
      const version = query.has("version")
        ? Number(query.get("version"))
        : latestVersion(filename);
      if (
        !device ||
        !filenames.includes(filename) ||
        !Number.isInteger(version) ||
        version < 1 ||
        version > latestVersion(filename)
      )
        return notFound();
      return HttpResponse.json(
        await configFile(device, filename, fileType(request), version),
      );
    }),
  ];
}

export const configStoreHandlers = createConfigStoreHandlers();
