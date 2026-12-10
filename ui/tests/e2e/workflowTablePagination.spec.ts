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
import { expect, test, type Locator, type Page } from "@playwright/test";

import { ALL_WORKFLOW_DATA } from "../../src/mocks/data/workflows";
import { setupApiMocks } from "./shared/apiMocks";

const workflowEndpoint = /.*\/v1\/workflow\/?(\?.*)?$/;
const workflowTable = (page: Page) =>
  page.getByRole("table", { name: "Workflow executions", exact: true });
const pagination = (page: Page) => page.getByTestId("workflow-table-pagination");

function requestGate() {
  let release = () => {};
  const promise = new Promise<void>((resolve) => { release = resolve; });
  return { promise, release };
}

async function choosePageSize(page: Page, size: number) {
  const select = pagination(page).getByRole("combobox", { name: "Rows per page", exact: true });
  if (await select.evaluate((element) => element.tagName) === "SELECT") {
    await select.selectOption(String(size));
  } else {
    await select.click();
    await page.getByRole("option", { name: `${size} Rows`, exact: true }).click();
  }
}

async function expectPage(
  page: Page,
  rows: Locator,
  expected: { size: number; page: number; pages: number; total: number; first: number; last: number; next: boolean }
) {
  await expect(rows).toHaveCount(expected.size);
  await expect(rows.first().getByRole("link").first())
    .toHaveText(`pagination-workflow-${String(expected.first).padStart(3, "0")}`);
  await expect(rows.last().getByRole("link").first())
    .toHaveText(`pagination-workflow-${String(expected.last).padStart(3, "0")}`);
  await expect(pagination(page).getByText(`Page ${expected.page} of ${expected.pages}`, { exact: true })).toBeVisible();
  await expect(pagination(page).getByText(`${expected.total} workflows`, { exact: true })).toBeVisible();
  const next = pagination(page).getByRole("button", { name: "Next", exact: true });
  if (expected.next) await expect(next).toBeEnabled();
  else await expect(next).toBeDisabled();
}

test("keeps workflow totals correct across row limits, cached pages, and filter scopes", async ({ browser, baseURL }) => {
  test.setTimeout(60000);
  const context = await browser.newContext({
    baseURL, serviceWorkers: "block", timezoneId: "UTC", reducedMotion: "reduce",
    viewport: { width: 1440, height: 1000 },
  });
  const page = await context.newPage();
  const initial = requestGate();
  const fifty = requestGate();
  const filtered = requestGate();
  const requests: URL[] = [];
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  try {
    await setupApiMocks(page);
    await page.addInitScript(() => {
      window.BYPASS_MSW = true;
      localStorage.removeItem("nvcm.workflowTable.pageSize");
    });
    const workflows = Array.from({ length: 200 }, (_, index) => ({
      id: `pagination-workflow-${String(index + 1).padStart(3, "0")}`,
      workflow_type: "BackupWorkflow", workflow_input: {}, started_by: "operator",
      start_time: "2025-03-04T08:30:00Z", close_time: null,
      status: "RUNNING", pending_approval: false,
      search_attributes: {
        Site: [index < 7 ? "RNO1" : "PDX01"], User: ["operator"],
        DeviceName: [`LEAF-${index + 1}`], DeviceID: [String(index + 1)],
      },
      href: `https://temporal.example.com/pagination-workflow-${index + 1}`,
    }));
    await page.unroute(workflowEndpoint);
    await page.route(workflowEndpoint, async (route) => {
      const url = new URL(route.request().url());
      requests.push(url);
      const site = url.searchParams.get("site");
      const limit = Number(url.searchParams.get("limit") ?? 10);
      const pageIndex = Number(url.searchParams.get("next_page_token") ?? 0);
      const matches = site ? workflows.filter((workflow) => workflow.search_attributes.Site[0] === site) : workflows;
      if (site) await filtered.promise;
      else if (limit === 50) await fifty.promise;
      else if (limit === 10) await initial.promise;
      const offset = pageIndex * limit;
      await route.fulfill({
        status: 200,
        json: {
          workflows: matches.slice(offset, offset + limit),
          next_page_token: offset + limit < matches.length ? String(pageIndex + 1) : null,
          total_count: matches.length,
          // A stale page_count must not override the total count and selected limit.
          page_count: !site && limit === 10 ? 1 : Math.ceil(matches.length / limit),
        },
      });
    });

    await page.goto("/workflows");
    const footer = pagination(page);
    const rows = workflowTable(page).locator("tbody tr");
    await expect.poll(() => requests.some((url) => url.searchParams.get("limit") === "10")).toBe(true);
    await expect(footer.getByText(/loading/i).first()).toBeVisible();
    await expect(footer.getByText(/^Page 1 of (0|1)$/)).toHaveCount(0);
    await expect(footer.getByText("0 workflows", { exact: true })).toHaveCount(0);
    initial.release();
    await expectPage(page, rows, { size: 10, page: 1, pages: 20, total: 200, first: 1, last: 10, next: true });

    await footer.getByRole("button", { name: "Next", exact: true }).click();
    await expectPage(page, rows, { size: 10, page: 2, pages: 20, total: 200, first: 11, last: 20, next: true });
    await expect.poll(() => requests.some((url) => url.searchParams.get("limit") === "10" &&
      url.searchParams.get("next_page_token") === "1")).toBe(true);

    await choosePageSize(page, 50);
    await expect.poll(() => requests.some((url) => url.searchParams.get("limit") === "50" &&
      !url.searchParams.has("next_page_token"))).toBe(true);
    await expect(footer.getByText("200 workflows", { exact: true })).toBeVisible();
    await expect(footer.getByText("Page 1 of 4", { exact: true })).toBeVisible();
    fifty.release();
    await expectPage(page, rows, { size: 50, page: 1, pages: 4, total: 200, first: 1, last: 50, next: true });

    await choosePageSize(page, 100);
    await expectPage(page, rows, { size: 100, page: 1, pages: 2, total: 200, first: 1, last: 100, next: true });
    await expect.poll(() => requests.some((url) => url.searchParams.get("limit") === "100" &&
      !url.searchParams.has("next_page_token"))).toBe(true);
    await footer.getByRole("button", { name: "Next", exact: true }).click();
    await expectPage(page, rows, { size: 100, page: 2, pages: 2, total: 200, first: 101, last: 200, next: false });

    await choosePageSize(page, 10);
    await expectPage(page, rows, { size: 10, page: 1, pages: 20, total: 200, first: 1, last: 10, next: true });
    await expect.poll(() => page.evaluate(() => localStorage.getItem("nvcm.workflowTable.pageSize"))).toBe("10");

    const site = workflowTable(page).locator("thead th").filter({ hasText: "Site" }).getByRole("textbox");
    await site.fill("RNO1");
    await expect.poll(() => requests.some((url) => url.searchParams.get("site") === "RNO1")).toBe(true);
    await expect(footer.getByText(/loading/i).first()).toBeVisible();
    await expect(footer.getByText("200 workflows", { exact: true })).toHaveCount(0);
    filtered.release();
    await expectPage(page, rows, { size: 7, page: 1, pages: 1, total: 7, first: 1, last: 7, next: false });

    await page.getByRole("button", { name: "Columns", exact: true }).click();
    await page.getByRole("checkbox", { name: "Toggle Site column", exact: true }).uncheck();
    await page.keyboard.press("Escape");
    await expect(workflowTable(page).locator("thead").getByText("Site", { exact: true })).toHaveCount(0);
    await expect(footer.getByText("7 workflows", { exact: true })).toBeVisible();
    await expect(footer.getByText("Page 1 of 1", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Clear filters", exact: true }).click();
    await expectPage(page, rows, { size: 10, page: 1, pages: 20, total: 200, first: 1, last: 10, next: true });
    await expect.poll(() => new URL(page.url()).searchParams.get("site")).toBeNull();
  } finally {
    initial.release();
    fifty.release();
    filtered.release();
    await context.close();
    expect.soft(errors).toEqual([]);
  }
});

test("derives page counts for the shared 39-workflow dataset without changing its total", async ({ browser, baseURL }) => {
  const context = await browser.newContext({
    baseURL, serviceWorkers: "block", reducedMotion: "reduce",
    viewport: { width: 1440, height: 1000 },
  });
  const page = await context.newPage();
  const requestedLimits: number[] = [];
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  try {
    await setupApiMocks(page);
    await page.addInitScript(() => { window.BYPASS_MSW = true; });
    await page.unroute(workflowEndpoint);
    await page.route(workflowEndpoint, async (route) => {
      const params = new URL(route.request().url()).searchParams;
      const limit = Number(params.get("limit") ?? 10);
      const pageIndex = Number(params.get("next_page_token") ?? 0);
      const offset = pageIndex * limit;
      requestedLimits.push(limit);
      await route.fulfill({
        status: 200,
        json: {
          workflows: ALL_WORKFLOW_DATA.workflows.slice(offset, offset + limit),
          next_page_token: offset + limit < ALL_WORKFLOW_DATA.workflows.length ? String(pageIndex + 1) : null,
          total_count: ALL_WORKFLOW_DATA.workflows.length,
          page_count: 1,
        },
      });
    });

    await page.goto("/workflows");
    await expect(workflowTable(page).locator("tbody tr")).toHaveCount(10);
    await expect(pagination(page).getByText("Page 1 of 4", { exact: true })).toBeVisible();
    await expect(pagination(page).getByText("39 workflows", { exact: true })).toBeVisible();
    await expect(pagination(page).getByRole("button", { name: "Next", exact: true })).toBeEnabled();

    for (const size of [50, 100]) {
      await choosePageSize(page, size);
      await expect.poll(() => requestedLimits.includes(size)).toBe(true);
      await expect(workflowTable(page).locator("tbody tr")).toHaveCount(39);
      await expect(pagination(page).getByText("Page 1 of 1", { exact: true })).toBeVisible();
      await expect(pagination(page).getByText("39 workflows", { exact: true })).toBeVisible();
      await expect(pagination(page).getByRole("button", { name: "Next", exact: true })).toBeDisabled();
    }

    await choosePageSize(page, 10);
    await expect(workflowTable(page).locator("tbody tr")).toHaveCount(10);
    await expect(pagination(page).getByText("Page 1 of 4", { exact: true })).toBeVisible();
    await expect(pagination(page).getByText("39 workflows", { exact: true })).toBeVisible();
    await expect(pagination(page).getByRole("button", { name: "Next", exact: true })).toBeEnabled();
  } finally {
    await context.close();
    expect.soft(errors).toEqual([]);
  }
});
