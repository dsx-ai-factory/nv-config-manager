/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import { expect } from "@playwright/test";
import { test } from "./shared/utils";

test("keeps the full brand, navigation and header actions inside narrow and wide viewports", async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => document.fonts.ready);
  const header = page.getByRole("banner");
  const targets = [
    header.getByRole("link", { name: "NVIDIA Config Manager", exact: true }),
    ...["Workflows", "Configs", "DHCP"].map((name) => header.getByRole("link", { name, exact: true })),
    ...["New workflow", "User roles", "Toggle theme"].map((name) => header.getByRole("button", { name, exact: true })),
  ];
  for (const width of [320, 390, 640, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const boxes = [];
    for (const target of targets) {
      await expect(target).toBeVisible();
      const box = await target.boundingBox();
      expect(box).not.toBeNull();
      expect(box!.x).toBeGreaterThanOrEqual(-1);
      expect(box!.x + box!.width).toBeLessThanOrEqual(width + 1);
      boxes.push(box!);
    }
    for (let first = 0; first < boxes.length; first++) {
      for (let second = first + 1; second < boxes.length; second++) {
        const a = boxes[first]; const b = boxes[second];
        const overlapX = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
        const overlapY = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
        expect(overlapX <= 1 || overlapY <= 1, `Header targets ${first}/${second} overlap at ${width}px`).toBe(true);
      }
    }
  }
});

test("the styled code block copies the unchanged full config through the existing action", async ({ page }) => {
  const copied: string[] = [];
  await page.exposeFunction("__recordCopiedConfig", (value: string) => { copied.push(value); });
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: (value: string) => (window as unknown as {
          __recordCopiedConfig: (text: string) => Promise<void>;
        }).__recordCopiedConfig(value),
      },
    });
  });
  await page.goto("/device/device-uuid-1/running-config.txt?file_type=intended");
  const copy = page.getByRole("button", { name: "Copy", exact: true });
  await expect(copy).toHaveCount(1);
  await expect(page.locator("pre")).toContainText("hostname spine-001");
  await copy.click();
  await expect.poll(() => copied).toEqual([
    "! Sample running config\nhostname spine-001\ninterface eth0\n  ip address 10.0.0.1/24\n",
  ]);
  await expect(page.getByRole("button", { name: "Copied", exact: true })).toBeVisible();
  await expect(copy).toBeVisible();
});

for (const width of [390, 1440]) {
  test(`keeps a complete rich error notification readable and dismissible at ${width}px`, async ({ page }) => {
    const message = "The device refused the clear operation. Its lease remains available for inspection. "
      + "Review the current network state and try again after the controller is ready. "
      + "No device configuration or existing workflow was changed by this failed request.";
    let attempts = 0;
    await page.route("**/lease/10.0.0.10", async (route) => {
      attempts++;
      expect(route.request().method()).toBe("DELETE");
      await route.fulfill({ status: 500, json: { detail: message } });
    });
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/dhcp");
    await page.getByRole("button", { name: "Clear lease 10.0.0.10", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Clear DHCP lease?", exact: true });
    await dialog.getByRole("button", { name: "Clear lease", exact: true }).click();
    const notification = page.locator("li.nv-notification-root");
    await expect(notification.getByText("Unable to clear lease", { exact: true })).toBeVisible();
    await expect(notification.getByText(message, { exact: true })).toBeVisible();
    await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
    await notification.hover();
    const geometry = await notification.evaluate((element) => {
      const box = element.getBoundingClientRect();
      return { left: box.left, right: box.right, top: box.top, bottom: box.bottom,
        height: element.clientHeight, contentHeight: element.scrollHeight, viewportHeight: innerHeight };
    });
    expect(geometry.left).toBeGreaterThanOrEqual(0);
    expect(geometry.right).toBeLessThanOrEqual(width);
    expect(geometry.top).toBeGreaterThanOrEqual(0);
    expect(geometry.bottom).toBeLessThanOrEqual(geometry.viewportHeight);
    expect(geometry.contentHeight).toBeLessThanOrEqual(geometry.height + 1);
    await notification.locator("button[toast-close]").click();
    await expect(notification).toHaveCount(0);
    expect(attempts).toBe(1);
  });
}
