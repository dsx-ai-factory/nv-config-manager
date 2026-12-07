/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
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
