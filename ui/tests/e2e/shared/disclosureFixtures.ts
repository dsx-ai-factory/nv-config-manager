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
import type { Page } from "@playwright/test";
import { createGenericWorkflow } from "@/mocks/data/workflows/genericWorkflow";
import type { ConfigVersionsResponse, DiffResponse } from "@/types/config-store.types";

export const HISTORY_URL = "/device/device-uuid-1/running-config.txt/history?file_type=intended";
export const DISCLOSURE_WORKFLOW_ID = "foundations-disclosures";

export async function mockDisclosureHistory(page: Page, deferDiff = false) {
  const counts = { versions: 0, diff: 0 };
  let releaseDiff!: () => void;
  const gate = new Promise<void>((resolve) => { releaseDiff = resolve; });
  if (!deferDiff) releaseDiff();
  const versions: ConfigVersionsResponse = {
    device_uuid: "device-uuid-1", filename: "running-config.txt",
    device: {
      name: "spine-001", site: "PDX01", platform: null, role: null, rack: null,
      primary_ip4: null, device_url: null, nautobot_url: null, last_updated: null,
    },
    versions: [3, 2, 1].map((version) => ({
      version, file_type: "intended", author: "admin",
      commit_message: `Configuration version ${version}`,
      created_at: `2026-11-2${version}T15:00:00.000Z`,
      content_hash: `abc${version}234567890123456789`,
    })),
  };
  const diff: Omit<DiffResponse, "from_version" | "to_version"> = {
    device_uuid: "device-uuid-1", filename: "running-config.txt",
    old_content: "hostname spine-old\n", new_content: "hostname spine-new\n",
    diff: "--- a/running-config.txt\n+++ b/running-config.txt\n@@ -1 +1 @@\n-hostname spine-old\n+hostname spine-new\n",
    diff_stats: { from_lines: 1, to_lines: 1, additions: 1, deletions: 1 },
  };
  await page.route("**/v1/config/device-uuid-1/running-config.txt/versions?*", (route) => {
    counts.versions++;
    return route.fulfill({ json: versions });
  });
  await page.route("**/v1/config/device-uuid-1/running-config.txt/diff?*", async (route) => {
    counts.diff++;
    await gate;
    const { searchParams } = new URL(route.request().url());
    await route.fulfill({ json: {
      ...diff,
      from_version: Number(searchParams.get("from_version")),
      to_version: Number(searchParams.get("to_version")),
    } });
  });
  return { counts, releaseDiff };
}

export async function mockDisclosureWorkflow(page: Page) {
  const workflow = createGenericWorkflow(DISCLOSURE_WORKFLOW_ID);
  workflow.workflow_type = "DeployWorkflow";
  workflow.status = "COMPLETED";
  workflow.stages = ["first", "second"].map((name) => ({
    name: `disclosure-${name}`, description: `${name} disclosure stage`,
    requires_approval: false, state: "COMPLETE", output: { display: `${name} stage output` },
    depends_on: [], approvers: [], rejecters: [], approval_threshold: 0,
    state_history: [{ state: "COMPLETE", time: "2026-11-24T15:00:00.000Z" }],
    retryable: false, retry_count: 0, traceback: null, execution_time: null,
  }));
  let requests = 0;
  await page.route(`**/v1/workflow/${DISCLOSURE_WORKFLOW_ID}`, (route) => {
    requests++;
    return route.fulfill({ json: workflow });
  });
  return { requests: () => requests };
}
