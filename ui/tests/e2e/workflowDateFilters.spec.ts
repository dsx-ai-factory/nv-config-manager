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

const filterLabels = ["Start date", "Start time", "End date", "End time"];
const filter = (page: Page, label: string) =>
  page.getByLabel(label, { exact: true }).filter({ visible: true });

async function openTimeFilter(page: Page, bound: "Start" | "End") {
  if (!await filter(page, `${bound} date`).isVisible()) {
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: `Filter ${bound} Time`, exact: true }).click();
    await expect(filter(page, `${bound} date`)).toBeVisible();
  }
}

async function fillFilter(page: Page, label: string, value: string) {
  await openTimeFilter(page, label.startsWith("Start") ? "Start" : "End");
  await filter(page, label).fill(value);
}

async function expectFilterValue(page: Page, label: string, value: string) {
  await openTimeFilter(page, label.startsWith("Start") ? "Start" : "End");
  await expect(filter(page, label)).toHaveValue(value);
}

async function applyFilter(page: Page, bound: "Start" | "End") {
  const popup = page.getByRole("dialog", { name: `${bound} time filter`, exact: true });
  await popup.getByTestId("nv-date-picker-calendar-apply-button").click();
  await expect(popup).toBeHidden();
}

async function expectNoFilterRequest(page: Page, requests: URL[], count: number, url: string) {
  await page.waitForTimeout(650);
  expect(requests).toHaveLength(count);
  expect(page.url()).toBe(url);
}

const timezones = [
  {
    name: "UTC", timezoneId: "UTC", date: "2025-03-04",
    start: "2025-03-04T13:45:00.000Z", midnight: "2025-03-04T00:00:00.000Z",
    end: "2025-03-04T23:59:00.000Z", evening: "2025-03-04T19:20:00.000Z",
  },
  {
    name: "New York", timezoneId: "America/New_York", date: "2025-03-04",
    start: "2025-03-04T18:45:00.000Z", midnight: "2025-03-04T05:00:00.000Z",
    end: "2025-03-05T04:59:00.000Z", evening: "2025-03-05T00:20:00.000Z",
  },
  {
    name: "Tokyo", timezoneId: "Asia/Tokyo", date: "2025-03-04",
    start: "2025-03-04T04:45:00.000Z", midnight: "2025-03-03T15:00:00.000Z",
    end: "2025-03-04T14:59:00.000Z", evening: "2025-03-04T10:20:00.000Z",
  },
  {
    name: "New York daylight saving transition", timezoneId: "America/New_York", date: "2025-03-09",
    start: "2025-03-09T17:45:00.000Z", midnight: "2025-03-09T05:00:00.000Z",
    end: "2025-03-10T03:59:00.000Z", evening: "2025-03-09T23:20:00.000Z",
  },
];

async function withWorkflowPage(
  browser: Browser,
  baseURL: string | undefined,
  timezoneId: string,
  run: (page: Page, requests: URL[]) => Promise<void>
) {
  const context = await browser.newContext({
    baseURL, timezoneId, serviceWorkers: "block", viewport: { width: 1440, height: 1000 },
  });
  const page = await context.newPage();
  const requests: URL[] = [];
  const pageErrors: string[] = [];
  const controlWarnings: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (request.method() === "GET" && /\/v1\/workflow\/?$/.test(url.pathname)) requests.push(url);
  });
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("console", (message) => {
    if (["warning", "error"].includes(message.type()) &&
      /uncontrolled.*controlled|controlled.*uncontrolled|both.*value.*defaultValue|both.*checked.*defaultChecked/i.test(message.text())) {
      controlWarnings.push(message.text());
    }
  });
  try {
    await setupApiMocks(page);
    await page.addInitScript(() => { window.BYPASS_MSW = true; });
    await run(page, requests);
  } finally {
    await test.info().attach("date-filter-diagnostics.json", {
      body: JSON.stringify({ timezoneId, requests: requests.map(String), pageErrors, controlWarnings }, null, 2),
      contentType: "application/json",
    });
    await context.close();
    expect.soft(pageErrors).toEqual([]);
    expect.soft(controlWarnings).toEqual([]);
  }
}

async function openWorkflows(page: Page, requests: URL[], search = "") {
  await page.goto(`/workflows${search}`);
  await expect(page.getByRole("button", { name: "Clear filters", exact: true })).toBeVisible();
  await expect.poll(() => requests.length).toBeGreaterThan(0);
}

async function expectParam(page: Page, requests: URL[], name: string, value: string | null) {
  await expect.poll(() => new URL(page.url()).searchParams.get(name)).toBe(value);
  await expect.poll(() => requests.at(-1)?.searchParams.get(name)).toBe(value);
}

test("typed dates retain focus and validate incomplete text after blur", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, "UTC", async (page, requests) => {
    await openWorkflows(page, requests);
    await openTimeFilter(page, "Start");
    const input = filter(page, "Start date");
    const popup = page.getByRole("dialog", { name: "Start time filter", exact: true });
    const apply = popup.getByTestId("nv-date-picker-calendar-apply-button");
    await input.pressSequentially("2025-0");
    await expect(popup.getByRole("alert")).toHaveCount(0);
    await expect(apply).toBeDisabled();
    await input.pressSequentially("3-05");
    await expect(input).toBeFocused();
    await expect(input).toHaveValue("2025-03-05");
    await expect(apply).toBeEnabled();
    await input.fill("2025-0");
    await expect(apply).toBeDisabled();
    await expect(popup.getByRole("alert")).toHaveCount(0);
    await input.press("Tab");
    await expect(popup.getByRole("alert")).toHaveText("Enter a valid date as YYYY-MM-DD.");
    await input.fill("");
    await expect(input).toBeFocused();
    await expect(input).toHaveValue("");
    await expect(popup.getByRole("alert")).toHaveCount(0);
    await expect(apply).toBeDisabled();
  });
});

for (const zone of timezones) {
  test(`${zone.name}: workflow date/time filters preserve URL, backend and clear semantics`, async ({ browser, baseURL }) => {
    await withWorkflowPage(browser, baseURL, zone.timezoneId, async (page, requests) => {
      await openWorkflows(page, requests);
      for (const label of filterLabels) await expectFilterValue(page, label, "");
      await fillFilter(page, "Start time", "13:45");
      await expectParam(page, requests, "start_time", null);
      await fillFilter(page, "Start date", zone.date);
      await expectParam(page, requests, "start_time", null);
      await applyFilter(page, "Start");
      await expectParam(page, requests, "start_time", zone.start);
      await fillFilter(page, "Start time", "");
      await expectParam(page, requests, "start_time", zone.start);
      await applyFilter(page, "Start");
      await expectParam(page, requests, "start_time", zone.midnight);
      await expectFilterValue(page, "Start time", "00:00");
      await fillFilter(page, "End date", zone.date);
      await expectParam(page, requests, "end_time", null);
      await applyFilter(page, "End");
      await expectParam(page, requests, "end_time", zone.end);
      await expectFilterValue(page, "End time", "23:59");
      await fillFilter(page, "End time", "19:20");
      await expectParam(page, requests, "end_time", zone.end);
      await applyFilter(page, "End");
      await expectParam(page, requests, "end_time", zone.evening);
      await fillFilter(page, "End time", "");
      await applyFilter(page, "End");
      await expectParam(page, requests, "end_time", zone.end);
      await expectFilterValue(page, "End time", "23:59");
      await fillFilter(page, "End time", "19:20");
      await applyFilter(page, "End");
      await expectParam(page, requests, "end_time", zone.evening);
      await fillFilter(page, "Start time", "13:45");
      await applyFilter(page, "Start");
      await expectParam(page, requests, "start_time", zone.start);
      await page.reload();
      await expectFilterValue(page, "Start date", zone.date);
      await expectFilterValue(page, "Start time", "13:45");
      await expectFilterValue(page, "End date", zone.date);
      await expectFilterValue(page, "End time", "19:20");
      await expectParam(page, requests, "start_time", zone.start);
      await expectParam(page, requests, "end_time", zone.evening);
      await fillFilter(page, "Start date", "");
      await expectParam(page, requests, "start_time", zone.start);
      await page.getByRole("button", { name: "Clear start time filter", exact: true }).click();
      await expectParam(page, requests, "start_time", null);
      await expectFilterValue(page, "Start date", "");
      await expectFilterValue(page, "Start time", "");
      await fillFilter(page, "End date", "");
      await expectParam(page, requests, "end_time", zone.evening);
      await page.getByRole("button", { name: "Clear end time filter", exact: true }).click();
      await expectParam(page, requests, "end_time", null);
      await expectFilterValue(page, "End time", "");
      await fillFilter(page, "Start time", "13:45");
      await expectParam(page, requests, "start_time", null);
      await fillFilter(page, "Start date", zone.date);
      await applyFilter(page, "Start");
      await expectParam(page, requests, "start_time", zone.start);
      await fillFilter(page, "End date", zone.date);
      await applyFilter(page, "End");
      await expectParam(page, requests, "end_time", zone.end);
      await page.getByRole("button", { name: "Clear filters", exact: true }).click();
      for (const label of filterLabels) await expectFilterValue(page, label, "");
      await expectParam(page, requests, "start_time", null);
      await expectParam(page, requests, "end_time", null);
      await expect(page).toHaveURL(/\/workflows$/);
    });
  });
}

for (const zone of [
  {
    name: "UTC", timezoneId: "UTC", todayDate: "2025-03-05", todayTime: "02:17",
    initialStartDate: "2025-03-01", initialStartTime: "13:00",
    initialEndDate: "2025-03-10", initialEndTime: "21:00",
    editedValue: "2025-03-05T09:10:00.000Z",
  },
  {
    name: "New York", timezoneId: "America/New_York", todayDate: "2025-03-04", todayTime: "21:17",
    initialStartDate: "2025-03-01", initialStartTime: "08:00",
    initialEndDate: "2025-03-10", initialEndTime: "17:00",
    editedValue: "2025-03-04T14:10:00.000Z",
  },
]) {
  test(`${zone.name}: Today, Apply and Cancel keep workflow date/time drafts separate from active filters`, async ({ browser, baseURL }) => {
    await withWorkflowPage(browser, baseURL, zone.timezoneId, async (page, requests) => {
      await page.clock.setFixedTime(new Date("2025-03-05T02:17:44Z"));
      const initialStart = "2025-03-01T13:00:00.000Z";
      const initialEnd = "2025-03-10T21:00:00.000Z";
      const todayValue = "2025-03-05T02:17:00.000Z";

      for (const bound of ["Start", "End"] as const) {
        await openWorkflows(page, requests, `?${new URLSearchParams({ start_time: initialStart, end_time: initialEnd })}`);
        await expectParam(page, requests, "start_time", initialStart);
        await expectParam(page, requests, "end_time", initialEnd);
        await openTimeFilter(page, bound);
        const popup = page.getByRole("dialog", { name: `${bound} time filter`, exact: true });
        const date = filter(page, `${bound} date`);
        const time = filter(page, `${bound} time`);
        const parameter = bound === "Start" ? "start_time" : "end_time";
        const oppositeParameter = bound === "Start" ? "end_time" : "start_time";
        const oppositeValue = bound === "Start" ? initialEnd : initialStart;
        const initialDate = bound === "Start" ? zone.initialStartDate : zone.initialEndDate;
        const initialTime = bound === "Start" ? zone.initialStartTime : zone.initialEndTime;
        await expect(date).toHaveValue(initialDate);
        await expect(time).toHaveValue(initialTime);

        let requestCount = requests.length;
        let url = page.url();
        await popup.getByTestId("nv-date-picker-calendar-today-button").click();
        await expect(date).toHaveValue(zone.todayDate);
        await expect(time).toHaveValue(zone.todayTime);
        await expect(date).toBeFocused();
        await expectNoFilterRequest(page, requests, requestCount, url);
        await applyFilter(page, bound);
        await expectParam(page, requests, parameter, todayValue);
        await expectParam(page, requests, oppositeParameter, oppositeValue);
        expect(requests.length).toBeGreaterThan(requestCount);

        await openTimeFilter(page, bound);
        await expect(date).toHaveValue(zone.todayDate);
        await expect(time).toHaveValue(zone.todayTime);
        requestCount = requests.length;
        url = page.url();
        await date.fill("2025-03-06");
        await time.fill("07:45");
        await expect(date).toHaveValue("2025-03-06");
        await expect(time).toHaveValue("07:45");
        await expectNoFilterRequest(page, requests, requestCount, url);
        await popup.getByTestId("nv-date-picker-calendar-cancel-button").click();
        await expect(date).toHaveValue(zone.todayDate);
        await expect(time).toHaveValue(zone.todayTime);
        await expect(date).toBeFocused();
        await date.fill("2025-0");
        await expect(popup.getByTestId("nv-date-picker-calendar-apply-button")).toBeDisabled();
        await popup.getByTestId("nv-date-picker-calendar-cancel-button").click();
        await expect(date).toHaveValue(zone.todayDate);
        await expect(time).toHaveValue(zone.todayTime);
        await expect(popup.getByRole("alert")).toHaveCount(0);
        await expectNoFilterRequest(page, requests, requestCount, url);
        await expectParam(page, requests, parameter, todayValue);
        await expectParam(page, requests, oppositeParameter, oppositeValue);

        await page.keyboard.press("Escape");
        await expect(popup).toBeHidden();
        await openTimeFilter(page, bound);
        await expect(date).toHaveValue(zone.todayDate);
        await expect(time).toHaveValue(zone.todayTime);
        requestCount = requests.length;
        url = page.url();
        await time.fill("09:10");
        await expectNoFilterRequest(page, requests, requestCount, url);
        await page.keyboard.press("Escape");
        await expect(popup).toBeHidden();
        await openTimeFilter(page, bound);
        await expect(date).toHaveValue(zone.todayDate);
        await expect(time).toHaveValue(zone.todayTime);
        await time.fill("09:10");
        await applyFilter(page, bound);
        await expectParam(page, requests, parameter, zone.editedValue);
        await expectParam(page, requests, oppositeParameter, oppositeValue);
        expect(requests.length).toBeGreaterThan(requestCount);

        await openTimeFilter(page, bound);
        await popup.getByRole("button", { name: `Clear ${bound.toLowerCase()} time filter`, exact: true }).click();
        await expectParam(page, requests, parameter, null);
        await expectParam(page, requests, oppositeParameter, oppositeValue);
      }
    });
  });
}

test("workflow calendar drafts, Apply, keyboard clearing and native fallback remain usable", async ({ browser, baseURL }) => {
  await withWorkflowPage(browser, baseURL, "UTC", async (page, requests) => {
    await page.clock.setFixedTime(new Date("2025-03-04T12:00:00Z"));
    await openWorkflows(page, requests);
    await openTimeFilter(page, "Start");
    const date = filter(page, "Start date");
    const time = filter(page, "Start time");
    await time.fill("08:30");
    await expectParam(page, requests, "start_time", null);
    await date.focus();
    await expect(date).toBeFocused();
    const enhanced = await date.getAttribute("type") !== "date";
    test.info().annotations.push({ type: "date-control", description: enhanced ? "enhanced calendar" : "native fallback" });
    if (enhanced) {
      const popup = page.getByTestId("nv-date-picker-content").filter({ visible: true });
      const fifthDay = () => popup.locator('[data-testid="nv-date-picker-calendar-day"]:not([aria-disabled="true"]):not(:disabled)')
        .filter({ hasText: /^5$/ });
      await expect(popup).toBeVisible();
      await fifthDay().click();
      await expect(date).toHaveValue("2025-03-05");
      await expect(fifthDay()).toBeFocused();
      await page.keyboard.press("ArrowRight");
      const sixthDay = popup.getByRole("button", { name: /March 6th, 2025/ });
      await expect(sixthDay).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(date).toHaveValue("2025-03-06");
      await expect(sixthDay).toBeFocused();
      await expectParam(page, requests, "start_time", null);
      await popup.getByTestId("nv-date-picker-calendar-cancel-button").click();
      await expect(date).toHaveValue("");
      await expect(time).toHaveValue("");
      await expectParam(page, requests, "start_time", null);
      const today = popup.getByTestId("nv-date-picker-calendar-today-button");
      await today.focus();
      await expect(today).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(popup).toBeHidden();
      await openTimeFilter(page, "Start");
      await expect(popup).toBeVisible();
      await time.fill("08:30");
      await fifthDay().click();
      await expect(date).toHaveValue("2025-03-05");
      await expectParam(page, requests, "start_time", null);
      await popup.getByTestId("nv-date-picker-calendar-apply-button").click();
      await expect(popup).toBeHidden();
      await expect(page.getByRole("button", { name: "Filter Start Time", exact: true })).toBeFocused();
    } else {
      await date.fill("2025-03-05");
      await expectParam(page, requests, "start_time", null);
      await applyFilter(page, "Start");
    }
    await expectFilterValue(page, "Start date", "2025-03-05");
    await expectParam(page, requests, "start_time", "2025-03-05T08:30:00.000Z");
    if (enhanced) {
      await date.press("ControlOrMeta+A");
      await date.press("Backspace");
    } else {
      await date.fill("");
    }
    await openTimeFilter(page, "Start");
    await time.focus();
    await expectParam(page, requests, "start_time", "2025-03-05T08:30:00.000Z");
    await expectFilterValue(page, "Start date", "");
    await page.getByRole("button", { name: "Clear start time filter", exact: true }).click();
    await expectParam(page, requests, "start_time", null);
    await expectFilterValue(page, "Start time", "");
    await fillFilter(page, "Start time", "08:30");
    await fillFilter(page, "Start date", "2025-03-06");
    await expectFilterValue(page, "Start date", "2025-03-06");
    await expectParam(page, requests, "start_time", null);
    await applyFilter(page, "Start");
    await expectParam(page, requests, "start_time", "2025-03-06T08:30:00.000Z");
  });
});

for (const width of [1440, 390]) {
  test(`workflow month and year menus remain usable at ${width}px`, async ({ browser, baseURL }) => {
    await withWorkflowPage(browser, baseURL, "UTC", async (page, requests) => {
      await page.setViewportSize({ width, height: 600 });
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.clock.setFixedTime(new Date("2026-12-09T12:00:00Z"));
      const workflows = Array.from({ length: 50 }, (_, index) => ({
        id: `calendar-scroll-${index}`,
        workflow_type: "BackupWorkflow", workflow_input: {}, started_by: "operator",
        start_time: "2026-12-09T08:30:00Z", close_time: null,
        status: "RUNNING", pending_approval: false,
        search_attributes: { Site: ["PDX01"], User: ["operator"] },
        href: `https://temporal.example.com/calendar-scroll-${index}`,
      }));
      await page.route(/.*\/v1\/workflow\/?(\?.*)?$/, async (route) => {
        await route.fulfill({
          status: 200,
          json: { workflows, next_page_token: null, total_count: 50, page_count: 1 },
        });
      });
      await openWorkflows(page, requests);
      const table = page.getByRole("table", { name: "Workflow executions", exact: true });
      await expect(table.locator("tbody tr")).toHaveCount(10);
      await page.getByRole("combobox", { name: "Rows per page", exact: true }).click();
      await page.getByRole("option", { name: "50 Rows", exact: true }).click();
      await expect(table.locator("tbody tr")).toHaveCount(50);
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollHeight > window.innerHeight)).toBe(true);
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
      const scroller = page.getByTestId("workflow-table-scroll");

      const popup = page.getByTestId("nv-date-picker-content").filter({ visible: true });
      const bounds = [
        {
          label: "Start", parameter: "start_time", month: "April", year: "2024",
          day: /April 5th, 2024/, date: "2024-04-05", time: "08:30",
          expected: "2024-04-05T08:30:00.000Z",
        },
        {
          label: "End", parameter: "end_time", month: "May", year: "2026",
          day: /May 17th, 2026/, date: "2026-05-17", time: "19:20",
          expected: "2026-05-17T19:20:00.000Z",
        },
      ] as const;

      const chooseCalendarOption = async (current: string, next: string) => {
        const trigger = popup.getByTestId("nv-date-picker-calendar-dropdown")
          .filter({ hasText: new RegExp(`^${current}$`) });
        const before = await popup.boundingBox();
        expect(before).not.toBeNull();
        const scrollBefore = await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY }));
        const tableScrollBefore = await scroller.evaluate((element) => ({ x: element.scrollLeft, y: element.scrollTop }));
        const menuId = await trigger.getAttribute("aria-controls");
        expect(menuId).toBeTruthy();
        const menu = page.locator(`[id=${JSON.stringify(menuId)}]`);

        await trigger.click();
        await expect(trigger).toHaveAttribute("aria-expanded", "true");
        await expect(menu).toBeVisible();
        // The selected item must be revealed inside its menu without scrolling
        // the document or the workflow table behind the calendar.
        const selected = menu.getByRole("menuitem", { name: current, exact: true });
        await expect(selected).toBeInViewport();
        await expect(selected).toBeFocused();
        await page.keyboard.press("ArrowUp");
        await expect(selected).not.toBeFocused();
        await expect(menu.locator(":focus")).toHaveCount(1);
        await page.keyboard.press("Escape");
        await expect(menu).toBeHidden();
        await expect(trigger).toBeFocused();
        await expect(popup).toBeVisible();
        expect(await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY })))
          .toEqual(scrollBefore);
        await trigger.click();
        await expect(selected).toBeFocused();
        await page.evaluate(() => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
        expect(await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY })))
          .toEqual(scrollBefore);
        expect(await scroller.evaluate((element) => ({ x: element.scrollLeft, y: element.scrollTop })))
          .toEqual(tableScrollBefore);
        const opened = await popup.boundingBox();
        expect(opened).not.toBeNull();
        expect(Math.abs(opened!.x - before!.x)).toBeLessThanOrEqual(1);
        expect(Math.abs(opened!.y - before!.y)).toBeLessThanOrEqual(1);
        const option = menu.getByRole("menuitem", { name: next, exact: true });
        await option.scrollIntoViewIfNeeded();
        await expect(option).toBeVisible();
        await expect(option).toBeEnabled();
        await expect(option).toBeInViewport();
        await option.click({ trial: true });

        const after = await popup.boundingBox();
        expect(after).not.toBeNull();
        expect(Math.abs(after!.x - before!.x)).toBeLessThanOrEqual(1);
        expect(Math.abs(after!.y - before!.y)).toBeLessThanOrEqual(1);
        expect(await page.evaluate(() => ({ x: window.scrollX, y: window.scrollY })))
          .toEqual(scrollBefore);

        await option.click();
        await expect(menu).toBeHidden();
        await expect(popup).toBeVisible();
        await expect(popup.getByTestId("nv-date-picker-calendar-dropdown")
          .filter({ hasText: new RegExp(`^${next}$`) })).toBeVisible();
      };

      for (const bound of bounds) {
        const date = filter(page, `${bound.label} date`);
        await fillFilter(page, `${bound.label} time`, bound.time);
        await openTimeFilter(page, bound.label);
        test.skip(await date.getAttribute("type") === "date", "Native date fallback has no custom month/year menus");
        await expect(popup).toBeVisible();
        await expect(popup.getByTestId("nv-date-picker-calendar-apply-button")).toBeDisabled();

        await chooseCalendarOption("December", bound.month);
        await chooseCalendarOption("2026", bound.year);
        await expect(date).toHaveValue("");
        await expectParam(page, requests, bound.parameter, null);
        await expect(popup.getByTestId("nv-date-picker-calendar-apply-button")).toBeDisabled();

        await popup.getByRole("button", { name: bound.day }).click();
        await expect(date).toHaveValue(bound.date);
        await expectParam(page, requests, bound.parameter, null);
        await popup.getByTestId("nv-date-picker-calendar-apply-button").click();
        await expect(popup).toBeHidden();
        await expectFilterValue(page, `${bound.label} date`, bound.date);
        await expectParam(page, requests, bound.parameter, bound.expected);
      }

      await page.reload();
      for (const bound of bounds) {
        await expectFilterValue(page, `${bound.label} date`, bound.date);
        await expectFilterValue(page, `${bound.label} time`, bound.time);
        await expectParam(page, requests, bound.parameter, bound.expected);
      }
    });
  });
}

for (const width of [1440, 390, 320]) {
  test(`workflow footer actions align at ${width}px`, async ({ browser, baseURL }) => {
    await withWorkflowPage(browser, baseURL, "America/Los_Angeles", async (page, requests) => {
      await page.setViewportSize({ width, height: 1000 });
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.clock.setFixedTime(new Date("2025-03-04T12:00:00Z"));
      await openWorkflows(page, requests);

      for (const bound of ["Start", "End"] as const) {
        await openTimeFilter(page, bound);
        const popup = page.getByRole("dialog", { name: `${bound} time filter`, exact: true });
        const clear = popup.getByRole("button", {
          name: `Clear ${bound.toLowerCase()} time filter`, exact: true,
        });
        const today = popup.getByTestId("nv-date-picker-calendar-today-button");
        const parameter = bound === "Start" ? "start_time" : "end_time";
        const screenshot = `.cache/workflow-table-unified/footer-actions/${test.info().project.name}-${width}-${bound.toLowerCase()}`;

        const expectAligned = async (...actions: Locator[]) => {
          await expect(popup).toBeInViewport({ ratio: 1 });
          const popupBounds = await popup.boundingBox();
          const viewport = page.viewportSize();
          expect(popupBounds).not.toBeNull();
          expect(viewport).not.toBeNull();
          const horizontalMargin = viewport!.width >= popupBounds!.width + 16 ? 8 : 0;
          const verticalMargin = viewport!.height >= popupBounds!.height + 16 ? 8 : 0;
          expect(popupBounds!.x).toBeGreaterThanOrEqual(horizontalMargin - 1);
          expect(popupBounds!.y).toBeGreaterThanOrEqual(verticalMargin - 1);
          expect(popupBounds!.x + popupBounds!.width).toBeLessThanOrEqual(viewport!.width - horizontalMargin + 1);
          expect(popupBounds!.y + popupBounds!.height).toBeLessThanOrEqual(viewport!.height - verticalMargin + 1);

          const bounds = await Promise.all([clear, ...actions].map((action) => action.boundingBox()));
          for (const actionBounds of bounds) expect(actionBounds).not.toBeNull();
          const clearBounds = bounds[0]!;
          for (const actionBounds of bounds.slice(1)) {
            expect(Math.abs(actionBounds!.y - clearBounds.y)).toBeLessThanOrEqual(1);
            expect(Math.abs(actionBounds!.y + actionBounds!.height / 2 - clearBounds.y - clearBounds.height / 2))
              .toBeLessThanOrEqual(1);
            expect(Math.abs(actionBounds!.height - clearBounds.height)).toBeLessThanOrEqual(1);
          }
          const ordered = bounds.map((actionBounds) => actionBounds!).sort((left, right) => left.x - right.x);
          for (let index = 1; index < ordered.length; index += 1) {
            expect(ordered[index].x - ordered[index - 1].x - ordered[index - 1].width)
              .toBeGreaterThanOrEqual(4);
          }
        };

        await expect(popup.getByText("Local time (America/Los_Angeles)", { exact: true })).toBeVisible();
        await expect(today).toBeVisible();
        await expect(clear).toBeDisabled();
        await expectAligned(today);
        await expectParam(page, requests, parameter, null);
        await popup.screenshot({ path: `${screenshot}-today.png`, animations: "disabled" });

        await filter(page, `${bound} time`).fill("08:30");
        await popup.getByRole("button", { name: /March 5th, 2025/ }).click();
        const cancel = popup.getByTestId("nv-date-picker-calendar-cancel-button");
        const apply = popup.getByTestId("nv-date-picker-calendar-apply-button");
        await expect(apply).toBeVisible();
        await expectAligned(cancel, apply);
        await expect(filter(page, `${bound} date`)).toHaveValue("2025-03-05");
        await expectParam(page, requests, parameter, null);
        await popup.screenshot({ path: `${screenshot}-apply.png`, animations: "disabled" });

        await popup.getByTestId("nv-date-picker-calendar-cancel-button").click();
        await today.focus();
        await expect(today).toBeFocused();
        await page.keyboard.press("Escape");
        await expect(popup).toBeHidden();
        await expectParam(page, requests, parameter, null);
      }
    });
  });
}
