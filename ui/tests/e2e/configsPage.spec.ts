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
import { readFile } from "node:fs/promises";
import { expect } from "@playwright/test";
import JSZip from "jszip";
import { CONFIG_STORE_DEVICES } from "@/mocks/data/configStoreData";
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

    await deviceRow.locator('td[data-label="Last updated"]').click();

    await page.waitForURL("**/device/**");
    await expect(page).toHaveURL(/\/device\/device-uuid-1\?file_type=intended/);
  });

  test("opens Backup when clicking the padding of the first device cell", async ({ page }) => {
    await page.getByRole("tab", { name: "Backup" }).click();
    const deviceRow = page.locator("tbody tr").filter({ hasText: "spine-001" });
    await expect(deviceRow).toBeVisible({ timeout: TEST_TIMEOUT });

    await deviceRow.locator("td").first().click({ position: { x: 5, y: 5 } });

    await page.waitForURL("**/device/**");
    await expect(page).toHaveURL(/\/device\/device-uuid-1\?file_type=backup/);
  });

  test("stays on the configs page when selecting text in a row", async ({ page }) => {
    const authorCell = page.locator("tbody tr").filter({ hasText: "spine-001" }).locator('td[data-label="Author"]');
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

  test("confirming deletion removes the inactive device and updates the download count", async ({ page }) => {
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await expect(page.getByRole("button", { name: "Download all (4)" })).toBeEnabled();
    await page.getByRole("button", { name: "Delete configurations for decomm-001" }).click();
    const request = page.waitForRequest((req) => req.method() === "DELETE");
    await page.getByRole("button", { name: "Delete Permanently" }).click();
    expect(new URL((await request).url()).pathname).toBe("/v1/admin/devices/device-uuid-4");
    await expect(page.getByText("Device configs deleted", { exact: true })).toBeVisible();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.locator("tbody tr")).toHaveCount(3);
    await expect(page.getByRole("link", { name: "decomm-001" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Download all (3)" })).toBeEnabled();
  });

  test("a late Backup search cannot restore a device deleted on Intended", async ({ page }) => {
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await expect(page.getByRole("button", { name: "Download all (4)" })).toBeEnabled();

    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const searches: (string | null)[] = [];
    const remaining = CONFIG_STORE_DEVICES.filter((device) => device.uuid !== "device-uuid-4");
    await page.route("**/v1/admin/devices/search*", async (route) => {
      const params = new URL(route.request().url()).searchParams;
      const type = params.get("file_type");
      searches.push(type);
      if (type !== "backup" || params.get("include_inactive") !== "true") return route.fallback();
      if (searches.length === 1) {
        await gate;
        return route.fulfill({ json: CONFIG_STORE_DEVICES });
      }
      return route.fulfill({ json: remaining });
    });

    const backup = page.getByRole("tab", { name: "Backup" });
    const names = page.locator("tbody a");
    const expectedNames = remaining.map((device) => device.name);
    const firstSearch = page.waitForRequest("**/v1/admin/devices/search*");
    try {
      await backup.click();
      await expect.poll(() => searches).toEqual(["backup"]);
      await page.getByRole("tab", { name: "Intended" }).click();
      await page.getByRole("button", { name: "Delete configurations for decomm-001" }).click();
      const beforeDelete = searches.length;
      await page.getByRole("button", { name: "Delete Permanently" }).click();
      await expect(page.getByRole("dialog")).toBeHidden();
      await expect(names).toHaveText(expectedNames);
      expect(searches).toHaveLength(beforeDelete);

      await backup.click();
      await expect.poll(() => searches.slice(beforeDelete)).toEqual(["backup"]);
      await expect(names.first()).toHaveAttribute("href", /file_type=backup/);
      await expect(names).toHaveText(expectedNames);
    } finally {
      release();
    }
    // A superseded request may have been aborted instead of completing.
    const stale = await (await firstSearch).response();
    await stale?.finished();
    await page.evaluate(() => new Promise<void>((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
    }));
    await expect(names).toHaveText(expectedNames);
    await expect(page.getByRole("button", { name: "Download all (3)" })).toBeEnabled();
  });

  test("a failed deletion shows an error and keeps the inactive device in the table", async ({ page }) => {
    await page.route("**/v1/admin/devices/device-uuid-4", (route) => route.fulfill({ status: 500 }));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await page.getByRole("button", { name: "Delete configurations for decomm-001" }).click();
    await page.getByRole("button", { name: "Delete Permanently" }).click();
    await expect(page.getByText("Delete failed", { exact: true })).toBeVisible();
    await expect(page.getByText("Delete device error: 500", { exact: true })).toBeVisible();
    await expect(page.getByRole("dialog")).toBeHidden();
    await expect(page.getByRole("link", { name: "decomm-001" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Download all (4)" })).toBeEnabled();
  });

  test("Download all includes only devices matching the current filters and tab", async ({ page }) => {
    const requests: string[] = [];
    page.on("request", (req) => {
      const url = new URL(req.url());
      if (url.pathname.startsWith("/v1/config/device/")) requests.push(url.pathname + url.search);
    });
    await page.getByRole("tab", { name: "Backup" }).click();
    await page.getByRole("combobox", { name: "Device status" }).click();
    await page.getByRole("option", { name: "All devices", exact: true }).click();
    await expect(page.locator("tbody tr")).toHaveCount(4);
    await page.getByRole("searchbox").fill("decomm");
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download all (1)" }).click();
    expect((await download).suggestedFilename()).toBe("nv-config-manager-configs.zip");
    expect(requests).toEqual(["/v1/config/device/device-uuid-4?file_type=backup"]);
    await page.getByRole("searchbox").clear();
    await expect(page.getByRole("button", { name: "Download all (4)" })).toBeEnabled();
  });

  test("keeps downloads disabled across tabs while preparing a ZIP", async ({ page }) => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const requests: string[] = [];
    await page.route("**/v1/config/device/*?*", async (route) => {
      const url = new URL(route.request().url());
      requests.push(url.pathname + url.search);
      await gate;
      await route.fallback();
    });

    const preparing = page.getByRole("button", { name: "Preparing…" });
    const download = page.waitForEvent("download");
    try {
      await page.getByRole("button", { name: "Download all (3)" }).click();
      await expect.poll(() => requests.length).toBe(1);
      await expect(preparing).toBeDisabled();
      await page.getByRole("tab", { name: "Backup" }).click();
      await expect(page.getByRole("link", { name: "spine-001" })).toHaveAttribute("href", /file_type=backup/);
      await expect(page.getByRole("table")).toHaveAttribute("aria-busy", "false");
      await expect(preparing).toBeDisabled();
    } finally {
      release();
    }
    await download;
    await expect(page.getByRole("button", { name: "Download all (3)" })).toBeEnabled();
    expect(requests).toEqual([
      "/v1/config/device/device-uuid-1?file_type=intended",
      "/v1/config/device/device-uuid-2?file_type=intended",
      "/v1/config/device/device-uuid-3?file_type=intended",
    ]);
  });

  test("shows all columns and downloads all loaded configs", async ({ page }) => {
    await expect(page.locator("thead th[scope=col]")).toHaveText([
      "Device",
      "Site",
      "Last updated",
      "Author",
      "Latest change",
      "Actions",
    ]);
    await expect(page.locator("tbody td:last-child")).toHaveText(["", "", ""]);
    await expect(page.getByRole("table").getByRole("checkbox")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Table columns" })).toHaveCount(0);
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download all (3)" }).click();
    expect((await download).suggestedFilename()).toMatch(/\.zip$/);
  });
});

test("Download all keeps ZIP folders distinct and stable across device filters", async ({ page }) => {
  const devices = [
    { ...CONFIG_STORE_DEVICES[0], name: "leaf", uuid: "1" },
    { ...CONFIG_STORE_DEVICES[0], name: "leaf-1", uuid: "2" },
    { ...CONFIG_STORE_DEVICES[0], name: "leaf", uuid: "3", active: false },
  ];
  await page.route("**/v1/admin/devices/search*", (route) => {
    const all = new URL(route.request().url()).searchParams.has("include_inactive");
    return route.fulfill({ json: all ? devices : devices.filter((device) => device.active) });
  });
  await page.route("**/v1/config/device/*?*", (route) => {
    const uuid = new URL(route.request().url()).pathname.split("/").pop();
    return route.fulfill({ json: [{ filename: "config.txt", content: `device ${uuid}` }] });
  });
  async function downloadZip(count: number) {
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: `Download all (${count})` }).click();
    const zipPath = await (await download).path();
    return JSZip.loadAsync(await readFile(zipPath));
  }

  await page.goto("/configs");
  const active = await downloadZip(2);
  expect(await active.file("leaf-1/config.txt")?.async("string")).toBe("device 1");

  await page.getByRole("combobox", { name: "Device status" }).click();
  await page.getByRole("option", { name: "All devices" }).click();
  const all = await downloadZip(3);
  expect(await all.file("leaf-1/config.txt")?.async("string")).toBe("device 1");
  expect(await all.file("leaf-1-2/config.txt")?.async("string")).toBe("device 2");
  expect(await all.file("leaf-3/config.txt")?.async("string")).toBe("device 3");
});

test("disables downloads when runtime configuration is unavailable", async ({ page }) => {
  await page.route("**/api/config", (route) => route.fulfill({ status: 503 }));
  await page.goto("/configs");
  await expect(page.getByRole("main").getByRole("alert")).toContainText("We couldn’t load devices");
  await expect(page.getByRole("button", { name: "Download all (0)" })).toBeDisabled();
});

test("cached runtime configuration allows search and download but blocks deletion until recovery", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  await expect(page.getByRole("main").getByRole("link", { name: /Config Store API/ })).toBeVisible();

  // Navigate without reloading after the runtime configuration deduplication window.
  await page.clock.fastForward(61_000);
  let unavailable = true;
  await page.route("**/api/config", (route) => unavailable ? route.fulfill({ status: 503 }) : route.fallback());
  const refresh = page.waitForResponse("**/api/config");
  await page.getByRole("link", { name: /Browse Configurations/ }).click();
  expect((await refresh).status()).toBe(503);
  const notice = page.getByText(/Using the last known Config Store URL/);
  await expect(notice).toBeVisible();
  await expect(page.getByRole("link", { name: "spine-001" })).toBeVisible();
  await page.getByRole("combobox", { name: "Device status" }).click();
  await page.getByRole("option", { name: "All devices" }).click();
  await page.getByRole("searchbox").fill("decomm");
  const remove = page.getByRole("button", { name: "Delete configurations for decomm-001" });
  const download = page.getByRole("button", { name: "Download all (1)" });
  await expect(download).toBeEnabled();
  await expect(remove).toBeDisabled();
  const zip = page.waitForEvent("download");
  await download.click();
  expect((await zip).suggestedFilename()).toBe("nv-config-manager-configs.zip");

  unavailable = false;
  await page.clock.fastForward(60_000);
  await expect(remove).toBeEnabled();
  await expect(notice).toBeHidden();
});

test("a device search error blocks downloads", async ({ page }) => {
  await page.route("**/v1/admin/devices/search*", (route) => route.fulfill({ status: 502 }));
  await page.goto("/configs");
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "We couldn’t load devicesRefresh the page to try again.",
  );
  await expect(page.getByRole("button", { name: "Download all (0)" })).toBeDisabled();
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
  const table = page.getByRole("table", { name: "Devices" });
  const spinner = page.getByRole("status").filter({ hasText: "Loading devices..." });
  try {
    await page.getByRole("searchbox").fill("spine");
    await expect(table).toHaveAttribute("aria-busy", "true");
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
    await expect(table).toHaveAttribute("aria-busy", "true");
    await expect(names).toHaveText(["spine-001"]);
  } finally {
    release();
  }
  await expect(names).toHaveText(["spine-102"]);
  await expect(table).toHaveAttribute("aria-busy", "false");
  await expect(spinner).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Download all (1)" })).toBeEnabled();
});

test("waits for a fast empty response without flashing a loading indicator", async ({ page }) => {
  await page.clock.install();
  await page.goto("/configs");
  await expect(page.locator("tbody tr")).toHaveCount(3);
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 1000);
  const empty = page.getByText(/No matching devices/);
  const results = page.locator('div:has(> table) + [role="status"]');
  await expect(results).toHaveCount(1);
  await expect(results).toBeEmpty();
  const spinner = page.getByRole("status").filter({ hasText: "Loading devices..." });
  await page.getByRole("searchbox").fill("unknown");
  await expect(page.locator("tbody tr")).toHaveCount(0);
  await expect(empty).toHaveCount(0);
  await page.clock.runFor(300);
  await expect(empty).toBeVisible();
  await expect(results).toContainText("No matching devices");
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
  const lastDevice = page.getByRole("link", { name: "device-99", exact: true });
  await expect(lastDevice).toBeVisible();
  await expect(page.getByRole("button", { name: "Download all (100)" })).toBeEnabled();
  await lastDevice.scrollIntoViewIfNeeded();
  await expect(page.getByRole("searchbox", { name: "Search devices" })).not.toBeInViewport();
  expect(searches).toHaveLength(1);
  expect(Object.fromEntries(searches[0].searchParams)).toEqual({ limit: "100", file_type: "intended" });
});
