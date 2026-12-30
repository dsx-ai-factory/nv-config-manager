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

import { DISCLOSURE_WORKFLOW_ID, mockDisclosureWorkflow } from "./shared/disclosureFixtures";
import { test } from "./shared/utils";

// Every page shares one fluid frame: header navigation, page title and footer start at the same
// responsive gutter, and the frame spans the viewport with no maximum width or centering.
// Gutters follow the compiled Foundations breakpoints: md is 48rem (768px) and lg is 62rem (992px).
const gutterFor = (width: number) => (width < 768 ? 16 : width < 992 ? 24 : 32);

async function expectPageAlignment(page: Page, title: Locator, width: number) {
  const gutter = gutterFor(width);
  const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
  const navigation = page.getByRole("navigation", { name: "Main navigation" });
  const footer = page.getByRole("contentinfo").getByText("NVIDIA Config Manager", { exact: true });
  await expect.poll(async () => (await title.boundingBox())?.x).toBeCloseTo(gutter, 1);
  const banner = await page.getByRole("banner").boundingBox();
  expect((await title.boundingBox())?.y).toBeCloseTo(banner!.y + banner!.height + gutter, 1);
  expect((await navigation.boundingBox())?.x).toBeCloseTo(gutter, 1);
  expect((await footer.boundingBox())?.x).toBeCloseTo(gutter, 1);
  const main = await page.getByRole("main").boundingBox();
  expect(main?.x).toBeCloseTo(0, 1);
  expect(main?.width).toBeCloseTo(viewportWidth, 1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewportWidth);
  return { gutter, contentWidth: viewportWidth - gutter * 2, viewportWidth };
}

const WIDTHS = [390, 767, 768, 820, 991, 992, 1024, 1400, 1920, 2560, 4000];

test("workflow creation left-aligns its heading and readable field column in the fluid frame", async ({ page }) => {
  await page.goto("/workflows/new/backup");
  const title = page.getByRole("heading", { name: "New Configuration Backup workflow", exact: true, level: 1 });
  const card = page.locator(".nv-card-root").filter({ has: page.locator("form") });
  await expect(title).toBeVisible();
  await expect(card).toBeVisible();
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 1000 });
    const { gutter, contentWidth } = await expectPageAlignment(page, title, width);
    const bounds = await card.boundingBox();
    // The form card starts at the left gutter (not centered) and is capped at 1024px.
    expect(bounds?.x).toBeCloseTo(gutter, 1);
    expect(bounds?.width).toBeCloseTo(Math.min(contentWidth, 1024), 1);
  }
});

test("workflow details use the same fluid page header and frame", async ({ page }) => {
  await mockDisclosureWorkflow(page);
  await page.goto(`/workflows/${DISCLOSURE_WORKFLOW_ID}`);
  const title = page.getByRole("heading", { name: "Workflow details", exact: true, level: 1 });
  await expect(title).toBeVisible();
  await expect(page.getByRole("button", { name: "Select first disclosure stage", exact: true })).toBeVisible();
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 1000 });
    await expectPageAlignment(page, title, width);
  }
});

test("unknown workflow pages keep the left-aligned fluid frame and capped error card", async ({ page }) => {
  await page.goto("/workflows/new/NoSuchWorkflow");
  const title = page.getByRole("heading", { name: "Workflow not found", exact: true, level: 1 });
  await expect(title).toBeVisible();
  const card = page.getByRole("main").locator(".nv-card-root").first();
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 1000 });
    const { gutter, contentWidth } = await expectPageAlignment(page, title, width);
    const bounds = await card.boundingBox();
    expect(bounds?.x).toBeCloseTo(gutter, 1);
    expect(bounds!.width).toBeLessThanOrEqual(Math.min(contentWidth, 768) + 1);
  }
});

test("workflow form loading keeps the same field column after data arrives", async ({ page }) => {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/v1/workflow/backup/form", async (route) => {
    await pending;
    await route.fallback();
  });
  try {
    await page.setViewportSize({ width: 4000, height: 1000 });
    // The page swaps the route's loading screen for its own copy before it requests the form.
    await Promise.all([
      page.waitForRequest("**/v1/workflow/backup/form"),
      page.goto("/workflows/new/backup"),
    ]);
    const loading = page.getByRole("main", { name: "Loading workflow form" });
    await expect(loading).toHaveAttribute("aria-busy", "true");
    const loadingCard = loading.locator(".nv-card-root");
    const before = await loadingCard.boundingBox();
    const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
    expect((await loading.boundingBox())?.width).toBeCloseTo(viewportWidth, 1);
    // The loading card starts at the left gutter and keeps the 1024px form cap.
    expect(before?.x).toBeCloseTo(32, 1);
    expect(before?.width).toBeCloseTo(1024, 1);
    release();
    const form = page.locator(".nv-card-root").filter({ has: page.locator("form") });
    await expect(form).toBeVisible();
    const after = await form.boundingBox();
    expect(after?.x).toBeCloseTo(before!.x, 1);
    expect(after?.width).toBeCloseTo(before!.width, 1);
    expect(after?.y).toBeCloseTo(before!.y, 1);
  } finally {
    release();
  }
});
