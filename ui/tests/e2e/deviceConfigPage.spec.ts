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
      page.getByRole("heading", { name: "running-config.txt", level: 2 })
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
  const content = page.getByRole("tab", { name: "File content" });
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
    errorTitle: "We couldn’t load this device’s files",
    readyText: "running-config.txt",
  },
  {
    path: filePath,
    loadingText: "Loading config file...",
    emptyText: "Config Not Found",
    errorTitle: "We couldn’t load this file",
    readyText: "File content",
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

    test("shows an error when runtime configuration fails to load, and Retry recovers", async ({ page }) => {
      let status = 500;
      await page.route("**/api/config", (route) => (status === 500 ? route.fulfill({ status }) : route.fallback()));

      await page.goto(path);
      await expect(page.getByText(errorTitle, { exact: true })).toBeVisible({
        timeout: TEST_TIMEOUT,
      });
      await expect(page.getByText(emptyText, { exact: true })).toHaveCount(0);

      status = 200;
      await page.getByRole("button", { name: "Retry" }).click();
      await expect(page.getByText(readyText, { exact: true }).first()).toBeVisible({ timeout: TEST_TIMEOUT });
      await expect(page.getByText(errorTitle, { exact: true })).toHaveCount(0);
    });
  });
}

for (const { path, title, panelTitle } of [
  { path: `${devicePath}?file_type=intended`, title: "spine-001", panelTitle: "running-config.txt" },
  { path: filePath, title: "spine-001 - PDX01", panelTitle: "File content" },
  { path: HISTORY_URL, title: "spine-001 - PDX01", panelTitle: "Version history" },
]) {
  test(`${path} matches the app layout on phones and wide screens`, async ({ page }) => {
    await mockDisclosureHistory(page);
    await page.setViewportSize({ width: 390, height: 900 });
    await page.goto(path);
    const main = page.getByRole("main");
    const heading = main.getByRole("heading", { name: title, exact: true, level: 1 });
    const panel = main.locator(".nv-card-root").filter({
      has: page.getByText(panelTitle, { exact: true }),
    });
    const navigation = page.getByRole("navigation", { name: "Main navigation" });
    await expect(heading).toBeVisible();
    await expect(panel).toBeVisible();
    await expect(heading).toHaveCSS("font-size", "24px");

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

test("device files show all columns and support desktop and mobile sorting", async ({ page }) => {
  await page.goto(devicePath);
  await expect(page.locator("thead th[scope=col]")).toContainText([
    "Filename", "Version", "Author", "Modified", "Actions",
  ]);
  await expect(page.getByRole("button", { name: "Table columns" })).toHaveCount(0);
  await page.getByRole("button", { name: "Filename", exact: true }).click();
  await expect(page.locator("tbody tr").first()).toContainText("frr.conf");
  await page.setViewportSize({ width: 390, height: 900 });
  await page.getByRole("combobox", { name: "Sort by" }).click();
  await page.getByRole("option", { name: "Filename ↓" }).click();
  await expect(page.locator("tbody tr").first()).toContainText("running-config.txt");
});

test("device file table displays all loaded files without pagination", async ({ page }) => {
  await page.route("**/v1/config/device/device-uuid-1?*", (route) =>
    route.fulfill({
      json: Array.from({ length: 30 }, (_, i) => ({
        filename: `config-${i}.txt`,
        version: 1,
        author: "operator",
        created_at: "2026-10-02T18:00:00Z",
      })),
    }),
  );
  await page.goto(devicePath);
  await expect(page.locator("tbody tr")).toHaveCount(30);
  await expect(page.getByRole("combobox", { name: "Rows per page" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^(Next|Previous) page$/ })).toHaveCount(0);
  await expect(page.getByText(/Page \d+ of \d+|Showing .* of \d+ files/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Download all (30)" })).toBeEnabled();
});

test("device file downloads and links stay within one configuration type", async ({ page }) => {
  await page.goto(devicePath);
  await expect(page.getByText("PDX01 · spine · Cumulus Linux · A01", { exact: true })).toBeVisible();
  await expect(page.getByText("UUID: device-uuid-1", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Configuration files", level: 2 })).toBeVisible();
  await expect(page.getByRole("link", { name: "History for frr.conf" })).toHaveText("History");
  // The device page shares the Configurations table, which has no row selection.
  await expect(page.locator("table").getByRole("checkbox")).toHaveCount(0);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: /^Download all/ }).click();
  expect((await download).suggestedFilename()).toBe("spine-001-configs.zip");
  await page.getByRole("tab", { name: "Backup" }).click();
  await expect(page.getByRole("link", { name: "History for frr.conf" })).toHaveAttribute(
    "href", devicePath + "/frr.conf/history?file_type=backup",
  );
  await page.getByRole("link", { name: "running-config.txt", exact: true }).click();
  await expect(page.getByRole("tab", { name: "Version history" })).toHaveAttribute(
    "href", devicePath + "/running-config.txt/history?file_type=backup",
  );
  await expect(page.getByRole("navigation", { name: "Configuration files" }).getByText("frr.conf"))
    .toHaveAttribute("href", devicePath + "/frr.conf?file_type=backup");
});

test("history opens the selected revision and links back to latest", async ({ page }) => {
  await mockDisclosureHistory(page);
  await page.route("**/v1/config/device-uuid-1/running-config.txt?*version=1", (route) =>
    route.fulfill({ json: {
      id: "v1", version: 1, content: "hostname previous", author: "operator",
      created_at: "2026-10-02T18:00:00Z", content_hash: "1234567890abcdef",
      commit_message: "Initial hostname",
    } }),
  );
  await page.goto(HISTORY_URL);
  await page.getByRole("link", { name: "v1", exact: true }).click();
  await expect(page.locator("pre")).toContainText("hostname previous");
  await expect(page.getByText("1 line", { exact: true })).toBeVisible();
  const message = page.getByText("Initial hostname");
  await expect(message).toBeVisible();
  await page.getByText("Version details").click();
  await expect(message).toBeHidden();
  await page.getByText("Version details").click();
  await expect(message).toBeVisible();
  // A message that fits needs no toggle.
  await expect(page.getByRole("button", { name: /of commit message/ })).toHaveCount(0);
  await expect(page.getByText("Viewing historical version v1")).toBeVisible();
  await page.getByRole("link", { name: "View latest" }).click();
  await expect(page.locator("pre")).toContainText("hostname spine-001");
  await expect(page.getByText(/Viewing historical version/)).toHaveCount(0);
});

for (const filename of ["my config.txt", "a+b@c:1.cfg", "café.cfg", "50%.cfg"]) {
  test(`file, history and comparison open for "${filename}"`, async ({ page }) => {
    const file = (version: number) => ({
      id: `v${version}`, filename, version, content: "hostname special", author: "operator",
      created_at: "2026-10-02T18:00:00Z", content_hash: "1234567890abcdef", commit_message: "Update",
    });
    const api = `/v1/config/device-uuid-1/${encodeURIComponent(filename)}`;
    // Match the exact path, so a name encoded twice gets no response.
    const mock = (path: string, json: unknown) =>
      page.route((url) => url.pathname === path, (route) => route.fulfill({ json }));
    await mock("/v1/config/device/device-uuid-1", [file(2)]);
    await mock(api, file(2));
    await mock(`${api}/versions`, { filename, versions: [file(2), file(1)] });
    await mock(`${api}/diff`, {
      filename, from_version: 1, to_version: 2, old_content: "hostname old", new_content: "hostname special",
      diff: "--- Version 1\n+++ Version 2\n@@ -1 +1 @@\n-hostname old\n+hostname special",
      diff_stats: { from_lines: 1, to_lines: 1, additions: 1, deletions: 1 },
    });

    await page.goto(devicePath);
    await page.getByRole("link", { name: filename, exact: true }).click();
    await expect(page.getByRole("heading", { name: filename, level: 2 })).toBeVisible();
    await expect(page.locator("pre")).toContainText("hostname special");
    await expect(
      page.getByRole("navigation", { name: "Configuration files" }).getByText(filename, { exact: true }),
    ).toHaveAttribute("aria-current", "page");

    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download", exact: true }).click();
    // Saved files cannot have a colon in the name.
    expect((await download).suggestedFilename()).toContain(filename.replace(":", "_"));

    await page.getByRole("tab", { name: "Version history", exact: true }).click();
    await page.getByRole("checkbox", { name: "Select v1" }).check();
    await page.getByRole("checkbox", { name: "Select v2" }).check();
    await page.getByRole("button", { name: "Compare v1 → v2" }).click();
    await expect(page.getByRole("heading", { name: filename, level: 1 })).toBeVisible();
    await expect(page.getByRole("region", { name: "Configuration comparison" })).toContainText("hostname special");

    await page.reload();
    await expect(page.getByRole("region", { name: "Configuration comparison" })).toContainText("hostname special");
  });
}

test("device, file, history and comparison pages accept a device ID with special characters", async ({ page }) => {
  const file = (version: number) => ({
    id: `v${version}`, filename: "frr.conf", version, content: "router bgp 65001", author: "operator",
    created_at: "2026-10-02T18:00:00Z", content_hash: "1234567890abcdef", commit_message: "Update",
  });
  // Match exact paths, so an ID encoded twice gets no response.
  const mock = (path: string, json: unknown) =>
    page.route((url) => url.pathname === `/v1/config/${path}`, (route) => route.fulfill({ json }));
  await mock("device/dcim%3A42", [file(2)]);
  await mock("dcim%3A42/frr.conf", file(2));
  await mock("dcim%3A42/frr.conf/versions", { filename: "frr.conf", versions: [file(2), file(1)] });
  await mock("dcim%3A42/frr.conf/diff", {
    filename: "frr.conf", from_version: 1, to_version: 2, old_content: "old", new_content: "router bgp 65001",
    diff: "--- Version 1\n+++ Version 2\n@@ -1 +1 @@\n-old\n+router bgp 65001",
    diff_stats: { from_lines: 1, to_lines: 1, additions: 1, deletions: 1 },
  });

  await page.goto("/device/dcim%3A42");
  await expect(page.getByRole("heading", { name: "dcim:42", level: 1 })).toBeVisible();
  await page.getByRole("link", { name: "frr.conf", exact: true }).click();
  await expect(page.locator("pre")).toContainText("router bgp 65001");
  await page.getByRole("tab", { name: "Version history", exact: true }).click();
  await page.getByRole("checkbox", { name: "Select v1" }).check();
  await page.getByRole("checkbox", { name: "Select v2" }).check();
  await page.getByRole("button", { name: "Compare v1 → v2" }).click();
  await expect(page.getByRole("region", { name: "Configuration comparison" })).toContainText("router bgp 65001");
  await page.getByRole("navigation", { name: "Breadcrumb" }).getByRole("link", { name: "dcim:42" }).click();
  await expect(page.getByRole("link", { name: "History for frr.conf" })).toBeVisible();
});

test("a device without files and a file without versions show empty messages", async ({ page }) => {
  await page.route("**/v1/config/device/device-uuid-1?*", (route) => route.fulfill({ json: [] }));
  await page.route("**/running-config.txt/versions?*", (route) =>
    route.fulfill({ json: { device_uuid: "device-uuid-1", filename: "running-config.txt", versions: [] } }));
  await page.goto(devicePath);
  await expect(page.getByRole("heading", { name: "No configuration files found for this device" })).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
  await page.goto(HISTORY_URL);
  await expect(page.getByRole("tabpanel", { name: "Version history" })
    .getByRole("heading", { name: "No version history available" })).toBeVisible();
  // Nothing failed, so nothing is announced as an error.
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
});

test("failed requests offer Retry in plain language, while missing files link elsewhere", async ({ page }) => {
  let status = 500;
  await page.route("**/v1/config/device-uuid-1/running-config.txt?*", (route) =>
    status === 200 ? route.fallback() : route.fulfill({ status, json: {} }));
  const alert = page.getByRole("main").getByRole("alert");
  await page.goto(filePath);
  await expect(alert).toContainText("We couldn’t load this file");
  await expect(alert).not.toContainText("500");
  status = 200;
  await alert.getByRole("button", { name: "Retry" }).click();
  await expect(page.locator("pre")).toContainText("hostname spine-001");

  status = 404;
  await page.goto(`${filePath}&version=99`);
  await expect(alert).toContainText("Version v99 doesn’t exist");
  await expect(alert.getByRole("button", { name: "Retry" })).toHaveCount(0);
  await expect(alert.getByRole("link", { name: "View latest version" })).toHaveAttribute("href", filePath);
  await page.goto(filePath);
  await expect(alert).toContainText("This file doesn’t exist");
  await expect(alert.getByRole("link", { name: "View all files" }))
    .toHaveAttribute("href", `${devicePath}?file_type=intended`);
});

test("file and history pages reuse the file list loaded by the device page", async ({ page }) => {
  await mockDisclosureHistory(page);
  const requests: string[] = [];
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname.split("/v1/config/")[1];
    if (path) requests.push(path);
  });
  const files = page.getByRole("navigation", { name: "Configuration files" });
  await page.clock.install();
  await page.goto(devicePath);
  await page.getByRole("link", { name: "running-config.txt", exact: true }).click();
  await expect(files.getByRole("link")).toHaveCount(2);
  await expect(page.locator("pre")).toContainText("hostname spine-001");
  // Pass SWR's deduplication window, so a repeat request would not be hidden.
  await page.clock.fastForward(5_000);
  await page.getByRole("tab", { name: "Version history", exact: true }).click();
  await expect(page.getByLabel("Select v3")).toBeVisible();
  await expect(files.getByRole("link")).toHaveCount(2);
  await page.clock.fastForward(5_000);
  await page.getByRole("tab", { name: "File content" }).click();
  await expect(page.locator("pre")).toContainText("hostname spine-001");
  expect(requests.filter((path) => path === "device/device-uuid-1")).toHaveLength(1);

  // Opened directly, a file page loads the list itself.
  requests.length = 0;
  await page.reload();
  await expect(files.getByRole("link")).toHaveCount(2);
  expect(requests.filter((path) => path === "device/device-uuid-1")).toHaveLength(1);
});

test("history downloads the newest file when clicked and reports failures", async ({ page }) => {
  await mockDisclosureHistory(page);
  let fail = false;
  let requests = 0;
  await page.route("**/v1/config/device-uuid-1/running-config.txt?*", (route) => {
    requests++;
    return fail ? route.fulfill({ status: 503, json: {} }) : route.fulfill({ json: { content: "newest contents" } });
  });
  await page.goto(HISTORY_URL);
  const button = page.getByRole("button", { name: "Download", exact: true });
  await expect(button).toBeEnabled();
  expect(requests).toBe(0);
  const event = page.waitForEvent("download");
  await button.click();
  const download = await event;
  expect(download.suggestedFilename()).toBe("spine-001_running-config.txt");
  expect(await readFile(await download.path(), "utf8")).toBe("newest contents");

  fail = true;
  await button.click();
  await expect(page.getByText("Download failed", { exact: true })).toBeVisible();
  await expect(button).toBeEnabled();
});

test("the latest version is not marked historical, and files open without a version list", async ({ page }) => {
  await mockDisclosureHistory(page);
  await page.goto(`${filePath}&version=3`);
  await expect(page.getByText("(latest)", { exact: true })).toBeVisible();
  await expect(page.getByText(/Viewing historical version/)).toHaveCount(0);

  await page.route("**/running-config.txt/versions?*", (route) => route.fulfill({ status: 503, json: {} }));
  await page.goto(filePath);
  await expect(page.locator("pre")).toContainText("hostname spine-001");
});

test("long commit messages expand and collapse without hiding the configuration", async ({ page }) => {
  const text = "Updated the routing template for the new leaf switches. ".repeat(9).trim();
  await page.route("**/v1/config/device-uuid-1/running-config.txt?*", (route) =>
    route.fulfill({ json: {
      id: "long", version: 3, content: "hostname spine-001", author: "operator",
      created_at: "2026-10-02T18:00:00Z", content_hash: "1234567890abcdef",
      commit_message: text,
    } }),
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(filePath);
  const message = page.getByText(text, { exact: true });
  const more = page.getByRole("button", { name: "Show more of commit message" });
  await expect(more).toHaveAttribute("aria-expanded", "false");
  const clamped = (await message.boundingBox())!.height;
  await more.click();
  await expect.poll(async () => (await message.boundingBox())!.height).toBeGreaterThan(clamped * 2);
  await page.getByRole("button", { name: "Show less of commit message" }).click();
  await expect.poll(async () => (await message.boundingBox())!.height).toBeCloseTo(clamped, 0);
  // The message uses the full row, so the toggle goes away once everything fits.
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(more).toBeVisible();
  await page.setViewportSize({ width: 4000, height: 900 });
  await expect(more).toHaveCount(0);
});

test("version history shows long commit messages on one line with an ellipsis", async ({ page }) => {
  const text = "Updated the routing template for the new leaf switches. ".repeat(9).trim();
  await page.route("**/running-config.txt/versions?*", (route) => route.fulfill({ json: {
    device_uuid: "device-uuid-1", filename: "running-config.txt",
    versions: [2, 1].map((version) => ({
      version, file_type: "intended", author: "admin@local.config-manager.example.com",
      created_at: "2026-10-02T18:00:00Z", content_hash: "1234567890abcdef",
      commit_message: version === 2 ? text : "Initial",
    })),
  } }));
  const message = page.getByText(text, { exact: true });
  const short = page.getByText("Initial", { exact: true });
  for (const width of [390, 768, 1280, 1920]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto(HISTORY_URL);
    await expect(message).toHaveAttribute("title", text);
    expect(await message.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
    expect((await message.boundingBox())!.height).toBeCloseTo((await short.boundingBox())!.height, 0);
    expect((await message.boundingBox())!.width).toBeGreaterThan(100);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
  }
});
