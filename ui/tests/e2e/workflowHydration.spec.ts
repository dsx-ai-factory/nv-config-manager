/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import { expect, type Locator } from "@playwright/test";
import { test } from "./shared/utils";
import { DISCLOSURE_WORKFLOW_ID, mockDisclosureWorkflow } from "./shared/disclosureFixtures";

async function expectSizes(group: Locator, sizes: number[]) {
  await expect.poll(() => group.locator("[data-panel]").evaluateAll((panels) =>
    panels.map((panel) => Number(panel.getAttribute("data-panel-size")))
  )).toEqual(sizes);
}

test("workflow panels hydrate on direct navigation and reload without changing layout or requests", async ({ page }) => {
  const pageErrors: string[] = [];
  const panelErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type()) && /hydrat|No group found|No group element|Missing resize handle|react-resizable/i.test(message.text())) {
      panelErrors.push(message.text());
    }
  });
  const { requests } = await mockDisclosureWorkflow(page);
  let release = () => {};
  let gate = Promise.resolve();
  await page.route(`**/v1/workflow/${DISCLOSURE_WORKFLOW_ID}`, async (route) => {
    await gate;
    await route.fallback();
  });

  for (const navigation of ["direct", "reload"] as const) {
    gate = new Promise<void>((resolve) => { release = resolve; });
    try {
      if (navigation === "direct") await page.goto(`/workflows/${DISCLOSURE_WORKFLOW_ID}`);
      else await page.reload();

      const loading = page.locator("#workflow-loading-panels:visible");
      await expect(loading).toHaveCount(1);
      await expectSizes(loading, [25, 75]);
      const loadingHandle = loading.getByRole("separator");
      await expect(loadingHandle).toHaveAttribute("aria-valuenow", "25");
      await loadingHandle.focus();
      await page.keyboard.press("ArrowRight");
      await expectSizes(loading, [35, 65]);
    } finally {
      release();
    }

    await expect(page.getByRole("heading", { name: "Workflow Details", exact: true })).toBeVisible();
    await expect(page.getByText("second stage output", { exact: true })).toBeVisible();
    await expect(page.locator("#workflow-loading-panels")).toHaveCount(0);
    const loaded = page.locator("[data-panel-group]:visible");
    await expect(loaded).toHaveCount(1);
    await expectSizes(loaded, [25, 75]);
    const handle = loaded.getByRole("separator");
    await handle.focus();
    await page.keyboard.press("ArrowRight");
    await expectSizes(loaded, [35, 65]);
    await expect(handle).toBeFocused();
    expect(requests()).toBe(navigation === "direct" ? 1 : 2);
    expect(pageErrors).toEqual([]);
    expect(panelErrors).toEqual([]);
  }
});
