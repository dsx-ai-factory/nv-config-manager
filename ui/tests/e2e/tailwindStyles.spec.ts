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

import workflowFormIds from "@/config/workflow-form-ids.json";

import { test } from "./shared/utils";

test("keeps visible space between a workflow field label and its picker", async ({
  page,
}) => {
  await page.goto(`/workflows/new/${workflowFormIds.BackupWorkflow}`);
  const label = page.locator("form label").filter({ hasText: /^Site$/ });
  const picker = page.getByRole("combobox", { name: /^Site:/ });
  await expect(label).toBeVisible();
  await expect(picker).toBeEnabled();
  await page.evaluate(async () => { await document.fonts.ready; });

  // The label is inline: spacing must separate the rendered controls, rather
  // than merely assign a vertical margin that has no effect on its line box.
  await expect.poll(async () => {
    const [labelBounds, pickerBounds] = await Promise.all([
      label.boundingBox(),
      picker.boundingBox(),
    ]);
    if (!labelBounds || !pickerBounds) return -1;
    return pickerBounds.y - (labelBounds.y + labelBounds.height);
  }).toBeGreaterThanOrEqual(8);
  await expect(label).toHaveAttribute("for", await picker.getAttribute("id") ?? "");
});

test("keeps site navigation full width with responsive gutters", async ({
  page,
}) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Explore Config Manager", exact: true })
  ).toBeVisible();
  const container = page.getByRole("banner").locator(":scope > div");

  for (const [width, gutter] of [[390, 16], [767, 16], [768, 24], [991, 24], [992, 32], [1400, 32], [1500, 32], [1664, 32], [1920, 32], [2560, 32], [3000, 32], [3840, 32], [4000, 32], [4096, 32], [5120, 32]]) {
    await test.step(`${width}px viewport`, async () => {
      await page.setViewportSize({ width, height: 900 });
      const bounds = await container.evaluate((element) => {
        const rectangle = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return {
          width: rectangle.width,
          left: rectangle.left,
          viewportWidth: document.documentElement.clientWidth,
          paddingLeft: Number.parseFloat(style.paddingLeft),
          paddingRight: Number.parseFloat(style.paddingRight),
          contentLeft: element.querySelector("nav")!.getBoundingClientRect().left,
        };
      });

      expect(bounds.width).toBeCloseTo(bounds.viewportWidth, 1);
      expect(bounds.left).toBeCloseTo(0, 1);
      expect(bounds.paddingLeft).toBe(gutter);
      expect(bounds.paddingRight).toBe(gutter);
      expect(bounds.contentLeft).toBeCloseTo(gutter, 1);
    });
  }
});

// Gutters follow the compiled Foundations breakpoints: md is 48rem (768px) and lg is 62rem (992px).
const frameGutter = (viewportWidth: number) => (viewportWidth < 768 ? 16 : viewportWidth < 992 ? 24 : 32);

for (const [path, name] of [
  ["/", "Explore Config Manager"],
  ["/workflows", "Workflows"],
  ["/configs", "Device configurations"],
  ["/dhcp", "DHCP lease activity"],
]) {
  test(`${path} uses shared title typography and the shared fluid page frame`, async ({ page }) => {
    await page.goto(path);
    const title = page.getByRole("heading", { name, exact: true });
    const firstLine = path === "/" ? page.getByText("Network Automation Workspace") : title;
    await expect(title).toBeVisible();
    await page.evaluate(async () => { await document.fonts.ready; });

    await expect.poll(() => title.evaluate((element) => {
      const style = getComputedStyle(element);
      return { size: style.fontSize, weight: style.fontWeight, lineHeight: style.lineHeight };
    })).toEqual({ size: "36px", weight: "700", lineHeight: "40px" });
    await expect.poll(async () => (await title.boundingBox())?.height).toBeCloseTo(40, 1);

    // Header navigation, page title and footer share one left gutter at every width, and the
    // page frame spans the whole viewport between the gutters with no maximum width.
    for (const width of [390, 767, 768, 820, 991, 992, 1024, 1400, 1500, 1664, 1920, 2560, 3000, 3840, 4000, 4096, 5120]) {
      await page.setViewportSize({ width, height: 900 });
      const gutter = frameGutter(width);
      const navigation = page.getByRole("navigation", { name: "Main navigation" });
      const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
      await expect.poll(async () => (await title.boundingBox())?.x).toBeCloseTo(gutter, 1);
      const banner = await page.getByRole("banner").boundingBox();
      expect((await firstLine.boundingBox())?.y).toBeCloseTo(banner!.y + banner!.height + gutter, 1);
      expect((await navigation.boundingBox())?.x).toBeCloseTo(gutter, 1);
      const footerLabel = page.getByRole("contentinfo").getByText("NVIDIA Config Manager", { exact: true });
      expect((await footerLabel.boundingBox())?.x).toBeCloseTo(gutter, 1);
      const main = await page.getByRole("main").boundingBox();
      expect(main!.x).toBeCloseTo(0, 1);
      expect(main!.width).toBeCloseTo(viewportWidth, 1);
      if (path === "/workflows") {
        const workflowTable = page.getByTestId("workflow-table-card");
        await expect(workflowTable).toBeVisible();
        expect((await workflowTable.boundingBox())?.x).toBeCloseTo(gutter, 1);
        expect((await workflowTable.boundingBox())?.width).toBeCloseTo(viewportWidth - gutter * 2, 1);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  });
}

test("Explore fills the page frame with responsive cards and resource lists", async ({ page }) => {
  await page.goto("/");
  const main = page.getByRole("main");
  const title = main.getByRole("heading", { level: 1 });
  const subtitle = main.getByText("Your network operations, connected in one place.");
  const cards = main.locator(".nv-card-root");
  const externalServices = main.getByRole("heading", { name: "External services" });
  const service = main.getByRole("link", { name: /Nautobot/ });
  const developer = main.getByRole("heading", { name: "Developer resources" });
  const api = main.getByRole("link", { name: "Workflow API (opens in a new tab)", exact: true });
  await expect(cards).toHaveCount(3);
  await expect(developer).toBeVisible();
  await page.evaluate(() => document.fonts.ready);

  await expect(cards.first().locator("p")).toHaveCSS("font-size", "14px");
  await expect(cards.first().getByRole("heading")).toHaveCSS("font-size", "20px");
  const action = main.getByText("View Workflows", { exact: true });
  await expect(action).toHaveCSS("font-size", "14px");
  await expect(action).toHaveCSS("font-weight", "700");
  await expect(action.locator(".nv-icon-chevron-right")).toHaveCSS("color", "rgb(118, 185, 0)");
  await expect(externalServices).toHaveCSS("font-size", "20px");
  await expect(service.getByText("Nautobot")).toHaveCSS("font-size", "14px");
  await expect(service.getByText("Network source of truth")).toHaveCSS("font-size", "12px");

  const cardGap = 16;
  for (const width of [320, 360, 390, 620, 621, 700, 701, 768, 850, 851, 992, 1400, 1440, 1920, 4000]) {
    await page.setViewportSize({ width, height: 900 });
    const gutter = frameGutter(width);
    const viewport = await page.evaluate(() => document.documentElement.clientWidth);
    const columns = width > 850 ? 3 : 1;
    const cardWidth = (viewport - 2 * gutter - (columns - 1) * cardGap) / columns;
    await expect(title).toHaveCSS("font-size", "36px");
    await expect(subtitle).toBeVisible({ visible: width >= 701 });
    const headerEnd = await (width >= 701 ? subtitle : title).boundingBox();
    expect((await title.boundingBox())?.x).toBeCloseTo(gutter, 1);
    const bounds = await cards.evaluateAll((items) => items.map((item) => {
      const icon = item.querySelector("svg")!;
      const headingElement = item.querySelector("h2")!;
      const heading = headingElement.getBoundingClientRect();
      const description = item.querySelector("p")!.getBoundingClientRect();
      return {
        ...item.getBoundingClientRect().toJSON(),
        border: parseFloat(getComputedStyle(item).borderLeftWidth),
        icon: icon.getBoundingClientRect().toJSON(),
        iconRadius: getComputedStyle(icon).borderRadius,
        chevron: item.querySelector(".nv-icon-chevron-right")!.getBoundingClientRect().toJSON(),
        heading: heading.toJSON(),
        description: description.toJSON(),
        actionTop: item.querySelector("span")!.getBoundingClientRect().top,
        titleLines: Math.round(heading.height / parseFloat(getComputedStyle(headingElement).lineHeight)),
      };
    }));
    expect(bounds[0].top - (headerEnd!.y + headerEnd!.height)).toBeCloseTo(32, 1);
    for (const [index, box] of bounds.entries()) {
      expect(box.icon.left - box.left - box.border).toBeCloseTo(24, 1);
      expect(box.icon.top - box.top).toBeCloseTo(box.icon.left - box.left, 1);
      expect(box.icon.width).toBe(48);
      expect(box.icon.height).toBe(48);
      expect(box.iconRadius).toBe("6px");
      expect(box.chevron).toMatchObject({ width: 20, height: 20 });
      expect(box.heading.top - box.icon.bottom).toBeCloseTo(16, 1);
      expect(box.heading.left).toBeCloseTo(box.icon.left, 1);
      expect(box.description.top - box.heading.bottom).toBeCloseTo(8, 1);
      expect(box.actionTop - box.description.bottom).toBeGreaterThanOrEqual(16);
      expect(box.description.left).toBeCloseTo(box.heading.left, 1);
      expect(box.titleLines).toBe(1);
      expect(box.width).toBeCloseTo(cardWidth, 1);
      expect(box.x).toBeCloseTo(gutter + (index % columns) * (cardWidth + cardGap), 1);
      if (columns === 3) {
        expect(box.y).toBe(bounds[0].y);
        expect(box.height).toBe(bounds[0].height);
        expect(box.actionTop).toBe(bounds[0].actionTop);
      } else if (index > 0) {
        expect(box.y).toBeCloseTo(bounds[index - 1].bottom + cardGap, 1);
      }
    }
    for (const link of [service, api]) {
      const name = await link.locator("span").first().boundingBox();
      const leading = await link.locator("svg").boundingBox();
      const trailing = await link.locator(".nv-icon-open-external").boundingBox();
      expect(name?.height).toBe(21);
      expect(leading).toMatchObject({ width: 24, height: 24 });
      expect(trailing).toMatchObject({ width: 14, height: 14 });
      const labelCenter = name!.y + name!.height / 2;
      expect(leading!.y + leading!.height / 2).toBeCloseTo(labelCenter, 0);
      expect(trailing!.y + trailing!.height / 2).toBeCloseTo(labelCenter, 0);
    }
    const left = await externalServices.boundingBox();
    const right = await developer.boundingBox();
    expect(left?.x).toBeCloseTo(gutter, 1);
    if (width > 620) {
      expect(right?.y).toBe(left?.y);
      expect((await api.boundingBox())?.y).toBe((await service.boundingBox())?.y);
      expect(right?.x).toBeCloseTo(viewport / 2 + 12, 1);
    } else {
      expect(right?.x).toBeCloseTo(gutter, 1);
      expect(right!.y).toBeGreaterThan(left!.y);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
});
