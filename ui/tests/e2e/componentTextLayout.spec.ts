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

import type { ConfigFile } from "@/types/config-store.types";

import { test } from "./shared/utils";

const configFilePath = "/device/device-uuid-1/running-config.txt?file_type=intended";

async function expectNoDocumentOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth))
    .toBeLessThanOrEqual(await page.evaluate(() => document.documentElement.clientWidth));
}

async function expectReadableProse(description: Locator) {
  const geometry = await description.evaluate((element) => ({
    width: element.getBoundingClientRect().width,
    height: element.getBoundingClientRect().height,
    contentWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
    lineHeight: Number.parseFloat(getComputedStyle(element).lineHeight),
  }));
  expect(geometry.width).toBeLessThanOrEqual(800);
  expect(geometry.contentWidth).toBeLessThanOrEqual(geometry.clientWidth + 1);
  expect(geometry.height).toBeGreaterThan(geometry.lineHeight * 2);
}

test("long page descriptions stay readable on ultrawide screens and wrap identifiers on phones", async ({ page }) => {
  const name = `Device identification for the fabric deployment ${"deployment context ".repeat(10)}${"a".repeat(200)}`;
  const config: ConfigFile = {
    id: "long-description-config", device_uuid: "device-uuid-1", filename: "running-config.txt",
    file_type: "intended", version: 3, content: "hostname spine-001\n", content_hash: "abc1234567890123",
    author: "operator", commit_message: "Configuration backup", created_at: "2026-12-10T12:00:00Z",
    device: {
      name, site: "PDX01", platform: null, role: null, rack: null, primary_ip4: null,
      device_url: null, nautobot_url: null, last_updated: null,
    },
  };
  await page.route("**/v1/config/device-uuid-1/running-config.txt?*", (route) => route.fulfill({ json: config }));
  await page.setViewportSize({ width: 4000, height: 1100 });
  await page.goto(configFilePath);
  const description = page.getByText(`${name} - PDX01`, { exact: true });
  await expect(description).toBeVisible();
  // The frame is fluid, so main fills the viewport while the prose keeps its own reading cap
  // and stays left-aligned at the page gutter instead of being centered.
  const viewportWidth = await page.evaluate(() => document.documentElement.clientWidth);
  expect((await page.getByRole("main").boundingBox())!.width).toBeCloseTo(viewportWidth, 1);
  expect((await description.boundingBox())!.x).toBeCloseTo(32, 1);
  await expectReadableProse(description);
  await expectNoDocumentOverflow(page);

  await page.setViewportSize({ width: 390, height: 1100 });
  await expectReadableProse(description);
  await expect(description).toHaveText(`${name} - PDX01`);
  await expectNoDocumentOverflow(page);
});

test("card descriptions bound long search explanations inside full-width panels", async ({ page }) => {
  const query = `${"deployment configuration ".repeat(10)}${"z".repeat(120)}`;
  await page.setViewportSize({ width: 4000, height: 1100 });
  await page.goto("/configs");
  await page.getByPlaceholder("Start typing to search devices...").fill(query);
  const description = page.locator("p").filter({ hasText: /^Devices matching / });
  await expect(description).toContainText(query);
  const panel = page.locator(".nv-card-root").filter({ has: description });
  expect((await panel.boundingBox())!.x).toBeCloseTo(32, 1);
  expect((await panel.boundingBox())!.width).toBeCloseTo(await page.evaluate(() => document.documentElement.clientWidth) - 64, 1);
  await expectReadableProse(description);
  await expectNoDocumentOverflow(page);
});

test("structured device metadata can use the shared header width", async ({ page }) => {
  await page.setViewportSize({ width: 4000, height: 1100 });
  await page.goto("/device/device-uuid-1?file_type=intended");
  const metadata = page.getByText("UUID: device-uuid-1", { exact: true }).locator("..");
  await expect(metadata).toBeVisible();
  expect((await metadata.boundingBox())!.width).toBeGreaterThan(1000);
  await expectNoDocumentOverflow(page);
});

test("headings, body text and action buttons keep their size as the page expands", async ({ page }) => {
  await page.goto(configFilePath);
  const heading = page.getByRole("heading", { name: "running-config.txt", level: 1, exact: true });
  const description = page.getByText("spine-001 - PDX01", { exact: true });
  const action = page.getByRole("button", { name: "Download", exact: true });
  await expect(action).toBeVisible();
  await page.evaluate(async () => { await document.fonts.ready; });
  const snapshots = [];
  for (const width of [1440, 390, 4000]) {
    await page.setViewportSize({ width, height: 1100 });
    const typography = await Promise.all([heading, description, action].map((locator) => locator.evaluate((element) => {
      const style = getComputedStyle(element);
      return { fontSize: style.fontSize, lineHeight: style.lineHeight, fontWeight: style.fontWeight };
    })));
    const bounds = await action.boundingBox();
    snapshots.push({ typography, width: bounds!.width, height: bounds!.height });
    await expectNoDocumentOverflow(page);
  }
  expect(snapshots[1]).toEqual(snapshots[0]);
  expect(snapshots[2]).toEqual(snapshots[0]);
});
