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
    page.getByRole("heading", { name: "Explore", exact: true })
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
          contentLeft: element.querySelector("a")!.getBoundingClientRect().left,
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
  ["/", "Explore"],
  ["/workflows", "Workflows"],
  ["/configs", "Device configurations"],
  ["/dhcp", "DHCP lease activity"],
]) {
  test(`${path} uses shared title typography and the shared fluid page frame`, async ({ page }) => {
    await page.goto(path);
    const title = page.getByRole("heading", { name, exact: true });
    await expect(title).toBeVisible();
    await page.evaluate(async () => { await document.fonts.ready; });

    await expect.poll(() => title.evaluate((element) => {
      const style = getComputedStyle(element);
      return { size: style.fontSize, weight: style.fontWeight, lineHeight: style.lineHeight };
    })).toEqual({ size: "36px", weight: "700", lineHeight: "40px" });
    // The loading header is replaced when runtime configuration arrives.
    await expect.poll(async () => (await title.boundingBox())?.height).toBeCloseTo(40, 1);

    // Header brand, page title and footer share one left gutter at every width, and the
    // page frame spans the whole viewport between the gutters with no maximum width.
    for (const width of [390, 767, 768, 820, 991, 992, 1024, 1400, 1500, 1664, 1920, 2560, 3000, 3840, 4000, 4096, 5120]) {
      await page.setViewportSize({ width, height: 900 });
      const gutter = frameGutter(width);
      const brand = page.getByRole("banner").getByRole("link", { name: "NVIDIA Config Manager", exact: true });
      const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
      await expect.poll(async () => (await title.boundingBox())?.x).toBeCloseTo(gutter, 1);
      const banner = await page.getByRole("banner").boundingBox();
      expect((await title.boundingBox())?.y).toBeCloseTo(banner!.y + banner!.height + gutter, 1);
      expect((await brand.boundingBox())?.x).toBeCloseTo(gutter, 1);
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

    if (path === "/") {
      const services = page.locator("section").filter({
        has: page.getByRole("heading", { name: "User interfaces", exact: true }),
      }).locator(":scope > div");
      const apiServices = page.locator("section").filter({
        has: page.getByRole("heading", { name: "API documentation", exact: true }),
      }).locator(":scope > div");
      for (const viewport of [390, 768, 1024, 1400, 1440, 1920, 2560, 3000, 3840, 4000, 4064, 4096, 5120]) {
        await page.setViewportSize({ width: viewport, height: 900 });
        const expectedWidth = viewport - frameGutter(viewport) * 2;
        const layout = await services.evaluate((element) => {
          const style = getComputedStyle(element);
          const firstCard = element.querySelector(".card-link")!;
          const cardTitle = firstCard.querySelector("h3")!;
          const description = firstCard.querySelector("p")!;
          const header = cardTitle.closest(".nv-card-content")!;
          const content = description.closest(".nv-card-content")!;
          const icon = header.querySelector("svg")!;
          return {
            width: element.getBoundingClientRect().width,
            gap: Number.parseFloat(style.columnGap),
            rootFontSize: Number.parseFloat(getComputedStyle(document.documentElement).fontSize),
            columns: style.gridTemplateColumns.split(" ").map(Number.parseFloat),
            cards: Array.from(element.querySelectorAll(".card-link"), (card) => card.getBoundingClientRect().width),
            cardHeights: Array.from(element.querySelectorAll(".nv-card-root"), (card) => card.getBoundingClientRect().height),
            descriptionHeights: Array.from(element.querySelectorAll(".card-link p"), (text) => text.getBoundingClientRect().height),
            cardFontFamilies: [cardTitle, description].map((text) => getComputedStyle(text).fontFamily),
            typography: Array.from(firstCard.querySelectorAll("h3, p"), (text) => {
              const textStyle = getComputedStyle(text);
              return { fontSize: textStyle.fontSize, lineHeight: textStyle.lineHeight, fontWeight: textStyle.fontWeight };
            }),
            cardSpacing: {
              headerPadding: getComputedStyle(header).padding,
              headerGap: getComputedStyle(header).gap,
              headerHeight: header.getBoundingClientRect().height,
              contentPadding: getComputedStyle(content).padding,
              iconWidth: icon.getBoundingClientRect().width,
              iconHeight: icon.getBoundingClientRect().height,
              iconWrapperWidth: icon.parentElement!.getBoundingClientRect().width,
              iconWrapperHeight: icon.parentElement!.getBoundingClientRect().height,
            },
          };
        });
        expect(layout.typography, `${viewport}px card typography`).toEqual([
          { fontSize: "18px", lineHeight: "18px", fontWeight: "600" },
          { fontSize: "14px", lineHeight: "20px", fontWeight: "400" },
        ]);
        expect(layout.cardSpacing, `${viewport}px card padding and icons`).toEqual({
          headerPadding: "24px 24px 12px",
          headerGap: "6px",
          headerHeight: 76,
          contentPadding: "0px 24px 24px",
          iconWidth: 24,
          iconHeight: 24,
          iconWrapperWidth: 40,
          iconWrapperHeight: 40,
        });
        expect(layout.gap).toBe(16);
        for (const family of layout.cardFontFamilies) {
          expect(family).toContain("ui-sans-serif");
          expect(family).toContain("system-ui");
        }
        expect(layout.cards).toHaveLength(3);
        // Descriptions wrap on whole 20px lines and never clip.
        for (const height of layout.descriptionHeights) expect(height % 20).toBe(0);
        // Cards flow into auto-fill tracks of at least 300px and share equal widths.
        const expectedColumns = Math.max(1, Math.floor((layout.width + layout.gap) / (300 + layout.gap)));
        expect(layout.columns, `${viewport}px auto-fill grid tracks`).toHaveLength(expectedColumns);
        // The card grid fills the fluid frame at every viewport width.
        expect(layout.width, `${viewport}px grid fills the frame`).toBeCloseTo(expectedWidth, 1);
        for (const width of layout.cards) {
          expect(width).toBeCloseTo((expectedWidth - layout.gap * (expectedColumns - 1)) / expectedColumns, 1);
          expect(width).toBeCloseTo(layout.columns[0], 1);
        }
        if (viewport === 1400 || viewport === 4000) {
          const apiLayout = await apiServices.evaluate((element) => ({
            columns: getComputedStyle(element).gridTemplateColumns.split(" ").map(Number.parseFloat),
            cards: Array.from(element.querySelectorAll(".card-link"), (card) => {
              const bounds = card.getBoundingClientRect();
              return { width: bounds.width, top: bounds.top };
            }),
          }));
          // Every section uses the same tracks, so short sections keep the same card width.
          expect(apiLayout.columns, `${viewport}px API documentation columns`).toHaveLength(expectedColumns);
          expect(apiLayout.cards).toHaveLength(5);
          for (const card of apiLayout.cards) expect(card.width).toBeCloseTo(layout.cards[0], 1);
          for (const card of apiLayout.cards.slice(0, Math.min(5, expectedColumns))) expect(card.top).toBeCloseTo(apiLayout.cards[0].top, 1);
          if (expectedColumns < 5) expect(apiLayout.cards[expectedColumns].top).toBeGreaterThan(apiLayout.cards[0].top);
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport);
      }
    }
  });
}
