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
import { test } from "./shared/utils";

for (const theme of ["light", "dark"] as const) {
  test(`renders the saved ${theme} Foundations theme with local assets`, async ({ page }) => {
    const remoteAssets: string[] = [];
    const localFonts: number[] = [];
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("response", (response) => {
      if (response.url().includes("/_next/") && response.url().includes(".woff2")) {
        localFonts.push(response.status());
      }
    });
    await page.route(/https:\/\/(webassets\.nvidia\.com|brand-assets\.cne\.ngc\.nvidia\.com)\//, (route) => {
      remoteAssets.push(route.request().url());
      return route.abort("blockedbyclient");
    });
    await page.emulateMedia({ colorScheme: theme === "light" ? "dark" : "light" });
    await page.addInitScript((value) => {
      if (!localStorage.getItem("theme")) localStorage.setItem("theme", value);
    }, theme);
    await page.goto("/");
    await expect(page.locator("html")).toHaveClass(new RegExp(`nv-${theme}`));
    await expect(page.getByRole("heading", { name: "DHCP Dashboard", exact: true })).toBeVisible();
    const appearance = await page.locator("body").evaluate(async (body) => {
      const fonts = await document.fonts.load('14px "JetBrains Mono"');
      await document.fonts.ready;
      const style = getComputedStyle(body);
      return {
        theme: style.getPropertyValue("--nv-current-theme").trim(),
        background: style.backgroundColor,
        fontSize: style.fontSize,
        lineHeight: style.lineHeight,
        monoLoaded: fonts.length > 0 && fonts.every((font) => font.status === "loaded"),
      };
    });
    expect(appearance).toEqual({
      theme, background: theme === "light" ? "rgb(255, 255, 255)" : "rgb(12, 12, 12)",
      fontSize: "14px", lineHeight: "21px", monoLoaded: true,
    });
    expect(localFonts.length).toBeGreaterThan(0);
    expect(localFonts.every((status) => status === 200)).toBe(true);
    expect(remoteAssets).toEqual([]);
    expect(errors).toEqual([]);

    await page.getByRole("button", { name: "Toggle theme" }).click();
    const nextTheme = theme === "light" ? "dark" : "light";
    await expect(page.locator("html")).toHaveClass(new RegExp(`nv-${nextTheme}`));
    await page.reload();
    await expect(page.locator("html")).toHaveClass(new RegExp(`nv-${nextTheme}`));
  });
}

test("maps system theme changes to Foundations without saving a preference", async ({ page }) => {
  await page.addInitScript(() => localStorage.removeItem("theme"));
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  await expect(page.locator("html")).toHaveClass(/nv-dark/);
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).toHaveClass(/nv-light/);
});

for (const width of [390, 1440]) {
  test(`keeps the account popover usable at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem("theme", "dark"));
    await page.goto("/");
    const trigger = page.getByRole("button", { name: "User roles", exact: true });
    await expect(trigger).toBeVisible();
    await trigger.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("Username", { exact: true })).toBeVisible();
    await expect(dialog.getByRole("link", { name: "Logout" })).toHaveAttribute("href", "/auth/logout");
    await expect.poll(async () => dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);
    await dialog.evaluate(async (element) => {
      await document.fonts.ready;
      await Promise.all(element.getAnimations().map((animation) => animation.finished.catch(() => undefined)));
    });
    const initial = await dialog.boundingBox();
    expect(initial).not.toBeNull();
    expect(initial!.x).toBeGreaterThanOrEqual(0);
    expect(initial!.x + initial!.width).toBeLessThanOrEqual(width);
    expect(await dialog.evaluate((element) => getComputedStyle(element).getPropertyValue("--nv-current-theme").trim())).toBe("dark");
    await page.evaluate(() => window.scrollTo(0, 200));
    await expect(dialog).toBeVisible();
    const anchor = await trigger.boundingBox();
    const afterScroll = await dialog.boundingBox();
    expect(afterScroll!.y).toBeGreaterThanOrEqual(anchor!.y + anchor!.height);
    expect(afterScroll!.y + afterScroll!.height).toBeLessThanOrEqual(900);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
    await trigger.click();
    await expect(dialog).toBeVisible();
    await dialog.evaluate(async (element) => {
      await Promise.all(element.getAnimations().map((animation) => animation.finished.catch(() => undefined)));
    });
    // The footer stays outside the panel even when the narrow page title is covered.
    await page.getByRole("contentinfo").click({ position: { x: 8, y: 8 } });
    await expect(dialog).toBeHidden();
  });
}
