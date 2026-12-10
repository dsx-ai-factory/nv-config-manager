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
import { CONFIG_STORE_DEVICES } from "@/mocks/data/configStoreData";
import type {
  ConfigFile,
  DeviceWithLatestConfig,
} from "@/types/config-store.types";

const filenames = ["running-config.txt", "frr.conf"];

// Reuse the running-config and FRR examples from the Config Store browser tests.
function configFile(
  device: DeviceWithLatestConfig,
  filename: string,
  fileType: "intended" | "backup",
  version: number,
): ConfigFile {
  const hostname = version === 1 ? `${device.name}-old` : device.name;
  const content =
    filename === "frr.conf"
      ? `! FRR configuration\nrouter bgp ${65000 + version}\n`
      : `! Sample running config\nhostname ${hostname}\ninterface eth0\n  ip address 10.0.0.${version}/24\n`;
  return {
    id: `${device.uuid}-${filename}-${fileType}-${version}`,
    device_uuid: device.uuid,
    filename,
    file_type: fileType,
    version,
    content,
    content_hash: `mock-${fileType}-${version}`,
    author: version === 2 ? "automation" : "admin",
    commit_message:
      version === 1
        ? "Initial config backup"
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

/** State lives in this development session, without writing to a backend. */
export function createConfigStoreHandlers() {
  const deleted = new Set<string>();
  const findDevice = (uuid: string) =>
    CONFIG_STORE_DEVICES.find(
      (device) => device.uuid === uuid && !deleted.has(uuid),
    );
  const notFound = () =>
    HttpResponse.json({ detail: "Configuration not found" }, { status: 404 });
  const latestVersion = (filename: string) => (filename === "frr.conf" ? 2 : 3);
  const fileType = (request: Request) =>
    new URL(request.url).searchParams.get("file_type") === "backup"
      ? "backup"
      : "intended";

  return [
    http.get("*/v1/admin/devices/search", ({ request }) => {
      const query = new URL(request.url).searchParams;
      const search = (query.get("q") ?? "").toLowerCase();
      const devices = CONFIG_STORE_DEVICES.filter(
        (device) =>
          !deleted.has(device.uuid) &&
          (device.active || query.get("include_inactive") === "true") &&
          device.name.toLowerCase().includes(search),
      );
      return HttpResponse.json(
        devices.slice(0, Math.max(1, Number(query.get("limit")) || 100)),
      );
    }),
    http.delete("*/v1/admin/devices/:uuid", ({ params }) => {
      const device = findDevice(String(params.uuid));
      if (!device) return notFound();
      deleted.add(device.uuid);
      return HttpResponse.json({
        device_uuid: device.uuid,
        deleted_versions: 10,
        message: "Permanently deleted 10 config version(s)",
      });
    }),
    http.get("*/v1/config/device/:uuid", ({ params, request }) => {
      const device = findDevice(String(params.uuid));
      return device
        ? HttpResponse.json(
            filenames.map((filename) =>
              configFile(
                device,
                filename,
                fileType(request),
                latestVersion(filename),
              ),
            ),
          )
        : notFound();
    }),
    http.get("*/v1/config/:uuid/:filename/versions", ({ params, request }) => {
      const device = findDevice(String(params.uuid));
      const filename = String(params.filename);
      if (!device || !filenames.includes(filename)) return notFound();
      const versions = Array.from(
        { length: latestVersion(filename) },
        (_, index) => {
          const {
            version,
            file_type,
            author,
            commit_message,
            created_at,
            content_hash,
          } = configFile(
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
        },
      );
      return HttpResponse.json({
        device_uuid: device.uuid,
        filename,
        versions,
        device: configFile(device, filename, fileType(request), 1).device,
      });
    }),
    http.get("*/v1/config/:uuid/:filename/diff", ({ params, request }) => {
      const device = findDevice(String(params.uuid));
      const filename = String(params.filename);
      const query = new URL(request.url).searchParams;
      const from = Number(query.get("from_version"));
      const to = Number(query.get("to_version"));
      if (
        !device ||
        !filenames.includes(filename) ||
        ![from, to].every(
          (v) => Number.isInteger(v) && v >= 1 && v <= latestVersion(filename),
        )
      )
        return notFound();
      const oldFile = configFile(device, filename, fileType(request), from);
      const newFile = configFile(device, filename, fileType(request), to);
      const oldLines = oldFile.content.trimEnd().split("\n");
      const newLines = newFile.content.trimEnd().split("\n");
      const changed = from !== to;
      const diff = changed
        ? `--- a/${filename}\n+++ b/${filename}\n@@ -1,${oldLines.length} +1,${newLines.length} @@\n${oldLines.map((line) => `-${line}`).join("\n")}\n${newLines.map((line) => `+${line}`).join("\n")}\n`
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
          additions: changed ? newLines.length : 0,
          deletions: changed ? oldLines.length : 0,
        },
      });
    }),
    http.get("*/v1/config/:uuid/:filename", ({ params, request }) => {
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
        configFile(device, filename, fileType(request), version),
      );
    }),
  ];
}

export const configStoreHandlers = createConfigStoreHandlers();
