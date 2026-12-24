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
import { expect } from "@playwright/test";
import { HISTORY_URL, mockDisclosureHistory } from "./shared/disclosureFixtures";
import { test, TEST_TIMEOUT } from "./shared/utils";

const devicePath = "/device/device-uuid-1";
const filePath = `${devicePath}/running-config.txt?file_type=intended`;

test.describe("Config File Page", () => {
  test.beforeEach(async ({ page }) => {
    // Navigate directly to config file page
    await page.goto(filePath);
  });

  test("renders config file page with Download button", async ({ page }) => {
    await expect(
      page.getByRole("heading", { name: "running-config.txt", level: 1 })
    ).toBeVisible({ timeout: TEST_TIMEOUT });

    await expect(page.getByRole("button", { name: "Download" })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
  });

  test("downloads single config file when clicking Download", async ({
    page,
  }) => {
    await expect(page.getByRole("button", { name: "Download" })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });

    const [download] = await Promise.all([
      page.waitForEvent("download", { timeout: 15000 }),
      page.getByRole("button", { name: "Download" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe("spine-001_running-config.txt");
  });
});

test("opening Resources keeps the loaded file without refetching runtime configuration", async ({ page }) => {
  await page.clock.install();
  await page.goto(filePath);
  const content = page.getByRole("heading", { name: "File Content" });
  await expect(content).toBeVisible();

  let refetches = 0;
  await page.route("**/api/config", (route) => {
    refetches++;
    return route.fulfill({ status: 503, json: { message: "Service unavailable" } });
  });
  // Expire SWR's deduplication window, then allow any mount revalidation to run.
  await page.clock.fastForward(61_000);
  await page.getByRole("button", { name: "Resources" }).click();
  await page.clock.runFor(50);

  expect(refetches).toBe(0);
  await expect(page.getByRole("link", { name: "Workflow API" })).toBeVisible();
  await expect(content).toBeVisible();
});

for (const { path, loadingText, emptyText, errorTitle, readyText } of [
  {
    path: `${devicePath}?file_type=intended`,
    loadingText: "Loading device configs...",
    emptyText: "No configuration files found for this device",
    errorTitle: "Error Loading Configs",
    readyText: "running-config.txt",
  },
  {
    path: filePath,
    loadingText: "Loading config file...",
    emptyText: "Config Not Found",
    errorTitle: "Error Loading Config",
    readyText: "File Content",
  },
]) {
  test.describe(`Runtime configuration on ${path}`, () => {
    test("shows loading, not an empty state, until runtime configuration loads", async ({
      page,
    }) => {
      let releaseConfig!: () => void;
      const gate = new Promise<void>((resolve) => { releaseConfig = resolve; });
      await page.route("**/api/config", async (route) => {
        await gate;
        await route.fallback();
      });

      await page.goto(path);
      await expect(page.getByText(loadingText, { exact: true })).toBeVisible({
        timeout: TEST_TIMEOUT,
      });
      await expect(page.getByText(emptyText, { exact: true })).toHaveCount(0);

      releaseConfig();
      await expect(page.getByText(readyText, { exact: true }).first()).toBeVisible({
        timeout: TEST_TIMEOUT,
      });
      await expect(page.getByText(emptyText, { exact: true })).toHaveCount(0);
    });

    test("shows an error when runtime configuration fails to load", async ({ page }) => {
      await page.route("**/api/config", (route) => route.fulfill({ status: 500 }));

      await page.goto(path);
      await expect(page.getByText(errorTitle, { exact: true })).toBeVisible({
        timeout: TEST_TIMEOUT,
      });
      await expect(page.getByText(emptyText, { exact: true })).toHaveCount(0);
    });
  });
}

for (const { path, title, panelTitle } of [
  { path: `${devicePath}?file_type=intended`, title: "spine-001", panelTitle: "Configuration Files" },
  { path: filePath, title: "running-config.txt", panelTitle: "File Content" },
  { path: HISTORY_URL, title: "Version history: running-config.txt", panelTitle: "All Versions" },
]) {
  test(`${title} matches the app layout on phones and wide screens`, async ({ page }) => {
    await mockDisclosureHistory(page);
    await page.setViewportSize({ width: 390, height: 900 });
    await page.goto(path);
    const main = page.getByRole("main");
    const heading = main.getByRole("heading", { name: title, exact: true, level: 1 });
    const panel = main.locator(".nv-card-root").filter({
      has: page.getByRole("heading", { name: panelTitle, exact: true }),
    });
    const navigation = page.getByRole("navigation", { name: "Main navigation" });
    await expect(heading).toBeVisible();
    await expect(panel).toBeVisible();
    await expect(heading).toHaveCSS("font-size", "36px");

    for (const [width, gutter] of [[390, 16], [767, 16], [768, 24], [991, 24], [992, 32], [1024, 32], [1400, 32], [1920, 32], [2560, 32], [4000, 32]]) {
      await test.step(`${width}px viewport`, async () => {
        await page.setViewportSize({ width, height: 900 });
        const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
        // One fluid frame: no maximum width, so content spans the viewport between the gutters.
        const contentWidth = viewportWidth - gutter * 2;
        await expect.poll(async () => (await heading.boundingBox())?.x).toBeCloseTo(gutter, 1);
        expect((await navigation.boundingBox())?.x).toBeCloseTo(gutter, 1);
        expect((await panel.boundingBox())?.x).toBeCloseTo(gutter, 1);
        expect((await panel.boundingBox())?.width).toBeCloseTo(contentWidth, 1);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(viewportWidth);
      });
    }
  });
}

test.describe("Configs navigation", () => {
  for (const path of [
    "/configs",
    "/device/device-uuid-1",
    "/device/device-uuid-1/running-config.txt?file_type=intended",
    "/device/device-uuid-1/running-config.txt/history?file_type=intended",
  ]) {
    test(`marks Configurations as the current navigation item on ${path}`, async ({ page }) => {
      await page.goto(path);
      const nav = page.getByRole("banner");
      await expect(nav.getByRole("link", { name: "Configurations", exact: true })).toHaveAttribute("aria-current", "page", {
        timeout: TEST_TIMEOUT,
      });
      await expect(nav.getByRole("link", { name: "DHCP", exact: true })).not.toHaveAttribute("aria-current", "page");
    });
  }
});
