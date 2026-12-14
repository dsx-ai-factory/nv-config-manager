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
import { expect, type Locator } from "@playwright/test";

import { createGenericWorkflow } from "@/mocks/data/workflows/genericWorkflow";

import { test } from "./shared/utils";

const WORKFLOW_ID = "workflow-detail-scroll";
const STAGE_TITLE = "Scrollable stage details";
const INPUT_END = "FINAL_SYNTHETIC_INPUT_VALUE";

async function inputEndInView(card: Locator) {
  return card.evaluate((element, marker) => {
    const pre = Array.from(element.querySelectorAll("pre")).at(-1);
    if (!pre) return false;
    const walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
    let text = walker.nextNode();
    while (text) {
      const index = (text.textContent ?? "").indexOf(marker);
      if (index >= 0) {
        const range = document.createRange();
        range.setStart(text, index);
        range.setEnd(text, index + marker.length);
        const bounds = range.getBoundingClientRect();
        const container = element.getBoundingClientRect();
        return bounds.top >= Math.max(container.top, 0) &&
          bounds.bottom <= Math.min(container.bottom, innerHeight) + 1;
      }
      text = walker.nextNode();
    }
    return false;
  }, INPUT_END);
}

async function expectInputEndInView(card: Locator) {
  await expect.poll(() => inputEndInView(card),
    "The last input value must be readable without leaving the details card").toBe(true);
}

test("short desktop: the whole workflow sidebar scrolls independently with wheel and keyboard", async ({ page }) => {
  await page.setViewportSize({ width: 1500, height: 720 });
  const workflow = createGenericWorkflow(WORKFLOW_ID);
  workflow.workflow_type = "SidebarScrollRegressionWorkflow";
  workflow.status = "COMPLETED";
  workflow.search_attributes = { Site: ["PDX01"], User: ["operator"] };
  workflow.stages = Array.from({ length: 24 }, (_, index) => ({
    name: `sidebar-stage-${index + 1}`,
    description: `Sidebar stage ${index + 1}`,
    state: "COMPLETE", requires_approval: false,
    output: { display: `Output for sidebar stage ${index + 1}` },
    state_history: [{ state: "COMPLETE", time: "2026-12-09T12:00:00.000Z" }],
    depends_on: [], approvers: [], rejecters: [], approval_threshold: 0,
    retryable: false, retry_count: 0, traceback: null, execution_time: null,
  }));
  await page.route(`**/v1/workflow/${WORKFLOW_ID}`, (route) => route.fulfill({ json: workflow }));
  await page.goto(`/workflows/${WORKFLOW_ID}`);
  const sidebar = page.locator('[aria-label="Workflow stages"]');
  const details = page.locator('[aria-label="Stage details"]');
  const heading = page.getByRole("heading", { name: "Workflow details", exact: true });
  const stagesHeading = sidebar.getByRole("heading", { name: "Stages", exact: true });
  const card = details.locator(".nv-card-root");
  const first = sidebar.getByRole("button", { name: "Select Sidebar stage 1", exact: true });
  const last = sidebar.getByRole("button", { name: "Select Sidebar stage 24", exact: true });
  await expect(heading).toBeInViewport();
  await expect(first).toBeVisible();
  const before = await details.boundingBox();
  const pageScroll = await page.evaluate(() => ({ x: scrollX, y: scrollY }));
  const geometry = await sidebar.evaluate((element) => ({ height: element.clientHeight, content: element.scrollHeight }));
  expect(geometry.height).toBeGreaterThan(380);
  expect(geometry.content).toBeGreaterThan(geometry.height + 1000);

  await stagesHeading.hover();
  await page.mouse.wheel(0, 400);
  await expect.poll(() => sidebar.evaluate((element) => element.scrollTop)).toBeGreaterThan(100);
  await expect(stagesHeading).not.toBeInViewport();
  await expect(heading).toBeInViewport();
  await expect.poll(() => card.evaluate((element) => element.scrollTop)).toBe(0);
  expect(await details.boundingBox()).toEqual(before);
  expect(await page.evaluate(() => ({ x: scrollX, y: scrollY }))).toEqual(pageScroll);

  await expect(async () => {
    await page.mouse.wheel(0, 700);
    await expect(last).toBeInViewport({ ratio: 1, timeout: 250 });
  }).toPass({ timeout: 15000, intervals: [100, 200] });
  expect(await details.boundingBox()).toEqual(before);
  expect(await card.evaluate((element) => element.scrollTop)).toBe(0);
  expect(await page.evaluate(() => ({ x: scrollX, y: scrollY }))).toEqual(pageScroll);
  await last.click();
  await expect(last).toHaveAttribute("aria-pressed", "true");
  await expect(card.getByRole("heading", { name: "Sidebar stage 24", exact: true })).toBeVisible();

  await first.focus();
  const beforePageDown = await sidebar.evaluate((element) => element.scrollTop);
  await page.keyboard.press("PageDown");
  await expect.poll(() => sidebar.evaluate((element) => element.scrollTop)).toBeGreaterThan(beforePageDown);
  await expect(first).toBeFocused();
  expect(await details.boundingBox()).toEqual(before);
  expect(await card.evaluate((element) => element.scrollTop)).toBe(0);
  expect(await page.evaluate(() => ({ x: scrollX, y: scrollY }))).toEqual(pageScroll);
});

for (const viewport of [
  { name: "short desktop", width: 1280, height: 600 },
  { name: "narrow", width: 390, height: 700 },
]) {
  for (const theme of ["light", "dark"]) {
    test(`${viewport.name}, ${theme}: expanded workflow details scroll from heading to final input with wheel and keyboard`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
      const workflow = createGenericWorkflow(WORKFLOW_ID);
      workflow.workflow_type = "ScrollRegressionWorkflow";
      workflow.status = "COMPLETED";
      workflow.search_attributes = {};
      workflow.workflow_input = {
        ...Object.fromEntries(Array.from({ length: 35 }, (_, index) => [
          `synthetic_parameter_${String(index).padStart(2, "0")}`,
          `Local fixture value ${index}`,
        ])),
        final_parameter: INPUT_END,
      };
      workflow.stages = [{
        name: "scrollable-stage", description: STAGE_TITLE,
        state: "COMPLETE", requires_approval: false,
        output: { display: "### Synthetic stage output\n\nAll operations below use local mocked data.\n\n```text\nresult: complete\nchecks: passed\n```" },
        state_history: Array.from({ length: 24 }, (_, index) => ({
          state: index === 23 ? "COMPLETE" : "IN_PROGRESS",
          time: `2026-12-03T12:${String(index).padStart(2, "0")}:00.000Z`,
        })),
        depends_on: [], approvers: [], rejecters: [], approval_threshold: 0,
        retryable: false, retry_count: 0, traceback: null, execution_time: null,
      }];
      await page.route(`**/v1/workflow/${WORKFLOW_ID}`, (route) => route.fulfill({ json: workflow }));
      await page.goto(`/workflows/${WORKFLOW_ID}`);
      const card = page.locator(".nv-card-root").filter({
        has: page.getByRole("heading", { name: STAGE_TITLE, exact: true }),
      });
      const title = card.getByRole("heading", { name: STAGE_TITLE, exact: true });
      const history = card.getByRole("button", { name: "State History", exact: true });
      const output = card.getByRole("button", { name: "Output", exact: true });
      const input = card.getByRole("button", { name: "Input Parameters", exact: true });
      await expect(output).toHaveAttribute("aria-expanded", "true");
      await history.focus();
      await page.keyboard.press("Space");
      await expect(history).toHaveAttribute("aria-expanded", "true");
      await page.keyboard.press("End");
      await expect(input).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(input).toHaveAttribute("aria-expanded", "true");
      await expect(output).toHaveAttribute("aria-expanded", "true");
      await card.evaluate(async (element) => {
        await Promise.all(element.getAnimations({ subtree: true })
          .filter((animation) => animation.effect?.getComputedTiming().iterations !== Infinity)
          .map((animation) => animation.finished.catch(() => undefined)));
      });
      if (viewport.name === "narrow") {
        const stacked = card.locator("xpath=ancestor::*[@data-stacked][1]");
        await expect(stacked).toBeVisible();
        const geometry = await stacked.evaluate((element) => ({
          height: element.clientHeight, contentHeight: element.scrollHeight,
        }));
        expect(geometry.height).toBeLessThanOrEqual(viewport.height);
        expect(geometry.contentHeight).toBeGreaterThan(geometry.height + 100);

        await title.scrollIntoViewIfNeeded();
        await expect(title).toBeInViewport({ ratio: 1 });
        const point = await stacked.evaluate((element) => {
          const bounds = element.getBoundingClientRect();
          return { x: bounds.x + bounds.width / 2, y: Math.max(120, Math.min(innerHeight - 40, bounds.y + bounds.height / 2)) };
        });
        const titleInView = () => title.evaluate((element) => {
          const bounds = element.getBoundingClientRect();
          return bounds.top >= 0 && bounds.bottom <= innerHeight;
        });
        await page.mouse.move(point.x, point.y);
        await expect(async () => {
          await page.mouse.wheel(0, 600);
          expect(await inputEndInView(stacked)).toBe(true);
        }).toPass({ timeout: 15000, intervals: [100, 200] });
        await expect.poll(() => stacked.evaluate((element) => element.scrollTop)).toBeGreaterThan(100);
        await expect(async () => {
          await page.mouse.wheel(0, -600);
          expect(await titleInView()).toBe(true);
        }).toPass({ timeout: 15000, intervals: [100, 200] });
        await expect(title).toBeInViewport({ ratio: 1 });

        await history.focus();
        const beforePageDown = await stacked.evaluate((element) => element.scrollTop);
        await page.keyboard.press("PageDown");
        await expect.poll(() => stacked.evaluate((element) => element.scrollTop)).toBeGreaterThan(beforePageDown);
        await expect(async () => {
          await page.keyboard.press("PageDown");
          expect(await inputEndInView(stacked)).toBe(true);
        }).toPass({ timeout: 15000, intervals: [100, 200] });
        await expect(async () => {
          await page.keyboard.press("PageUp");
          expect(await titleInView()).toBe(true);
        }).toPass({ timeout: 15000, intervals: [100, 200] });
        await expect(title).toBeInViewport({ ratio: 1 });
        await expect(history).toBeFocused();
        return;
      }
      const geometry = await card.evaluate((element) => ({
        height: element.clientHeight, contentHeight: element.scrollHeight,
        availableHeight: element.parentElement!.clientHeight,
      }));
      expect(geometry.height).toBeLessThanOrEqual(geometry.availableHeight + 1);
      expect(geometry.contentHeight).toBeGreaterThan(geometry.height + 100);
      const point = await card.evaluate((element) => {
        const bounds = element.getBoundingClientRect();
        return { x: bounds.x + bounds.width / 2, y: Math.max(90, Math.min(innerHeight - 40, bounds.y + bounds.height / 2)) };
      });
      await page.mouse.move(point.x, point.y);
      await expect(async () => {
        await page.mouse.wheel(0, 600);
        expect(await inputEndInView(card)).toBe(true);
      }).toPass({ timeout: 15000, intervals: [100, 200] });
      await expect.poll(() => card.evaluate((element) => element.scrollTop)).toBeGreaterThan(100);
      await expectInputEndInView(card);
      await expect(async () => {
        await page.mouse.wheel(0, -600);
        expect(await card.evaluate((element) => element.scrollTop)).toBe(0);
        expect(await title.evaluate((element) => {
          const bounds = element.getBoundingClientRect();
          return bounds.top >= 0 && bounds.bottom <= innerHeight;
        })).toBe(true);
      }).toPass({ timeout: 15000, intervals: [100, 200] });
      await expect.poll(() => card.evaluate((element) => element.scrollTop)).toBe(0);
      await expect(title).toBeInViewport({ ratio: 1 });
      await expect(history).toBeInViewport({ ratio: 1 });
      await history.focus();
      await page.keyboard.press("PageDown");
      await expect.poll(() => card.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
      await expect(async () => {
        await page.keyboard.press("PageDown");
        expect(await inputEndInView(card)).toBe(true);
      }).toPass({ timeout: 15000, intervals: [100, 200] });
      await expectInputEndInView(card);
      await expect(async () => {
        await page.keyboard.press("PageUp");
        expect(await card.evaluate((element) => element.scrollTop)).toBe(0);
        expect(await title.evaluate((element) => {
          const bounds = element.getBoundingClientRect();
          return bounds.top >= 0 && bounds.bottom <= innerHeight;
        })).toBe(true);
      }).toPass({ timeout: 15000, intervals: [100, 200] });
      await expect.poll(() => card.evaluate((element) => element.scrollTop)).toBe(0);
      await expect(title).toBeInViewport({ ratio: 1 });
      await expect(history).toBeFocused();
    });
  }
}
