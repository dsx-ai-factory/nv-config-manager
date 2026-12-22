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
import { test, TEST_TIMEOUT } from "./shared/utils";

test.describe("Device configurations Page", () => {
  test.beforeEach(async ({ page }) => {
    await page.goto("/configs");
  });

  test("renders the configs page with correct title", async ({ page }) => {
    await expect(page.getByRole("heading", { name: "Device configurations", level: 1 })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });

    await expect(page.getByText("Browse the latest stored configurations by device.")).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
  });

  test("displays file type tabs for intended and backup configs", async ({ page }) => {
    // Check tabs are visible
    const intendedTab = page.getByRole("tab", { name: "Intended" });
    const backupTab = page.getByRole("tab", { name: "Backup" });

    await expect(intendedTab).toBeVisible({ timeout: TEST_TIMEOUT });
    await expect(backupTab).toBeVisible({ timeout: TEST_TIMEOUT });

    // Intended should be selected by default
    await expect(intendedTab).toHaveAttribute("aria-selected", "true");
  });

  test("displays search input and devices table", async ({ page }) => {
    // Check search section
    await expect(page.getByRole("searchbox", { name: "Search devices" })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });

    await expect(page.getByPlaceholder("Search devices")).toBeVisible({ timeout: TEST_TIMEOUT });

    // Check devices table is visible (headers may vary, just check table exists)
    await expect(page.getByRole("table")).toBeVisible({
      timeout: TEST_TIMEOUT,
    });

    // Check for table header row
    await expect(page.locator("thead")).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
  });

  test("displays devices from API in the table", async ({ page }) => {
    // Wait for devices to load - use links for device names
    await expect(page.getByRole("link", { name: "spine-001" })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
    await expect(page.getByRole("link", { name: "leaf-001" })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
    await expect(page.getByRole("link", { name: "core-001" })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });

    // Check site badges are displayed (use exact match to avoid duplicates)
    await expect(page.getByText("PDX01", { exact: true }).first()).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
    await expect(page.getByText("RNO1", { exact: true })).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
  });

  test("filters devices when searching", async ({ page }) => {
    const searchInput = page.getByPlaceholder("Search devices");

    await searchInput.fill("spine");

    // Wait for filter to apply
    await expect(page.getByText("spine-001")).toBeVisible({
      timeout: TEST_TIMEOUT,
    });
    await expect(page.getByText("leaf-001")).not.toBeVisible({
      timeout: TEST_TIMEOUT,
    });
  });

  test("switches between intended and backup config tabs", async ({ page }) => {
    const intendedTab = page.getByRole("tab", { name: "Intended" });
    const backupTab = page.getByRole("tab", { name: "Backup" });

    // Switch to backup tab
    await backupTab.click();
    await expect(backupTab).toHaveAttribute("aria-selected", "true");
    await expect(intendedTab).toHaveAttribute("aria-selected", "false");

    await expect(page.getByRole("link", { name: "spine-001" })).toHaveAttribute("href", /file_type=backup/);

    // Switch back to intended
    await intendedTab.click();
    await expect(intendedTab).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("link", { name: "spine-001" })).toHaveAttribute("href", /file_type=intended/);
  });

  test("navigates to device detail page when clicking device name", async ({ page }) => {
    // Wait for device to be visible
    const deviceLink = page.getByRole("link", { name: "spine-001" });
    await expect(deviceLink).toBeVisible({ timeout: TEST_TIMEOUT });

    // Click on the device name
    await deviceLink.click();

    // Should navigate to device detail page
    await page.waitForURL("**/device/**");
    await expect(page).toHaveURL(/\/device\/device-uuid-1/);
  });

  test("navigates to device detail page when clicking elsewhere in the row", async ({ page }) => {
    const deviceRow = page.locator("tbody tr").filter({ hasText: "spine-001" });
    await expect(deviceRow).toBeVisible({ timeout: TEST_TIMEOUT });

    await deviceRow.locator("td").nth(3).click();

    await page.waitForURL("**/device/**");
    await expect(page).toHaveURL(/\/device\/device-uuid-1\?file_type=intended/);
  });

  test("keeps the backup file type when clicking elsewhere in the row", async ({ page }) => {
    await page.getByRole("tab", { name: "Backup" }).click();
    const deviceRow = page.locator("tbody tr").filter({ hasText: "spine-001" });
    await expect(deviceRow).toBeVisible({ timeout: TEST_TIMEOUT });

    await deviceRow.locator("td").nth(3).click();

    await page.waitForURL("**/device/**");
    await expect(page).toHaveURL(/\/device\/device-uuid-1\?file_type=backup/);
  });

  test("stays on the configs page when selecting text in a row", async ({ page }) => {
    const authorCell = page.locator("tbody tr").filter({ hasText: "spine-001" }).locator("td").nth(3);
    await expect(authorCell).toBeVisible({ timeout: TEST_TIMEOUT });
    const box = await authorCell.boundingBox();
    const y = (box?.y ?? 0) + (box?.height ?? 0) / 2;
    const navigated = page.waitForURL("**/device/**", { timeout: 5000 }).then(
      () => true,
      () => false,
    );

    await page.mouse.move((box?.x ?? 0) + 2, y);
    await page.mouse.down();
    await page.mouse.move((box?.x ?? 0) + (box?.width ?? 0) - 2, y, { steps: 5 });
    await page.mouse.up();

    expect(await page.evaluate(() => globalThis.getSelection()?.toString())).not.toBe("");
    expect(await navigated).toBe(false);
  });

  test("only inactive devices offer deletion and cancel leaves the device intact", async ({ page }) => {
    const deletes: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "DELETE") deletes.push(request.url());
    });
    const retired = page.getByRole("link", { name: "decomm-001" });
    await expect(page.locator("tbody tr")).toHaveCount(3);
    await expect(retired).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Delete configurations/ })).toHaveCount(0);
    const status = page.getByRole("combobox", { name: "Device status" });
    await expect(status).toHaveText("Active devices");
    await status.click();
    await expect(page.getByRole("option")).toHaveText(["Active devices", "All devices"]);
    await page.getByRole("option", { name: "All devices" }).click();
    await expect(retired).toBeVisible();
    await expect(page.getByText("Inactive", { exact: true })).toBeVisible();
    await expect(page.locator("tbody tr")).toHaveCount(4);
    const remove = page.getByRole("button", { name: /Delete configurations/ });
    await expect(remove).toHaveCount(1);
    await expect(remove).toHaveAccessibleName("Delete configurations for decomm-001");
    const inactiveRow = page.getByRole("row").filter({ has: retired });
    await expect(inactiveRow.locator("td[data-label=Device]")).toContainText("Inactive");
    await expect(inactiveRow.getByRole("cell").last().getByRole("button")).toBeVisible();
    await expect(remove.locator("svg")).toBeVisible();
    await remove.hover();
    await expect(page.getByRole("tooltip")).toHaveText("Delete device configurations");
    await remove.click();
    const dialog = page.getByRole("dialog", { name: "Permanently Delete Device Configs?" });
    await expect(dialog).toContainText("decomm-001");
    await expect(dialog).toContainText("intended and backup configurations and their version history");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    await expect(page).toHaveURL(/\/configs$/);
    await expect(retired).toBeVisible();
    expect(deletes).toEqual([]);
  });

  test("confirming deletion removes the inactive device from the table and selection", async ({ page }) => {
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await page.getByLabel("Select decomm-001").check();
    await page.getByLabel("Select spine-001").check();
    await page.getByRole("button", { name: "Delete configurations for decomm-001" }).click();
    const request = page.waitForRequest((req) => req.method() === "DELETE");
    await page.getByRole("button", { name: "Delete Permanently" }).click();
    expect(new URL((await request).url()).pathname).toBe("/v1/admin/devices/device-uuid-4");
    await expect(page.getByText("Device configs deleted", { exact: true })).toBeVisible();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.locator("tbody tr")).toHaveCount(3);
    await expect(page.getByRole("link", { name: "decomm-001" })).toHaveCount(0);
    await expect(page.getByLabel("Select spine-001")).toBeChecked();
    await expect(page.getByRole("button", { name: "Download selected (1)" })).toBeEnabled();
  });

  test("a failed deletion shows an error and keeps the inactive device selected", async ({ page }) => {
    await page.route("**/v1/admin/devices/device-uuid-4", (route) => route.fulfill({ status: 500 }));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await page.getByLabel("Select decomm-001").check();
    await page.getByRole("button", { name: "Delete configurations for decomm-001" }).click();
    await page.getByRole("button", { name: "Delete Permanently" }).click();
    await expect(page.getByText("Delete failed", { exact: true })).toBeVisible();
    await expect(page.getByText("Delete device error: 500", { exact: true })).toBeVisible();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByLabel("Select decomm-001")).toBeChecked();
  });

  test("reports hidden selections and downloads only selected devices", async ({ page }) => {
    const requests: string[] = [];
    page.on("request", (req) => {
      if (req.url().includes("/v1/config/device/"))
        requests.push(req.method() + " " + new URL(req.url()).pathname);
    });
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await expect(page.locator("tbody tr")).toHaveCount(4);
    await page.getByLabel("Select spine-001").check();
    await expect(page.getByRole("button", { name: "Download selected (1)" })).toBeEnabled();
    await expect(page.getByText("1 selected", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Clear selection" })).toHaveCount(0);
    await page.getByLabel("Select decomm-001").check();
    await page.getByRole("searchbox").fill("leaf");
    const downloadButton = page.getByRole("button", { name: "Download selected (2)" });
    await expect(downloadButton).toHaveAccessibleDescription("2 hidden by filters");
    await expect(page.getByRole("button", { name: "Clear selection" })).toHaveCount(0);
    const download = page.waitForEvent("download");
    await downloadButton.click();
    expect((await download).suggestedFilename()).toBe("nv-config-manager-configs.zip");
    expect(requests).toEqual(["GET /v1/config/device/device-uuid-1", "GET /v1/config/device/device-uuid-4"]);
    await page.getByRole("searchbox").clear();
    await page.getByLabel("Select spine-001").uncheck();
    await page.getByLabel("Select decomm-001").uncheck();
    await expect(page.getByRole("button", { name: "Download all (4)" })).toBeEnabled();
  });

  test("shows all columns, refreshes and downloads all loaded configs", async ({ page }) => {
    await expect(page.locator("thead th[scope=col]")).toHaveText([
      "Device",
      "Site",
      "Last updated",
      "Author",
      "Latest change",
      "Actions",
    ]);
    await expect(page.locator("tbody td:last-child")).toHaveText(["", "", ""]);
    await expect(page.getByRole("button", { name: "Table columns" })).toHaveCount(0);
    const refreshed = page.waitForResponse("**/v1/admin/devices/search*");
    await page.getByLabel("Refresh devices").click();
    await refreshed;
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download all (3)" }).click();
    expect((await download).suggestedFilename()).toMatch(/\.zip$/);
  });
});

test("previews local matches immediately and delays the spinner until the request is slow", async ({ page }) => {
  await page.clock.install();
  await page.goto("/configs");
  const names = page.locator("tbody a");
  await expect(names).toHaveCount(3);
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 1000);

  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  const queries: string[] = [];
  await page.route("**/v1/admin/devices/search*", async (route) => {
    queries.push(new URL(route.request().url()).searchParams.get("q")!);
    await gate;
    await route.fulfill({
      json: [{
        name: "spine-102",
        uuid: "new-device",
        active: true,
        site: "PDX01",
        latest_update: "2026-10-02T18:00:00Z",
        latest_author: "operator",
        latest_message: "Initial",
      }],
    });
  });
  const spinner = page.getByLabel("Refresh devices").locator("svg.animate-spin");
  try {
    await page.getByRole("searchbox").fill("spine");
    await expect(names).toHaveText(["spine-001"]);
    await expect(page.getByRole("button", { name: "Download all (1)" })).toBeDisabled();
    await page.clock.runFor(299);
    expect(queries).toEqual([]);
    await page.clock.runFor(1);
    await expect.poll(() => queries).toEqual(["spine"]);
    await page.clock.runFor(299);
    await expect(spinner).toHaveCount(0);
    await page.clock.runFor(1);
    await expect(spinner).toBeVisible();
    await expect(names).toHaveText(["spine-001"]);
  } finally {
    release();
  }
  await expect(names).toHaveText(["spine-102"]);
  await expect(spinner).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Download all (1)" })).toBeEnabled();
});

test("waits for a fast empty response without flashing a loading indicator", async ({ page }) => {
  await page.clock.install();
  await page.goto("/configs");
  await expect(page.locator("tbody tr")).toHaveCount(3);
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 1000);
  const empty = page.getByText(/No matching devices/);
  const spinner = page.getByLabel("Refresh devices").locator("svg.animate-spin");
  await page.getByRole("searchbox").fill("unknown");
  await expect(page.locator("tbody tr")).toHaveCount(0);
  await expect(empty).toHaveCount(0);
  await page.clock.runFor(300);
  await expect(empty).toBeVisible();
  await expect(spinner).toHaveCount(0);
  await page.clock.runFor(500);
  await expect(spinner).toHaveCount(0);
});

test("preserves server order without desktop or mobile sorting controls", async ({ page }) => {
  await page.route("**/v1/admin/devices/search*", (route) =>
    route.fulfill({
      json: ["spine", "leaf"].map((name, i) => ({
        name,
        uuid: name,
        active: true,
        site: "PDX01",
        latest_update: `2026-10-0${i + 1}T18:00:00Z`,
        latest_author: "operator",
        latest_message: "Initial",
      })),
    }),
  );
  await page.goto("/configs");
  await expect(page.locator("tbody a")).toHaveText(["spine", "leaf"]);
  await expect(page.getByRole("columnheader", { name: "Last updated" })).toBeVisible();
  await expect(page.locator("thead button, th[aria-sort]")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 900 });
  await expect(page.getByRole("combobox", { name: "Sort by" })).toHaveCount(0);
  await expect(page.locator("tbody a")).toHaveText(["spine", "leaf"]);
});

test("shows all 100 loaded devices without a pagination footer", async ({ page }) => {
  const searches: URL[] = [];
  await page.route("**/v1/admin/devices/search*", (route) => {
    searches.push(new URL(route.request().url()));
    return route.fulfill({
      json: Array.from({ length: 100 }, (_, i) => ({
        name: "device-" + i,
        uuid: String(i),
        active: true,
        site: "PDX01",
        latest_update: "2026-10-02T18:00:00Z",
        latest_author: "operator",
        latest_message: "Initial",
      })),
    });
  });
  await page.goto("/configs");
  await expect(page.getByText(/Results are limited to 100 devices/)).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(100);
  await expect(page.getByRole("combobox", { name: "Rows per page" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^(Next|Previous) page$/ })).toHaveCount(0);
  await expect(page.getByText(/Page \d+ of \d+/)).toHaveCount(0);
  const selectAll = page.getByLabel("Select all displayed devices");
  await selectAll.check();
  await expect(page.getByRole("button", { name: "Download selected (100)" })).toBeEnabled();
  await expect(page.getByLabel("Select device-99")).toBeChecked();
  await expect(page.getByText("100 selected", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Clear selection" })).toHaveCount(0);
  await selectAll.uncheck();
  await expect(page.getByRole("button", { name: "Download all (100)" })).toBeEnabled();
  await expect(page.getByLabel("Select device-99")).not.toBeChecked();
  expect(searches).toHaveLength(1);
  expect(Object.fromEntries(searches[0].searchParams)).toEqual({ limit: "100", file_type: "intended" });
});
