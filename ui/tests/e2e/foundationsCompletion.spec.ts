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
import { test } from "./shared/utils";

async function expectReadableNotification(notification: Locator, width: number) {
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
  if (width < 640) {
    expect(geometry.top).toBeLessThanOrEqual(24);
  } else {
    expect(geometry.bottom).toBeGreaterThanOrEqual(geometry.viewportHeight - 24);
    expect(geometry.right).toBeGreaterThanOrEqual(width - 24);
  }
}

test("keeps the full brand, navigation and header actions inside narrow and wide viewports", async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => document.fonts.ready);
  const header = page.getByRole("banner");
  const routes = header.getByTestId("nv-horizontal-nav-root");
  const brand = header.getByRole("link", { name: "NVIDIA Config Manager", exact: true });
  await expect(brand).toHaveText("NVIDIA Config Manager");
  await expect(brand).toHaveAttribute("href", "/");
  const targets = [
    brand,
    ...["Explore", "Workflows", "Configurations", "DHCP"].map((name) => routes.getByRole("link", { name, exact: true })),
    ...["Resources", "New workflow", "User roles", "Toggle theme"].map((name) => header.getByRole("button", { name, exact: true })),
  ];
  const toggle = header.getByRole("button", { name: "Toggle navigation" });
  for (const width of [320, 390, 640, 799, 800, 991, 992, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    if (width < 800) await toggle.click();
    const brandLines = await brand.evaluate((link) =>
      Math.round(link.getBoundingClientRect().height / parseFloat(getComputedStyle(link).lineHeight)),
    );
    expect(brandLines).toBeLessThanOrEqual(2);
    const boxes = [];
    for (const target of width < 800 ? [...targets, toggle] : targets) {
      await expect(target).toBeVisible();
      const box = await target.boundingBox();
      expect(box).not.toBeNull();
      expect(box!.x).toBeGreaterThanOrEqual(-1);
      expect(box!.x + box!.width).toBeLessThanOrEqual(width + 1);
      boxes.push(box!);
    }
    if (width < 800) await toggle.click();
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
  const copy = page.getByRole("button", { name: "Copy configuration", exact: true });
  await expect(copy).toHaveCount(1);
  await expect(page.locator("pre")).toContainText("hostname spine-001");
  await copy.click();
  await expect.poll(() => copied).toEqual([
    "! Sample running config\nhostname spine-001\ninterface eth0\n  ip address 10.0.0.1/24\n",
  ]);
  await expect(page.getByRole("button", { name: "Copied configuration", exact: true })).toBeVisible();
});

test("configuration highlighting preserves Prism languages, line numbers and the saved theme", async ({ page }) => {
  const source = "# Example reverse proxy\nserver {\n  listen 443 ssl;\n  server_name config.example.test;\n  location /api/ {\n    proxy_pass http://127.0.0.1:9000;\n  }\n}\n";
  const copied: string[] = [];
  await page.exposeFunction("__recordHighlightedConfig", (value: string) => { copied.push(value); });
  await page.addInitScript(() => {
    if (!localStorage.getItem("theme")) localStorage.setItem("theme", "light");
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: (value: string) => (window as unknown as {
          __recordHighlightedConfig: (text: string) => Promise<void>;
        }).__recordHighlightedConfig(value),
      },
    });
  });
  await page.route("**/v1/config/device-uuid-1/nginx.conf**", async (route) => {
    const file = {
      id: "highlighted-config", device_uuid: "device-uuid-1", filename: "nginx.conf",
      file_type: "intended", version: 1, content: source, content_hash: "nginx-example-hash",
      author: "admin", commit_message: "Example reverse proxy", created_at: "2026-11-24T15:00:00Z",
    };
    await route.fulfill({ json: new URL(route.request().url()).pathname.endsWith("/versions")
      ? { device_uuid: file.device_uuid, filename: file.filename, versions: [file] }
      : file });
  });
  await page.goto("/device/device-uuid-1/nginx.conf?file_type=intended");
  await expect(page.getByRole("heading", { name: "nginx.conf", exact: true })).toBeVisible();
  await expect(page.locator("html")).toHaveClass(/nv-light/);
  const code = page.locator("pre > code");
  // Inline Prism styles retain .token while consuming theme selector classes.
  const keyword = code.locator(".token").filter({ hasText: /^\s*server\s*$/ }).first();
  const lineNumbers = code.locator(".linenumber");
  await expect(keyword).toBeVisible();
  await expect(lineNumbers.first()).toBeVisible();
  await expect(lineNumbers.first()).toHaveText("1");
  await expect(lineNumbers.nth(1)).toHaveText("2");
  const lightColor = await keyword.evaluate((element) => getComputedStyle(element).color);
  expect(lightColor).not.toBe(await code.evaluate((element) => getComputedStyle(element).color));
  expect(await code.locator(".token").evaluateAll((tokens) => new Set(tokens.map((token) => getComputedStyle(token).color)).size)).toBeGreaterThan(1);

  await page.getByRole("button", { name: "Toggle theme", exact: true }).click();
  await expect(page.locator("html")).toHaveClass(/nv-dark/);
  await expect.poll(() => keyword.evaluate((element) => getComputedStyle(element).color)).not.toBe(lightColor);
  const darkColor = await keyword.evaluate((element) => getComputedStyle(element).color);
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/nv-dark/);
  await expect(keyword).toBeVisible();
  await expect.poll(() => keyword.evaluate((element) => getComputedStyle(element).color)).toBe(darkColor);
  expect(await page.evaluate(() => localStorage.getItem("theme"))).toBe("dark");
  await expect(lineNumbers.first()).toBeVisible();
  await expect(lineNumbers.first()).toHaveText("1");
  await expect(lineNumbers.nth(1)).toHaveText("2");

  const copy = page.getByRole("button", { name: "Copy configuration", exact: true });
  await expect(copy).toHaveText("Copy");
  await copy.click();
  await expect.poll(() => copied).toEqual([source]);
  await expect(page.getByRole("button", { name: "Copied configuration", exact: true })).toHaveText("Copied");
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
    const notification = page.getByRole("region", { name: "Notifications (F8)", exact: true }).locator(".nv-notification-root");
    await expect(notification.getByText("Unable to clear lease", { exact: true })).toBeVisible();
    await expect(notification.getByText(message, { exact: true })).toBeVisible();
    await expectReadableNotification(notification, width);
    await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(dialog).toBeHidden();
    await expectReadableNotification(notification, width);
    await notification.getByRole("button", { name: "Dismiss notification" }).click();
    await expect(notification).toHaveCount(0);
    expect(attempts).toBe(1);
  });
}

test("F8 focuses the notification viewport and Escape dismisses the failed DHCP request", async ({ page }) => {
  const message = "The lease could not be cleared while the controller was unavailable.";
  let attempts = 0;
  await page.route("**/lease/10.0.0.10", async (route) => {
    attempts++;
    await route.fulfill({ status: 500, json: { detail: message } });
  });
  await page.goto("/dhcp");
  await page.getByRole("button", { name: "Clear lease 10.0.0.10", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Clear DHCP lease?", exact: true });
  await dialog.getByRole("button", { name: "Clear lease", exact: true }).click();
  const region = page.getByRole("region", { name: "Notifications (F8)", exact: true });
  const notification = region.locator(".nv-notification-root");
  await expect(notification.getByText(message, { exact: true })).toBeVisible();
  await page.keyboard.press("F8");
  await expect(region.locator("ol")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(notification).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(notification).toHaveCount(0);
  await expect(dialog).toBeVisible();
  expect(attempts).toBe(1);
  await dialog.getByRole("button", { name: "Clear lease", exact: true }).click();
  await expect(notification.getByText(message, { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog).toBeHidden();
  await page.keyboard.press("F8");
  await expect(region.locator("ol")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(notification).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(notification).toHaveCount(0);
  expect(attempts).toBe(2);
});

test("a later DHCP failure replaces the prior notification without bringing it back after dismissal", async ({ page }) => {
  const messages = ["First clear attempt was rejected by controller A.", "Second clear attempt was rejected by controller B."];
  let attempts = 0;
  await page.route("**/lease/10.0.0.10", async (route) => {
    const message = messages[attempts++];
    expect(message).toBeDefined();
    await route.fulfill({ status: 500, json: { detail: message } });
  });
  await page.goto("/dhcp");
  await page.getByRole("button", { name: "Clear lease 10.0.0.10", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Clear DHCP lease?", exact: true });
  const notifications = page.getByRole("region", { name: "Notifications (F8)", exact: true }).locator(".nv-notification-root");
  await dialog.getByRole("button", { name: "Clear lease", exact: true }).click();
  await expect(notifications).toHaveCount(1);
  await expect(notifications.getByText(messages[0], { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Clear lease", exact: true }).click();
  await expect(notifications).toHaveCount(1);
  await expect(notifications.getByText(messages[1], { exact: true })).toBeVisible();
  await expect(page.getByText(messages[0], { exact: true })).toHaveCount(0);
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(dialog).toBeHidden();
  await notifications.getByRole("button", { name: "Dismiss notification" }).click();
  await expect(notifications).toHaveCount(0);
  // A queued earlier notification would reappear after the latest exit finishes.
  await page.waitForTimeout(1000);
  await expect(notifications).toHaveCount(0);
  await expect(page.getByText(messages[0], { exact: true })).toHaveCount(0);
  expect(attempts).toBe(2);
});
