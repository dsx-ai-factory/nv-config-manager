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

test("keeps the page header fluid, centered, and padded across desktop widths", async ({
  page,
}) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "NVIDIA Config Manager", exact: true })
  ).toBeVisible();
  const container = page.getByRole("banner").locator(".container");

  for (const width of [768, 1024, 1280, 1440]) {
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
          contentLeft: element.firstElementChild!.getBoundingClientRect().left,
        };
      });

      const expectedWidth = Math.min(bounds.viewportWidth, 1280);
      expect(bounds.width).toBeCloseTo(expectedWidth, 1);
      expect(bounds.left).toBeCloseTo((bounds.viewportWidth - expectedWidth) / 2, 1);
      expect(bounds.paddingLeft).toBe(24);
      expect(bounds.paddingRight).toBe(24);
      expect(bounds.contentLeft - bounds.left).toBeCloseTo(24, 1);
    });
  }
});

test("uses the Foundations title/md typography for the DHCP card heading", async ({
  page,
}) => {
  await page.goto("/dhcp");
  const dashboard = page.getByTestId("dhcp-dashboard");
  const title = dashboard.getByRole("heading", {
    name: "DHCP lease activity",
    exact: true,
  });
  await expect(title).toBeVisible();
  await expect(
    dashboard.getByRole("row").filter({ hasText: "leaf-01" })
  ).toBeVisible();
  await page.evaluate(async () => { await document.fonts.ready; });

  // The title recipe sets size, weight and line height as a single override.
  const typography = await title.evaluate((element) => {
    const style = getComputedStyle(element);
    return { size: style.fontSize, weight: style.fontWeight, lineHeight: style.lineHeight };
  });
  expect(typography).toEqual({ size: "24px", weight: "700", lineHeight: "30px" });
  const bounds = await title.boundingBox();
  expect(bounds).not.toBeNull();
  expect(bounds!.height).toBeCloseTo(30, 1);
});
