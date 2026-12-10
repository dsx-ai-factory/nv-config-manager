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

test("keeps the page header fluid with responsive gutters", async ({
  page,
}) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "NVIDIA Config Manager", exact: true })
  ).toBeVisible();
  const container = page.getByRole("banner").locator(":scope > div");

  for (const [width, gutter] of [[390, 16], [768, 24], [1500, 32], [3000, 32]]) {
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

for (const [path, name] of [
  ["/", "NVIDIA Config Manager"],
  ["/workflows", "Workflows"],
  ["/configs", "Device Configurations"],
  ["/dhcp", "DHCP leases"],
]) {
  test(`${path} matches Explore title typography and page gutters`, async ({ page }) => {
    await page.goto(path);
    const title = page.getByRole("heading", { name, exact: true });
    await expect(title).toBeVisible();
    await page.evaluate(async () => { await document.fonts.ready; });

    const typography = await title.evaluate((element) => {
      const style = getComputedStyle(element);
      return { size: style.fontSize, weight: style.fontWeight, lineHeight: style.lineHeight };
    });
    expect(typography).toEqual({ size: "36px", weight: "700", lineHeight: "40px" });
    const bounds = await title.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.height).toBeCloseTo(40, 1);

    for (const width of [1500, 3000]) {
      await page.setViewportSize({ width, height: 900 });
      const brand = page.getByRole("banner").getByRole("link", { name: "NVIDIA Config Manager", exact: true });
      await expect.poll(async () => (await title.boundingBox())?.x).toBeCloseTo(32, 1);
      expect((await brand.boundingBox())?.x).toBeCloseTo(32, 1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  });
}
