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
import { expect, type Locator } from "@playwright/test";
import { test } from "./shared/utils";
import {
  DISCLOSURE_WORKFLOW_ID, HISTORY_URL, mockDisclosureHistory, mockDisclosureWorkflow,
} from "./shared/disclosureFixtures";

async function expectPanelLink(tab: Locator, panel: Locator) {
  await expect(tab).toHaveAttribute("aria-controls", /.+/);
  await expect(panel).toHaveAttribute("id", (await tab.getAttribute("aria-controls"))!);
  await expect(panel).toHaveAttribute("aria-labelledby", (await tab.getAttribute("id"))!);
}

test("workflow panels support native keyboard and pointer resizing and stack on narrow screens", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockDisclosureWorkflow(page);
  await page.goto(`/workflows/${DISCLOSURE_WORKFLOW_ID}`);
  const stages = page.getByRole("group", { name: "Workflow stages", exact: true });
  const details = page.getByRole("group", { name: "Stage details", exact: true });
  const separator = page.locator(".nv-resizable-separator");
  // The loading screen has the same panels, which are replaced once the workflow loads.
  await expect(stages.getByRole("button", { name: "Select first disclosure stage" })).toBeVisible();
  await expect(stages).toBeVisible();
  await expect(details).toBeVisible();
  await expect(separator).toHaveAccessibleName("Workflow stages");
  await expect(separator).toHaveAttribute("aria-valuenow", /\d/);
  const initial = Number(await separator.getAttribute("aria-valuenow"));
  await separator.focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(async () => Number(await separator.getAttribute("aria-valuenow"))).toBeGreaterThan(initial);
  const bounds = await separator.boundingBox();
  if (!bounds) throw new Error("Expected a visible panel separator");
  const beforeDrag = Number(await separator.getAttribute("aria-valuenow"));
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
  await page.mouse.down();
  await page.mouse.move(bounds.x + 60, bounds.y + bounds.height / 2, { steps: 8 });
  await page.mouse.up();
  await expect.poll(async () => Number(await separator.getAttribute("aria-valuenow"))).toBeGreaterThan(beforeDrag);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => {
    const first = await stages.boundingBox();
    const second = await details.boundingBox();
    return Boolean(first && second && second.y >= first.y + first.height - 1);
  }).toBe(true);
  await expect(separator).not.toHaveAttribute("aria-valuenow");
});

test("config tabs activate on focus and retain filters with one request per change", async ({ page }) => {
  const searches: URL[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/v1/admin/devices/search")) searches.push(new URL(request.url()));
  });
  await page.goto("/configs");
  await expect(page.getByRole("link", { name: "spine-001", exact: true })).toBeVisible();
  await expect.poll(() => searches.length).toBeGreaterThanOrEqual(1);
  const inactive = page.getByRole("combobox", { name: "Device status" });
  await inactive.click();
  await page.getByRole("option",{name:"All devices",exact:true}).click();
  await expect(page.getByRole("link", { name: "decomm-001", exact: true })).toBeVisible();
  await expect.poll(() => searches.length).toBe(2);
  const search = page.getByPlaceholder(/Search devices/i);
  await search.fill("spine");
  await expect.poll(() => searches.length).toBe(3);
  const intended = page.getByRole("tab", { name: "Intended" });
  const backup = page.getByRole("tab", { name: "Backup" });
  await intended.focus();
  await page.keyboard.press("ArrowRight");
  await expect(backup).toBeFocused();
  await expect(backup).toHaveAttribute("aria-selected", "true");
  await expectPanelLink(backup, page.getByRole("tabpanel"));
  await expect(search).toHaveValue("spine");
  await expect(inactive).toHaveText("All devices");
  await expect.poll(() => searches.length).toBe(4);
  expect(Object.fromEntries(searches[3].searchParams)).toMatchObject({ file_type: "backup", q: "spine", include_inactive: "true" });
  await page.keyboard.press("Home");
  await expect(intended).toHaveAttribute("aria-selected", "true");
  await expectPanelLink(intended, page.getByRole("tabpanel"));
  await expect(search).toHaveValue("spine");
  await expect(page.getByRole("link",{name:"spine-001"})).toHaveAttribute("href",/file_type=intended/);
  await expect.poll(() => searches.length).toBe(5);
  expect(searches[4].searchParams.get("file_type")).toBe("intended");
});

test("DHCP keyboard tabs preserve the shared filter and expected collection requests", async ({ page }) => {
  const requests: Array<{ path: string; search: string | null }> = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (/\/(lease|reservation|pool)$/.test(url.pathname)) {
      requests.push({ path: url.pathname, search: url.searchParams.get("search") });
    }
  });
  await page.goto("/dhcp");
  const dashboard = page.getByTestId("dhcp-dashboard");
  await expect(dashboard.getByText("leaf-01", { exact: true })).toBeVisible();
  const search = dashboard.getByRole("searchbox", { name: "Filter displayed DHCP data" });
  await search.fill("spine-01");
  await expect.poll(() => requests.filter((request) => request.path.endsWith("/lease") && request.search === "spine-01").length).toBe(1);
  await dashboard.getByRole("tab", { name: "Active leases", exact: true }).focus();
  await page.keyboard.press("ArrowRight");
  const reservations = dashboard.getByRole("tab", { name: "Reservations", exact: true });
  await expect(reservations).toHaveAttribute("aria-selected", "true");
  await expect(dashboard.getByText("spine-01", { exact: true })).toBeVisible();
  await expectPanelLink(reservations, dashboard.getByRole("tabpanel"));
  await page.keyboard.press("End");
  await expect(dashboard.getByRole("tab", { name: "Pools", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(dashboard.getByText("No pools match “spine-01”.")).toBeVisible();
  await expect(search).toHaveValue("spine-01");
  await page.keyboard.press("Home");
  await expect(dashboard.getByRole("tab", { name: "Active leases", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(dashboard.getByText("No active leases match “spine-01”.")).toBeVisible();
  expect(requests.filter((request) => request.path !== "/lease")).toEqual([
    { path: "/reservation", search: "spine-01" },
    { path: "/pool", search: "spine-01" },
  ]);
  expect(requests).toContainEqual({ path: "/lease", search: null });
  expect(requests).toContainEqual({ path: "/lease", search: "spine-01" });
});

test("history requests a comparison on demand and keeps the selection on return", async ({page})=>{
  const {counts,releaseDiff}=await mockDisclosureHistory(page,true);
  try{
    await page.goto(HISTORY_URL);
    const compare=page.getByRole("button",{name:/^Compare/});
    const note=page.getByText("Stored versions, not a live device diff",{exact:true});
    await expect(compare).toBeDisabled();
    await expect(note).toHaveCount(0);
    await page.getByLabel("Select v3").check();
    await expect(compare).toBeDisabled();
    await page.getByLabel("Select v2").check();
    await expect(compare).toHaveText("Compare v2 → v3");
    expect(counts.diff).toBe(0);
    await compare.click();
    await expect(page.getByText("Loading comparison…")).toBeVisible();
    releaseDiff();
    const diff=page.getByRole("region",{name:"Configuration comparison"});
    await expect(diff).toContainText("hostname spine-old");
    await expect(diff).toContainText("hostname spine-new");
    await expect(diff.locator(".diff-split")).toBeVisible();
    await note.hover();
    await expect(page.getByRole("tooltip")).toContainText("run the Configuration Diff workflow");
    expect((await page.getByRole("tooltip").boundingBox())!.x).toBeGreaterThanOrEqual(0);
    await expect(page.getByRole("button",{name:/^(Split|Unified|Previous change|Next change)$/})).toHaveCount(0);
    await page.getByRole("navigation",{name:"Breadcrumb"}).getByRole("link",{name:"Version history"}).click();
    await expect(page.getByLabel("Select v1")).toBeDisabled();
    await expect(page.getByLabel("Select v2")).toBeChecked();
    await expect(page.getByLabel("Select v3")).toBeChecked();
    await page.getByRole("button",{name:"Clear",exact:true}).click();
    await expect(compare).toBeDisabled();
    expect(counts).toEqual({versions:1,diff:1});
  }finally{releaseDiff()}
});

test("comparison versions can be switched and survive refresh and browser Back", async ({ page }) => {
  await mockDisclosureHistory(page);
  const diffs: string[] = [];
  let fileLists = 0;
  page.on("request", (request) => {
    const { pathname, searchParams } = new URL(request.url());
    if (pathname.endsWith("/v1/config/device/device-uuid-1")) fileLists++;
    if (pathname.endsWith("/diff")) diffs.push(`${searchParams.get("from_version")}-${searchParams.get("to_version")}`);
  });
  await page.goto(HISTORY_URL);
  await page.getByLabel("Select v1").check();
  await page.getByLabel("Select v2").check();
  await page.getByRole("button", { name: "Compare v1 → v2" }).click();
  await expect(page).toHaveURL(/&from_version=1&to_version=2$/);

  const older = page.getByRole("combobox", { name: "Older version" });
  const newer = page.getByRole("combobox", { name: "Newer version" });
  await newer.click();
  await expect(page.getByRole("option", { name: /^v1 · .*2026/ })).toBeDisabled();
  await page.getByRole("option", { name: /^v3 · .*2026/ }).click();
  await expect(page).toHaveURL(/&from_version=1&to_version=3$/);
  await expect(page.getByRole("heading", { level: 1, name: "running-config.txt" })).toBeVisible();
  await expect(page.getByRole("main").getByText("spine-001 - PDX01 · Intended", { exact: true })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Compare v1 → v3");
  const summary = page.getByRole("group", { name: "Comparison summary" });
  await expect(summary).toContainText("v1 → v3");
  await expect(summary.locator("dl > div")).toHaveText(["Total lines1 (same)", "Additions+1", "Deletions−1"]);

  // A comparison shows no file list, so it must not load every file.
  fileLists = 0;
  await page.reload();
  await expect(older).toContainText("v1");
  await expect(newer).toContainText("v3");
  await expect(page.getByRole("main").getByText("spine-001 - PDX01 · Intended", { exact: true })).toBeVisible();
  expect(fileLists).toBe(0);
  expect(new Set(diffs)).toEqual(new Set(["1-2", "1-3"]));

  // One step back reaches the list, with the last compared versions selected.
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${HISTORY_URL.replace("?", "\\?")}$`));
  await expect(page.getByLabel("Select v1")).toBeChecked();
  await expect(page.getByLabel("Select v3")).toBeChecked();
  await expect(page.getByRole("navigation", { name: "Configuration files" }).getByRole("link")).not.toHaveCount(0);
});

test("the previous comparison keeps its own version labels while another pair loads", async ({ page }) => {
  await mockDisclosureHistory(page);
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
  const summary = page.getByRole("group", { name: "Comparison summary" });
  const comparison = page.getByRole("region", { name: "Configuration comparison" });
  await expect(summary.locator("strong")).toHaveText("v1 → v2");
  await expect(comparison.getByRole("status")).toHaveCount(0);

  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/running-config.txt/diff?*", async (route) => {
    await gate;
    await route.fallback();
  });
  try {
    await page.getByRole("combobox", { name: "Newer version" }).click();
    await page.getByRole("option", { name: /^v3 · / }).click();
    await expect(comparison.getByRole("status")).toHaveText("Loading v1 → v3…");
    await expect(summary.locator("strong")).toHaveText("v1 → v2");
    await expect(comparison).toHaveAttribute("aria-busy", "true");
    await expect(comparison).toContainText("hostname spine-new");
    // A wrong pick can be changed without waiting for it to load.
    await page.getByRole("combobox", { name: "Older version" }).click();
    await page.getByRole("option", { name: /^v2 · / }).click();
    await expect(comparison.getByRole("status")).toHaveText("Loading v2 → v3…");
  } finally {
    release();
  }
  await expect(summary.locator("strong")).toHaveText("v2 → v3");
  await expect(comparison.getByRole("status")).toHaveCount(0);
  await expect(comparison).toHaveAttribute("aria-busy", "false");
});

test("switching versions shows no loading message when the API answers quickly", async ({ page }) => {
  await mockDisclosureHistory(page);
  await page.clock.install();
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
  const comparison = page.getByRole("region", { name: "Configuration comparison" });
  await expect(comparison).toContainText("hostname spine-new");

  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/running-config.txt/diff?*", async (route) => {
    await gate;
    await route.fallback();
  });
  try {
    await page.getByRole("combobox", { name: "Newer version" }).click();
    const option = page.getByRole("option", { name: /^v3 · / });
    await expect(option).toBeVisible();
    await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
    await option.click();
    await expect(comparison).toHaveAttribute("aria-busy", "true");
    await page.clock.runFor(250);
    await expect(comparison.getByRole("status")).toHaveCount(0);
    await page.clock.runFor(100);
    await expect(comparison.getByRole("status")).toHaveText("Loading v1 → v3…");
  } finally {
    release();
  }
});

test("a comparison link shows one loading outline until its versions and diff arrive", async ({ page }) => {
  const { releaseDiff } = await mockDisclosureHistory(page, true);
  let releaseVersions!: () => void;
  const gate = new Promise<void>((resolve) => { releaseVersions = resolve; });
  await page.route("**/running-config.txt/versions?*", async (route) => {
    await gate;
    await route.fallback();
  });
  const loading = page.getByRole("main").getByRole("status");
  try {
    await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
    await expect(loading).toHaveText("Loading comparison…");
    await expect(page.getByText("Loading version history...")).toHaveCount(0);
    const diffRequest = page.waitForRequest(/\/diff\?/);
    releaseVersions();
    await diffRequest;
    await expect(loading).toHaveText("Loading comparison…");
  } finally {
    releaseVersions();
    releaseDiff();
  }
  await expect(page.getByRole("region", { name: "Configuration comparison" })).toContainText("hostname spine-new");
  await expect(loading).toHaveCount(0);
});

test("consecutive changed lines are paired side by side", async ({ page }) => {
  await mockDisclosureHistory(page);
  await page.route("**/running-config.txt/diff?*", (route) => route.fulfill({ json: {
    device_uuid: "device-uuid-1", filename: "running-config.txt", from_version: 1, to_version: 2,
    old_content: "same\nold 1\nold 2\nold 3\nend", new_content: "same\nnew 1\nnew 2\nend",
    diff: ["--- Version 1", "+++ Version 2", "@@ -1,5 +1,4 @@",
      " same", "-old 1", "-old 2", "-old 3", "+new 1", "+new 2", " end"].join("\n"),
    diff_stats: { from_lines: 5, to_lines: 4, additions: 2, deletions: 3 },
  } }));
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
  const rows = page.getByRole("region", { name: "Configuration comparison" }).locator(".diff-line");
  await expect(rows).toHaveCount(5);
  const codes = await rows.evaluateAll((lines) => lines.map((line) =>
    [...line.querySelectorAll(".diff-code")].map((code) => code.textContent)));
  expect(codes).toEqual([
    ["same", "same"], ["old 1", "new 1"], ["old 2", "new 2"], ["old 3", ""], ["end", "end"],
  ]);
});

test("comparison shows line totals and only the changed sections", async ({ page }) => {
  await mockDisclosureHistory(page);
  const old = Array.from({ length: 40 }, (_, i) => `line ${i + 1}`);
  await page.route("**/running-config.txt/diff?*", (route) => route.fulfill({ json: {
    device_uuid: "device-uuid-1", filename: "running-config.txt", from_version: 1, to_version: 2,
    old_content: old.join("\n"), new_content: [...old.slice(0, 19), "changed", ...old.slice(20), "added"].join("\n"),
    diff: [
      "--- Version 1", "+++ Version 2",
      "@@ -19,3 +19,3 @@", " line 19", "-line 20", "+changed", " line 21",
      "@@ -40 +40,2 @@", " line 40", "+added",
    ].join("\n"),
    diff_stats: { from_lines: 40, to_lines: 41, additions: 2, deletions: 1 },
  } }));
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
  await expect(page.getByRole("group", { name: "Comparison summary" }).locator("dl > div"))
    .toHaveText(["Total lines40 → 41", "Additions+2", "Deletions−1"]);

  const comparison = page.getByRole("region", { name: "Configuration comparison" });
  await expect(comparison.locator(".diff-line")).toHaveCount(5);
  await expect(comparison.locator(".diff-hunk")).toHaveCount(2);
  await expect(comparison.getByText("line 30", { exact: true })).toHaveCount(0);
});

test("comparing a missing version links to history, while other failures offer Retry", async ({ page }) => {
  await mockDisclosureHistory(page);
  let status = 404;
  await page.route("**/running-config.txt/diff?*", (route) => route.fulfill({ status, json: {} }));
  const alert = page.getByRole("main").getByRole("alert");
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=99`);
  await expect(alert).toContainText("One or both of these versions don’t exist");
  await expect(alert.getByRole("button", { name: "Retry" })).toHaveCount(0);
  await alert.getByRole("link", { name: "Choose from version history" }).click();
  await expect(page.getByRole("region", { name: "Stored versions" })).toBeVisible();
  // The missing version is not kept as a hidden selection, so another can be chosen.
  await expect(page.getByText("Select one more version", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Select v1")).toBeChecked();
  await page.getByLabel("Select v2").check();
  await expect(page.getByRole("button", { name: "Compare v1 → v2" })).toBeEnabled();

  status = 500;
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
  await expect(alert.getByRole("button", { name: "Retry" })).toBeVisible();
});

test("a loaded comparison stays visible when refreshing it fails", async ({ page }) => {
  await mockDisclosureHistory(page);
  let failures = 0;
  await page.clock.install();
  await page.goto(`${HISTORY_URL}&from_version=2&to_version=3`);
  const comparison = page.getByRole("region", { name: "Configuration comparison" });
  await expect(comparison).toContainText("hostname spine-new");

  await page.route("**/running-config.txt/diff?*", (route) => {
    failures++;
    return route.fulfill({ status: 503, json: {} });
  });
  // Pass SWR's focus throttle, then return to the browser tab.
  await page.clock.fastForward(10_000);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => failures).toBeGreaterThan(0);
  await page.clock.runFor(100);
  await expect(comparison).toContainText("hostname spine-new");
  await expect(page.getByText("We couldn’t compare these versions")).toHaveCount(0);

  // A different pair that fails to load must not show the previous comparison.
  await page.getByRole("combobox", { name: "Older version" }).click();
  await page.getByRole("option", { name: /^v1 · / }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("We couldn’t compare these versions");
  await expect(comparison).not.toContainText("hostname");
  await expect(page.getByRole("group", { name: "Comparison summary" })).toHaveCount(0);

  // The pickers stay, so a pair that works can be chosen again.
  await page.getByRole("combobox", { name: "Older version" }).click();
  await page.getByRole("option", { name: /^v2 · / }).click();
  await expect(comparison).toContainText("hostname spine-new");
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
});

test("comparison columns scroll sideways on phones without widening the page", async ({ page }) => {
  await mockDisclosureHistory(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${HISTORY_URL}&from_version=1&to_version=2`);
  const diff = page.getByRole("region", { name: "Configuration comparison" });
  await expect(diff).toContainText("hostname spine-new");
  expect(await diff.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);

  // Choosing the newer version scrolls the columns, but the loading message stays in view.
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/running-config.txt/diff?*", async (route) => {
    await gate;
    await route.fallback();
  });
  try {
    await page.getByRole("combobox", { name: "Newer version" }).click();
    await page.getByRole("option", { name: /^v3 · / }).click();
    await diff.evaluate((element) => element.scrollTo({ left: element.scrollWidth }));
    await expect(diff.getByText("Loading v1 → v3…")).toBeInViewport({ ratio: 1 });
  } finally {
    release();
  }
  await expect(diff.getByRole("status")).toHaveCount(0);
  await page.setViewportSize({ width: 1280, height: 844 });
  await expect.poll(() => diff.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
});

test("history waits for runtime configuration before mounting file navigation", async ({ page }) => {
  const { counts } = await mockDisclosureHistory(page);
  let releaseConfig!: () => void;
  const gate = new Promise<void>((resolve) => { releaseConfig = resolve; });
  await page.route("**/api/config", async (route) => {
    await gate;
    await route.fallback();
  });
  try {
    await page.goto(HISTORY_URL);
    await expect(page.getByText("Loading version history...", { exact: true })).toBeVisible();
    await expect(page.getByRole("tablist",{name:"File view"})).toHaveCount(0);
    expect(counts.versions).toBe(0);
    releaseConfig();
    const history = page.getByRole("tab", {name:"Version history"});
    await expect(history).toHaveAttribute("aria-selected","true");
    await history.focus();
    await expect(history).toBeFocused();
    await expect(page.getByRole("button",{name:"Compare"})).toBeDisabled();
    expect(counts.versions).toBe(1);
  } finally {
    releaseConfig();
  }
});

test("workflow disclosures preserve independent sections, keyboard focus and selected stage", async ({ page }) => {
  const { requests } = await mockDisclosureWorkflow(page);
  await page.goto(`/workflows/${DISCLOSURE_WORKFLOW_ID}`);
  await page.getByRole("button", { name: "Select first disclosure stage", exact: true }).click();
  await expect(page.getByText("first stage output", { exact: true })).toBeVisible();
  const history = page.getByRole("button", { name: "State History", exact: true });
  const output = page.getByRole("button", { name: "Output", exact: true });
  const input = page.getByRole("button", { name: "Input Parameters", exact: true });
  await expect(history).toHaveAttribute("aria-expanded", "false");
  await expect(output).toHaveAttribute("aria-expanded", "true");
  await expect(input).toHaveAttribute("aria-expanded", "false");
  const initialRequests = requests();
  await history.focus();
  await page.keyboard.press("Space");
  await expect(history).toHaveAttribute("aria-expanded", "true");
  await expect(output).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("End");
  await expect(input).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(input).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("ArrowUp");
  await expect(output).toBeFocused();
  await page.keyboard.press("Space");
  await expect(page.getByText("first stage output", { exact: true })).toHaveCount(0);
  await expect(history).toHaveAttribute("aria-expanded", "true");
  await expect(input).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Enter");
  await expect(page.getByText("first stage output", { exact: true })).toBeVisible();
  const region = page.getByRole("region", { name: "Output", exact: true });
  await expect(region).toHaveAttribute("id", (await output.getAttribute("aria-controls"))!);
  await page.getByRole("button", { name: "Select second disclosure stage", exact: true }).click();
  await expect(page.getByText("second stage output", { exact: true })).toBeVisible();
  await expect(page.getByText("first stage output", { exact: true })).toHaveCount(0);
  expect(requests()).toBe(initialRequests);
});

test("workflow loading disclosures transition to the same default-open output", async ({ page }) => {
  const { requests } = await mockDisclosureWorkflow(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**/v1/workflow/${DISCLOSURE_WORKFLOW_ID}`, async (route) => {
    await gate;
    await route.fallback();
  });
  try {
    await page.goto(`/workflows/${DISCLOSURE_WORKFLOW_ID}`);
    const loadingTriggers = page.getByRole("group", { name: "Stage details", exact: true }).getByRole("button");
    await expect(loadingTriggers).toHaveCount(2);
    await expect(loadingTriggers.nth(0)).toHaveAttribute("aria-expanded", "false");
    await expect(loadingTriggers.nth(1)).toHaveAttribute("aria-expanded", "false");
    release();
    await expect(page.getByText("second stage output", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Output", exact: true })).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByRole("button", { name: "State History", exact: true })).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByRole("button", { name: "Input Parameters", exact: true })).toHaveAttribute("aria-expanded", "false");
    expect(requests()).toBe(1);
  } finally {
    release();
  }
});
