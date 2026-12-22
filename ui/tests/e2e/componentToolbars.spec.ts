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

async function bounds(locator: Locator) {
  await expect(locator).toBeVisible();
  return (await locator.boundingBox())!;
}

async function expectNoPageOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(await page.evaluate(() => document.documentElement.clientWidth));
}

test("workflow reset stays beside its filters and the pagination label stays centered on wide screens", async ({ page }) => {
  await page.setViewportSize({ width: 4000, height: 1200 });
  await page.goto("/workflows?status=RUNNING");
  const filters = page.getByRole("button", { name: "1 filter active", exact: true });
  const reset = page.getByRole("button", { name: "Clear filters", exact: true });
  const filterBounds = await bounds(filters);
  const resetBounds = await bounds(reset);
  expect(resetBounds.y + resetBounds.height / 2).toBeCloseTo(filterBounds.y + filterBounds.height / 2, 0);
  expect(resetBounds.x - filterBounds.x - filterBounds.width).toBeLessThanOrEqual(16);

  const table = page.getByRole("table", { name: "Workflow executions", exact: true });
  const search = table.getByPlaceholder("Search...").first();
  expect((await bounds(search)).width).toBeLessThanOrEqual(384);
  const pagination = page.getByTestId("workflow-table-pagination");
  await reset.click();
  await expect(filters).toHaveCount(0);

  for (const width of [320, 390, 1440, 2560, 4000]) {
    await page.setViewportSize({ width, height: 1200 });
    for (const name of ["Clear filters", "Refresh workflows", "Columns"]) {
      const button = await bounds(page.getByRole("button", { name, exact: true }));
      expect(button.x).toBeGreaterThanOrEqual(0);
      expect(button.x + button.width).toBeLessThanOrEqual(width);
    }
    await expectNoPageOverflow(page);
    // From the sm breakpoint up, the page label and count are centered in the table footer.
    if (width >= 640) {
      const footer = await bounds(pagination);
      const label = await bounds(pagination.getByText(/^Page \d+ of \d+$/));
      expect(label.x + label.width / 2).toBeCloseTo(footer.x + footer.width / 2, 0);
    }
    if (width === 390 || width === 4000) {
      await expect(table.locator("tbody tr").first().locator("td").first()).not.toBeEmpty();
      await page.screenshot({ path: test.info().outputPath(`workflow-toolbar-${width}.png`), animations: "disabled" });
    }
  }
});

test("configuration search stays bounded, with status beside search and download at the right edge", async ({ page }) => {
  await page.goto("/configs");
  const search = page.getByPlaceholder("Search devices");
  const inactive = page.getByRole("combobox", {name:"Device status"});
  const download = page.getByRole("button", { name: "Download all (3)", exact: true });
  const downloadSelected = page.getByRole("button", { name: "Download selected (1)", exact: true });
  const refresh = page.getByRole("button", { name: "Refresh devices" });
  const device = page.getByLabel("Select spine-001");
  await expect(download).toHaveCSS("font-size", await search.evaluate((el) => getComputedStyle(el).fontSize));
  for (const width of [320, 390, 768, 1440, 2560, 4000]) {
    await page.setViewportSize({ width, height: 1200 });
    const inputBounds = await bounds(search);
    const downloadBounds = await bounds(download);
    const refreshBounds = await bounds(refresh);
    expect(downloadBounds.height).toBe(refreshBounds.height);
    await device.check();
    expect(await bounds(downloadSelected)).toEqual(downloadBounds);
    expect(await bounds(refresh)).toEqual(refreshBounds);
    await device.uncheck();
    expect(await bounds(download)).toEqual(downloadBounds);
    expect(await bounds(refresh)).toEqual(refreshBounds);
    expect(inputBounds.width).toBeLessThanOrEqual(576);
    if (width >= 1440) {
      const status = await bounds(inactive);
      expect(status.x - inputBounds.x - inputBounds.width).toBeLessThan(24);
      const downloadCard = await bounds(download.locator('xpath=ancestor::*[contains(@class,"nv-card-root")][1]'));
      expect(downloadCard.x + downloadCard.width - (downloadBounds.x + downloadBounds.width)).toBeLessThanOrEqual(48);
    }
    expect(downloadBounds.x + downloadBounds.width).toBeLessThanOrEqual(width);
    await expectNoPageOverflow(page);
    if (width === 4000) {
      await page.screenshot({ path: test.info().outputPath("configs-toolbar-4000.png"), animations: "disabled" });
    }
  }
  await search.fill("spine");
  await expect(page.getByRole("link", { name: "spine-001", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "leaf-001", exact: true })).toHaveCount(0);
  await inactive.click();
  await page.getByRole("option", {name:"All devices",exact:true}).click();
  await expect(inactive).toHaveText("All devices");
});

test("DHCP actions stay at the metrics right edge and wrap on phones", async ({ page }) => {
  await page.route("**/api/config", async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        workflowApiUrl: "http://localhost:9000",
        configStoreApiUrl: "http://localhost:9001",
        dhcpUrl: "http://localhost:9004",
        grafanaUrl: "https://grafana.example.com/d/dhcp",
      },
    });
  });
  await page.goto("/dhcp");
  const dashboard = page.getByTestId("dhcp-dashboard");
  const reload = dashboard.getByRole("button", { name: "Reload DHCP data", exact: true });
  const grafana = dashboard.getByRole("link", { name: "View Grafana", exact: true });
  for (const width of [320, 390, 1440, 2560, 4000]) {
    await page.setViewportSize({ width, height: 1200 });
    const metric = await bounds(dashboard.getByRole("group", { name: "Active leases", exact: true }));
    const firstAction = await bounds(grafana);
    const reloadBounds = await bounds(reload);
    if (width >= 640) {
      // As before the page migration, the actions sit at the right edge of the card header.
      const lastMetric = await bounds(dashboard.getByRole("group", { name: "Config sync age", exact: true }));
      expect(reloadBounds.x + reloadBounds.width).toBeCloseTo(lastMetric.x + lastMetric.width, 0);
    } else {
      expect(firstAction.x).toBeCloseTo(metric.x, 0);
    }
    expect(reloadBounds.x + reloadBounds.width).toBeLessThanOrEqual(width);
    await expectNoPageOverflow(page);
  }
  await reload.click();
  await expect(reload).toBeEnabled();
});
