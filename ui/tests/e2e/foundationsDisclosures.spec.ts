/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import { expect, type Locator } from "@playwright/test";
import { test } from "./shared/utils";
import {
  DISCLOSURE_WORKFLOW_ID, HISTORY_URL, mockDisclosureHistory, mockDisclosureWorkflow,
} from "./shared/disclosureFixtures";

async function expectPanelLink(tab: Locator, panel: Locator) {
  await expect(panel).toHaveAttribute("id", (await tab.getAttribute("aria-controls"))!);
  await expect(panel).toHaveAttribute("aria-labelledby", (await tab.getAttribute("id"))!);
}

test("config tabs activate on focus and retain filters with one request per change", async ({ page }) => {
  const searches: URL[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/v1/admin/devices/search")) searches.push(new URL(request.url()));
  });
  await page.goto("/configs");
  await expect(page.getByRole("link", { name: "spine-001", exact: true })).toBeVisible();
  await expect.poll(() => searches.length).toBe(1);
  const inactive = page.getByRole("switch", { name: "Show inactive devices" });
  await inactive.click();
  await expect(page.getByRole("link", { name: "decomm-001", exact: true })).toBeVisible();
  await expect.poll(() => searches.length).toBe(2);
  const search = page.getByPlaceholder(/Search devices/i);
  await search.fill("spine");
  await expect.poll(() => searches.length).toBe(3);
  const intended = page.getByRole("tab", { name: "Intended Configs" });
  const backup = page.getByRole("tab", { name: "Backup Configs" });
  await intended.focus();
  await page.keyboard.press("ArrowRight");
  await expect(backup).toBeFocused();
  await expect(backup).toHaveAttribute("aria-selected", "true");
  await expectPanelLink(backup, page.getByRole("tabpanel"));
  await expect(search).toHaveValue("spine");
  await expect(inactive).toBeChecked();
  await expect.poll(() => searches.length).toBe(4);
  expect(Object.fromEntries(searches[3].searchParams)).toMatchObject({ file_type: "backup", q: "spine", include_inactive: "true" });
  await page.keyboard.press("Home");
  await expect(intended).toHaveAttribute("aria-selected", "true");
  await expectPanelLink(intended, page.getByRole("tabpanel"));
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
  expect(requests).toEqual([
    { path: "/lease", search: null },
    { path: "/lease", search: "spine-01" },
    { path: "/reservation", search: "spine-01" },
    { path: "/pool", search: "spine-01" },
  ]);
});

test("history comparison stays disabled while loading and retains selected versions across panels", async ({ page }) => {
  const { counts, releaseDiff } = await mockDisclosureHistory(page, true);
  try {
    await page.goto(HISTORY_URL);
    const history = page.getByRole("tab", { name: "Version History", exact: true });
    const disabledDiff = page.getByRole("tab", { name: "Select 2 Versions to Compare", exact: true });
    await expect(disabledDiff).toBeDisabled();
    await history.focus();
    await page.keyboard.press("ArrowRight");
    await expect(history).toBeFocused();
    await expect(history).toHaveAttribute("aria-selected", "true");
    await page.getByRole("row").filter({ hasText: "Configuration version 3" }).getByRole("button").click();
    await expect(disabledDiff).toBeDisabled();
    await page.getByRole("row").filter({ hasText: "Configuration version 2" }).getByRole("button").click();
    await expect.poll(() => counts.diff).toBe(1);
    await expect(disabledDiff).toBeDisabled();
    releaseDiff();
    const comparison = page.getByRole("tab", { name: "Compare v2 → v3", exact: true });
    await expect(comparison).toBeEnabled();
    await history.focus();
    await page.keyboard.press("ArrowRight");
    await expect(comparison).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("heading", { name: "Diff Statistics" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "All Versions" })).toHaveCount(0);
    await expectPanelLink(comparison, page.getByRole("tabpanel"));
    await page.keyboard.press("ArrowLeft");
    await expect(history).toHaveAttribute("aria-selected", "true");
    await expect(page.getByRole("heading", { name: "All Versions" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Diff Statistics" })).toHaveCount(0);
    await expect(page.getByRole("row").filter({ hasText: "Configuration version 1" }).getByRole("button")).toBeDisabled();
    await expect(comparison).toBeEnabled();
    expect(counts).toEqual({ versions: 1, diff: 1 });
  } finally {
    releaseDiff();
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
    const loadingTriggers = page.locator("h3 button[aria-expanded]");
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
