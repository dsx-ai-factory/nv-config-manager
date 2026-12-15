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
import { expect, type Locator, type Page } from "@playwright/test";
import { test } from "./shared/utils";
import { DISCLOSURE_WORKFLOW_ID, mockDisclosureWorkflow } from "./shared/disclosureFixtures";

async function expectDefaultLayoutAndKeyboardResize(group: Locator, page: Page) {
  const stages = group.getByRole("group", { name: "Workflow stages", exact: true });
  const details = group.getByRole("group", { name: "Stage details", exact: true });
  await expect(stages).toBeVisible();
  await expect(details).toBeVisible();
  await expect.poll(async () => (await stages.boundingBox())?.width ?? 0).toBeCloseTo(360, 0);
  const handle = group.getByRole("separator", { name: "Workflow stages", exact: true });
  await expect(handle).toHaveAttribute("aria-valuenow", /\d/);
  const initial = Number(await handle.getAttribute("aria-valuenow"));
  await handle.focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(async () => Number(await handle.getAttribute("aria-valuenow"))).toBeGreaterThan(initial);
  await expect(handle).toBeFocused();
}

test("workflow panels hydrate on direct navigation and reload without changing layout or requests", async ({ page }) => {
  const pageErrors: string[] = [];
  const panelErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type()) && /hydrat|Minified React error #(418|419|421|422|423|425)\b|No group found|No group element|Missing resize handle|react-resizable/i.test(message.text())) {
      panelErrors.push(message.text());
    }
  });
  const { requests } = await mockDisclosureWorkflow(page);
  let release = () => {};
  let gate = Promise.resolve();
  await page.route(`**/v1/workflow/${DISCLOSURE_WORKFLOW_ID}`, async (route) => {
    await gate;
    await route.fallback();
  });

  for (const navigation of ["direct", "reload"] as const) {
    gate = new Promise<void>((resolve) => { release = resolve; });
    try {
      if (navigation === "direct") await page.goto(`/workflows/${DISCLOSURE_WORKFLOW_ID}`);
      else await page.reload();

      const loading = page.locator("#workflow-loading-panels:visible");
      await expect(loading).toHaveCount(1);
      await expectDefaultLayoutAndKeyboardResize(loading, page);
    } finally {
      release();
    }

    await expect(page.getByRole("heading", { name: "Workflow details", exact: true })).toBeVisible();
    await expect(page.getByText("second stage output", { exact: true })).toBeVisible();
    await expect(page.locator("#workflow-loading-panels")).toHaveCount(0);
    const loaded = page.locator(".nv-resizable-root:visible");
    await expect(loaded).toHaveCount(1);
    await expectDefaultLayoutAndKeyboardResize(loaded, page);
    expect(requests()).toBe(navigation === "direct" ? 1 : 2);
    expect(pageErrors).toEqual([]);
    expect(panelErrors).toEqual([]);
  }
});
