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
import { expect, test, type Browser, type Locator, type Page } from "@playwright/test";

import { setupApiMocks } from "./shared/apiMocks";

const workflowEndpoint = /.*\/v1\/workflow\/?(\?.*)?$/;
const table = (page: Page) =>
  page.getByRole("table", { name: "Workflow executions", exact: true });
const clearFilters = (page: Page) =>
  page.getByRole("button", { name: "Clear filters", exact: true });
const filterCount = (page: Page, count: number) =>
  page.getByRole("button", { name: `${count} ${count === 1 ? "filter" : "filters"} active`, exact: true });
const field = (page: Page, label: string) =>
  page.getByLabel(label, { exact: true }).filter({ visible: true });

async function expectEmptyFilters(page: Page) {
  await expect(page.getByText("No filters", { exact: true })).toHaveCount(0);
  await expect(filterCount(page, 0)).toHaveCount(0);
}

async function withWorkflowPage(
  browser: Browser,
  baseURL: string | undefined,
  run: (page: Page) => Promise<void>
) {
  const context = await browser.newContext({
    baseURL, timezoneId: "UTC", serviceWorkers: "block",
    viewport: { width: 1440, height: 900 }, reducedMotion: "reduce",
  });
  const page = await context.newPage();
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  try {
    await setupApiMocks(page);
    await page.addInitScript(() => { window.BYPASS_MSW = true; });
    await run(page);
  } finally {
    await context.close();
    expect.soft(errors).toEqual([]);
  }
}

async function expectParam(page: Page, name: string, value: string | null) {
  await expect.poll(() => new URL(page.url()).searchParams.get(name)).toBe(value);
}

async function expectHeight(control: Locator, height: number) {
  await expect.poll(async () => (await control.boundingBox())?.height ?? 0).toBe(height);
}

test("fills the fluid workflow list while growing only descriptive columns", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.goto("/workflows");
    await expect(table(page).locator("tbody tr").first().locator("td").first()).not.toBeEmpty();
    const widths = new Map<number, number[]>();
    for (const [width, gutter] of [[390, 16], [820, 24], [1440, 32], [1920, 32], [2560, 32], [4000, 32], [5120, 32]]) {
      await page.setViewportSize({ width, height: 1000 });
      await expect.poll(async () => {
        const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
        const contentWidth = viewportWidth - gutter * 2;
        const contentLeft = gutter;
        const bounds = await page.getByTestId("workflow-table-card").boundingBox();
        return Boolean(bounds && Math.abs(bounds.x - contentLeft) <= 1 && Math.abs(bounds.width - contentWidth) <= 1);
      }).toBe(true);
      expect((await page.getByRole("heading", { name: "Workflows", exact: true }).boundingBox())?.x).toBeCloseTo(gutter, 1);
      const brand = page.getByRole("banner").getByRole("link", { name: "NVIDIA Config Manager", exact: true });
      expect((await brand.boundingBox())?.x).toBeCloseTo(gutter, 1);
      const footer = page.getByRole("contentinfo").getByText("NVIDIA Config Manager", { exact: true });
      expect((await footer.boundingBox())?.x).toBeCloseTo(gutter, 1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
      const cells = await table(page).locator("thead th").evaluateAll((elements) => elements.map((element) => element.getBoundingClientRect().width));
      widths.set(width, cells);
      if (width >= 1440) {
        expect(await page.getByTestId("workflow-table-scroll").evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(1);
      }
    }
    const narrow = widths.get(1440)!;
    const wide = widths.get(5120)!;
    expect(narrow[0]).toBeGreaterThanOrEqual(288);
    expect(wide[0] - wide[1]).toBeCloseTo(128, 0);
    for (const index of [0, 1, 5]) {
      let previous = narrow[index];
      for (const viewport of [1920, 2560, 4000, 5120]) {
        const current = widths.get(viewport)![index];
        expect(current).toBeGreaterThan(previous + 5);
        previous = current;
      }
    }
    for (const [viewport, columns] of widths) {
      if (viewport < 1440) continue;
      for (const index of [2, 3, 4, 6, 7]) expect(columns[index]).toBeCloseTo(narrow[index], 0);
    }
    await page.setViewportSize({ width: 820, height: 1000 });
    const scroller = page.getByTestId("workflow-table-scroll");
    await scroller.evaluate((element) => { element.scrollLeft = element.scrollWidth; });
    expect(await scroller.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
    expect(await page.evaluate(() => window.scrollX)).toBe(0);
  });
});

test("workflow list loading and errors retain the fluid frame", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    await page.route("**/v1/workflow/metadata?include=form", async (route) => {
      await pending;
      await route.fulfill({ status: 500, json: { detail: "Synthetic catalog failure" } });
    });
    try {
      await page.goto("/workflows");
      const loading = page.getByRole("main", { name: "Loading workflows" });
      await expect(loading).toHaveAttribute("aria-busy", "true");
      for (const [width, gutter] of [[390, 16], [1440, 32], [4000, 32]]) {
        await page.setViewportSize({ width, height: 1000 });
        const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
        expect((await loading.boundingBox())?.width).toBeCloseTo(viewportWidth, 1);
        expect((await loading.getByRole("heading", { level: 1 }).boundingBox())?.x).toBeCloseTo(gutter, 1);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewportWidth);
      }
      release();
      await expect(page.getByRole("button", { name: "Try Again", exact: true })).toBeVisible();
      const error = page.getByRole("main");
      for (const [width, gutter] of [[390, 16], [4000, 32]]) {
        await page.setViewportSize({ width, height: 1000 });
        const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
        expect((await error.boundingBox())?.width).toBeCloseTo(viewportWidth, 1);
        expect((await error.getByRole("heading", { level: 1 }).boundingBox())?.x).toBeCloseTo(gutter, 1);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewportWidth);
      }
    } finally {
      release();
    }
  });
});

test("keeps unapplied time drafts out of active filters with aligned header controls", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.goto("/workflows");
    await expect(table(page)).toBeVisible();
    await expect(clearFilters(page)).toHaveText("Clear filters");
    await expect(clearFilters(page)).toBeDisabled();
    await expectEmptyFilters(page);

    const start = table(page).getByRole("button", { name: "Filter Start Time", exact: true });
    const end = table(page).getByRole("button", { name: "Filter End Time", exact: true });
    await expectHeight(start, 40);
    await expectHeight(end, 40);
    await expectHeight(table(page).locator("thead .nv-text-input-root").first(), 40);
    const status = table(page).getByRole("combobox", { name: "Filter by Status", exact: true });
    await expect(start).toHaveCSS("font-weight", "400");
    await expect(end).toHaveCSS("font-weight", "400");
    await expect(status).toHaveCSS("font-weight", "400");
    const background = await start.evaluate((element) => getComputedStyle(element).backgroundColor);
    await expect(table(page).getByTitle("View workflow details", { exact: true }).first())
      .toHaveCSS("text-decoration-line", "underline");
    const firstRow = table(page).locator("tbody tr").first();
    await expect.poll(async () => (await firstRow.boundingBox())!.height).toBeLessThan(64);
    const filterIcon = firstRow.getByRole("link", { name: /^Filter by/ }).first();
    await page.mouse.move(0, 0);
    await expect(filterIcon).toHaveCSS("opacity", "0");
    await firstRow.hover();
    await expect(filterIcon).toHaveCSS("opacity", "1");
    await page.mouse.move(0, 0);
    await filterIcon.focus();
    await expect(filterIcon).toHaveCSS("opacity", "1");
    const pageSize = page.getByRole("combobox", { name: "Rows per page", exact: true });
    await expectHeight(pageSize.locator(".."), 28);
    await page.screenshot({ path: test.info().outputPath("workflow-controls.png"), animations: "disabled" });

    await start.click();
    await expect(start).toHaveCSS("background-color", background);
    await expect(field(page, "Start date")).toHaveAttribute("placeholder", "YYYY-MM-DD");
    await page.getByRole("dialog", { name: "Start time filter", exact: true }).screenshot({
      path: test.info().outputPath("workflow-calendar.png"), animations: "disabled",
    });
    await field(page, "Start time").fill("13:45");
    await expectParam(page, "start_time", null);
    await expect(clearFilters(page)).toBeDisabled();
    await expectEmptyFilters(page);
    const panel = page.getByRole("dialog", { name: "Start time filter", exact: true });
    await expect(panel.getByRole("button", { name: "Apply", exact: true })).toBeDisabled();
    await panel.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(panel).toBeVisible();
    await expect(field(page, "Start date")).toHaveValue("");
    await expect(field(page, "Start time")).toHaveValue("");
    await expect(clearFilters(page)).toBeDisabled();
    await expect(field(page, "Start date")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
    await expectEmptyFilters(page);
    await expect(page.getByText(/date required/i)).toHaveCount(0);
    await expect(clearFilters(page)).toBeDisabled();
    await start.click();
    await expect(field(page, "Start date")).toHaveValue("");
    await expect(field(page, "Start time")).toHaveValue("");
  });
});

test("keeps filter summaries, dropdowns and Columns inside phone screen edges", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/workflows?status=RUNNING");
    const expectClamped = async (popup: Locator) => {
      await expect(popup).toBeVisible();
      await expect.poll(async () => {
        const bounds = await popup.boundingBox();
        return Boolean(bounds && bounds.x >= 7 && bounds.y >= 7 &&
          bounds.x + bounds.width <= 383 && bounds.y + bounds.height <= 837);
      }).toBe(true);
    };
    await filterCount(page, 1).click();
    await expectClamped(page.getByRole("dialog", { name: "Workflow filters", exact: true }));
    await expect(page.getByRole("button", { name: "Remove Status filter", exact: true })).toBeInViewport();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Columns", exact: true }).click();
    await expectClamped(page.getByRole("dialog", { name: "Visible workflow columns", exact: true }));
    await page.keyboard.press("Escape");
    await table(page).getByRole("combobox", { name: "Filter by Status", exact: true }).click();
    await expectClamped(page.getByRole("listbox").filter({ visible: true }));
  });
});

test("lists and removes filters on hidden columns without counting serialized parameters twice", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.goto("/workflows?device_role=leaf&status=RUNNING&pending_approval=true");
    await expect(table(page)).toBeVisible();
    await expect(table(page).locator("thead").getByText("Device Role", { exact: true })).toHaveCount(0);
    await filterCount(page, 2).click();
    await expect(page.getByText("Hidden column", { exact: true })).toBeVisible();
    await expect(page.getByText("Pending Approval", { exact: true }).filter({ visible: true }).last()).toBeVisible();
    await page.getByRole("button", { name: "Remove Device Role filter", exact: true }).click();
    await expectParam(page, "device_role", null);
    await expectParam(page, "status", "RUNNING");
    await expectParam(page, "pending_approval", "true");
    await expect(filterCount(page, 1)).toBeVisible();
    await page.getByRole("button", { name: "Remove Status filter", exact: true }).click();
    await expectParam(page, "status", null);
    await expectParam(page, "pending_approval", null);
    await expectEmptyFilters(page);
    await expect(page.getByRole("dialog", { name: "Workflow filters", exact: true })).toBeHidden();
    await expect(page.getByRole("checkbox", { name: "Hide completed workflows", exact: true })).toBeFocused();
    await expect(clearFilters(page)).toBeDisabled();
  });
});

test("counts each date and time bound once and removes the whole bound", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    const start = "2025-03-04T08:30:00.000Z";
    const end = "2025-03-04T19:20:00.000Z";
    const params = new URLSearchParams({ start_time: start, end_time: end, hidecompleted: "true" });
    await page.goto(`/workflows?${params}`);
    await expect(table(page)).toBeVisible();
    await filterCount(page, 3).click();
    await page.getByRole("button", { name: "Remove Start Time filter", exact: true }).click();
    await expectParam(page, "start_time", null);
    await expectParam(page, "end_time", end);
    await expectParam(page, "hidecompleted", "true");
    await expect(filterCount(page, 2)).toBeVisible();
    await page.keyboard.press("Escape");
    await table(page).getByRole("button", { name: "Filter Start Time", exact: true }).click();
    await expect(field(page, "Start date")).toHaveValue("");
    await expect(field(page, "Start time")).toHaveValue("");
    await page.keyboard.press("Escape");
    await clearFilters(page).click();
    await expect(page).toHaveURL(/\/workflows$/);
    await expectEmptyFilters(page);
    await expect(clearFilters(page)).toBeDisabled();
  });
});

test("selecting Completed after Hide completed clears the conflicting hide filter", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.goto("/workflows");
    const checkbox = page.getByRole("checkbox", { name: "Hide completed workflows", exact: true });
    await checkbox.check();
    await expectParam(page, "hidecompleted", "true");
    await table(page).getByRole("combobox", { name: "Filter by Status", exact: true }).click();
    await page.getByRole("option", { name: "Completed", exact: true }).click();
    await expectParam(page, "status", "COMPLETED");
    await expectParam(page, "hidecompleted", null);
    await expect(checkbox).not.toBeChecked();
    await expect(checkbox).toBeDisabled();
    await expect(table(page).getByText("No results.", { exact: true })).toHaveCount(0);
  });
});

test("keeps both column filters when their debounced updates run together", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.goto("/workflows");
    await expect(table(page).locator("tbody tr").first().locator("td").first()).not.toBeEmpty();

    await page.evaluate(() => {
      const browserWindow: Window = window;
      const scheduleTimer = browserWindow.setTimeout.bind(browserWindow);
      const cancelTimer = browserWindow.clearTimeout.bind(browserWindow);
      const pending = new Map<number, () => void>();
      let timerId = -1;
      // Run the filter callbacks in one task so React batches their state updates.
      browserWindow.setTimeout = (handler, delay, ...args) => {
        if (delay !== 500 || typeof handler !== "function") {
          return scheduleTimer(handler, delay, ...args);
        }
        const id = timerId--;
        pending.set(id, () => handler(...args));
        return id;
      };
      browserWindow.clearTimeout = (id) => {
        if (id === undefined || !pending.delete(id)) cancelTimer(id);
      };
      browserWindow.addEventListener("flush-workflow-filters", () => {
        browserWindow.setTimeout = scheduleTimer;
        browserWindow.clearTimeout = cancelTimer;
        for (const callback of pending.values()) callback();
      }, { once: true });
    });

    const filterBox = (column: string) => table(page)
      .locator("thead th")
      .filter({ hasText: column })
      .getByRole("textbox");
    await filterBox("Site").fill("RNO1");
    await filterBox("Device Name").fill("rno1-m04-c10-core1-cg1-tan-lab1");
    const request = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return workflowEndpoint.test(url.href) &&
        url.searchParams.get("site") === "RNO1" &&
        url.searchParams.get("device_name") === "rno1-m04-c10-core1-cg1-tan-lab1";
    });
    await page.evaluate(() => window.dispatchEvent(new Event("flush-workflow-filters")));
    await Promise.all([
      request,
      expectParam(page, "site", "RNO1"),
      expectParam(page, "device_name", "rno1-m04-c10-core1-cg1-tan-lab1"),
    ]);
    await expect(filterCount(page, 2)).toBeVisible();
  });
});

test("keeps bookmarked Completed and Hide completed filters editable without a conflict message", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    await page.goto("/workflows?status=COMPLETED&hidecompleted=true");
    const checkbox = page.getByRole("checkbox", { name: "Hide completed workflows", exact: true });
    await expect(checkbox).toBeChecked();
    await expect(checkbox).toBeEnabled();
    await expect(filterCount(page, 2)).toBeVisible();
    await expect(table(page).getByText("No results.", { exact: true })).toBeVisible();
    await expect(page.getByText(/hidden by status filter|turn off hide completed|conflicts with status/i)).toHaveCount(0);
    await checkbox.uncheck();
    await expectParam(page, "hidecompleted", null);
    await expectParam(page, "status", "COMPLETED");
    await expect(checkbox).toBeDisabled();
    await expect(filterCount(page, 1)).toBeVisible();
    await expect(table(page).getByText("No results.", { exact: true })).toHaveCount(0);
  });
});

test("scrolls the toolbar and column headers with the page and keeps filters aligned across fifty rows", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, async (page) => {
    const workflows = Array.from({ length: 80 }, (_, index) => ({
      id: `layout-workflow-${String(index + 1).padStart(3, "0")}`,
      workflow_type: "BackupWorkflow", workflow_input: {}, started_by: "operator",
      start_time: "2025-03-04T08:30:00Z", close_time: null,
      status: "RUNNING", pending_approval: false,
      search_attributes: {
        Site: ["PDX01"], User: ["operator"], DeviceName: [`LEAF-${index + 1}`],
        DeviceID: [String(index + 1)], DeviceRole: ["leaf"], DevicePlatform: ["Cumulus"],
      },
      href: `https://temporal.example.com/layout-workflow-${index + 1}`,
    }));
    await page.unroute(workflowEndpoint);
    await page.route(workflowEndpoint, async (route) => {
      const params = new URL(route.request().url()).searchParams;
      const limit = Number(params.get("limit") ?? 10);
      const pageIndex = Number(params.get("next_page_token") ?? 0);
      const offset = pageIndex * limit;
      await route.fulfill({
        status: 200,
        json: {
          workflows: workflows.slice(offset, offset + limit),
          next_page_token: offset + limit < workflows.length ? String(pageIndex + 1) : null,
          total_count: workflows.length, page_count: Math.ceil(workflows.length / limit),
        },
      });
    });
    await page.goto("/workflows");
    await expect(table(page).locator("tbody tr")).toHaveCount(10);
    const pageSize = page.getByRole("combobox", { name: "Rows per page", exact: true });
    if (await pageSize.evaluate((element) => element.tagName) === "SELECT") {
      await pageSize.selectOption("50");
    } else {
      await pageSize.click();
      const fiftyRows = page.getByRole("option", { name: "50 Rows", exact: true });
      await expect(fiftyRows).toBeVisible();
      await expect(fiftyRows).toBeInViewport();
      await fiftyRows.click();
    }
    await expect(table(page).locator("tbody tr")).toHaveCount(50);
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
    const card = page.getByTestId("workflow-table-card");
    const toolbar = card.getByTestId("nv-table-toolbar");
    const pagination = card.getByTestId("workflow-table-pagination");
    const scroller = card.getByTestId("workflow-table-scroll");
    await expect(card.getByRole("table", { name: "Workflow executions", exact: true })).toBeVisible();
    await expect(toolbar.getByRole("button", { name: "Clear filters", exact: true })).toBeDisabled();
    await expect(pagination.getByText("Page 1 of 2", { exact: true })).toBeVisible();
    await expect(pagination.getByText("80 workflows", { exact: true })).toBeVisible();
    await page.screenshot({ path: test.info().outputPath("workflow-table-top.png"), animations: "disabled" });

    await page.evaluate(() => window.scrollTo({ top: 900, behavior: "instant" }));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(800);
    // The toolbar and column headers scroll away with the page instead of sticking below the site header.
    await expect(toolbar.getByRole("checkbox", { name: "Hide completed workflows", exact: true })).not.toBeInViewport();
    await expect(table(page).locator("thead th").first()).not.toBeInViewport();
    expect(await toolbar.evaluate((element) => getComputedStyle(element).position)).not.toBe("sticky");
    expect(await table(page).locator("thead th").first().evaluate((element) => getComputedStyle(element).position)).not.toBe("sticky");
    await page.screenshot({ path: test.info().outputPath("workflow-table-scrolled.png"), animations: "disabled" });
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));

    const status = table(page).locator("thead").getByRole("combobox", { name: "Filter by Status", exact: true });
    if (await status.evaluate((element) => element.tagName) !== "SELECT") {
      await status.click();
      const failed = page.getByRole("option", { name: "Failed", exact: true });
      await expect(failed).toBeVisible();
      await expect(failed).toBeInViewport();
      await failed.focus();
      await page.keyboard.press("Escape");
      await expect(failed).toBeHidden();
    }

    await page.getByRole("button", { name: "Columns", exact: true }).click();
    for (const column of ["Device ID", "Device Role", "Device Platform"]) {
      await page.getByRole("checkbox", { name: `Toggle ${column} column`, exact: true }).check();
    }
    await page.keyboard.press("Escape");
    const before = await toolbar.boundingBox();
    await expect.poll(() => scroller.evaluate((element) => element.scrollWidth > element.clientWidth)).toBe(true);
    await scroller.evaluate((element) => { element.scrollLeft = element.scrollWidth; });
    await expect.poll(() => scroller.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
    const after = await toolbar.boundingBox();
    expect(Math.abs((after?.x ?? 0) - (before?.x ?? 0))).toBeLessThanOrEqual(1);
    const differences = await table(page).evaluate((element) => {
      const headers = [...element.querySelectorAll("thead th")];
      const cells = [...element.querySelectorAll("tbody tr:first-child td")];
      return headers.map((header, index) => {
        const head = header.getBoundingClientRect();
        const cell = cells[index].getBoundingClientRect();
        return { left: Math.abs(head.left - cell.left), width: Math.abs(head.width - cell.width) };
      });
    });
    expect(differences.length).toBeGreaterThan(8);
    for (const difference of differences) {
      expect(difference.left).toBeLessThanOrEqual(1);
      expect(difference.width).toBeLessThanOrEqual(1);
    }
    await expect(table(page).getByRole("button", { name: "Filter End Time", exact: true })).toBeInViewport();
    await table(page).getByRole("button", { name: "Filter End Time", exact: true }).click();
    const panel = page.getByTestId("nv-date-picker-content").filter({ visible: true });
    await expect(panel).toBeVisible();
    await test.info().attach("time-panel-position.json", {
      body: JSON.stringify({
        trigger: await table(page).getByRole("button", { name: "Filter End Time", exact: true }).boundingBox(),
        panel: await panel.boundingBox(),
        scroll: await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY })),
      }),
      contentType: "application/json",
    });
    await expect.poll(async () => {
      const bounds = await panel.boundingBox();
      return Boolean(bounds && bounds.x >= -1 && bounds.y >= -1 &&
        bounds.x + bounds.width <= 1441 && bounds.y + bounds.height <= 901);
    }).toBe(true);
    await field(page, "End time").focus();
    await expect(field(page, "End time")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(panel).toBeHidden();
    await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" }));
    await expect(pagination).toBeInViewport();
    const footer = await pagination.boundingBox();
    const grid = await table(page).boundingBox();
    expect(footer!.y).toBeGreaterThanOrEqual(grid!.y + grid!.height - 1);
    await expect(page.getByRole("button", { name: "Next", exact: true })).toBeEnabled();
    await page.setViewportSize({ width: 390, height: 844 });
    await scroller.evaluate((element) => { element.scrollLeft = 0; });
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
    await expect.poll(async () => (await card.boundingBox())!.x + (await card.boundingBox())!.width).toBeLessThanOrEqual(390);
    await page.screenshot({ path: test.info().outputPath("workflow-table-mobile.png"), animations: "disabled" });
  });
});
