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
    const dashboard = page.getByRole("link", { name: /^DHCP Dashboard/ });
    await expect(dashboard).toBeVisible();
    const dashboardCard = dashboard.locator(".nv-card-root");
    await expect(dashboardCard).toHaveCSS(
      "background-color", theme === "light" ? "rgb(255, 255, 255)" : "rgb(25, 29, 23)",
    );
    await expect(dashboardCard).toHaveCSS(
      "border-top-color", theme === "light" ? "rgb(226, 229, 223)" : "rgb(46, 53, 43)",
    );
    const appearance = await page.locator("body").evaluate(async (body) => {
      // Render some monospace text so the browser loads the face the page really uses.
      // document.fonts.load() would also try the shadowed Foundations @font-face rules
      // that still point at the brand CDN, which the page itself never requests.
      const probe = document.createElement("span");
      probe.style.fontFamily = '"JetBrains Mono"';
      probe.textContent = "0";
      document.body.append(probe);
      probe.getBoundingClientRect();
      await document.fonts.ready;
      probe.remove();
      const mono = [...document.fonts].filter((font) => font.family.replaceAll('"', "") === "JetBrains Mono");
      const style = getComputedStyle(body);
      return {
        theme: style.getPropertyValue("--nv-current-theme").trim(),
        background: style.backgroundColor,
        headerBackground: getComputedStyle(document.querySelector("header")!).backgroundColor,
        color: style.color,
        fontSize: style.fontSize,
        lineHeight: style.lineHeight,
        monoLoaded: mono.some((font) => font.status === "loaded") && mono.every((font) => font.status !== "error"),
      };
    });
    expect(appearance).toEqual({
      theme,
      background: theme === "light" ? "rgb(244, 245, 243)" : "rgb(8, 10, 7)",
      headerBackground: theme === "light" ? "rgb(255, 255, 255)" : "rgb(14, 17, 13)",
      color: theme === "light" ? "rgb(13, 13, 13)" : "rgb(244, 246, 241)",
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

  test(`uses the ${theme} palette for shared tables and tabs`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);

    for (const [path, nextTab] of [
      ["/configs", "Backup Configs"],
      ["/dhcp", "Reservations"],
      ["/workflows", null],
    ] as const) {
      await test.step(path, async () => {
        await page.goto(path);
        const table = path === "/workflows"
          ? page.getByTestId("workflow-table-card").getByRole("table")
          : page.getByRole("table");
        await expect(table).toHaveCSS(
          "background-color", theme === "light" ? "rgb(255, 255, 255)" : "rgb(20, 23, 19)",
        );
        await expect(table.locator("thead")).toHaveCSS(
          "background-color", theme === "light" ? "rgb(250, 251, 248)" : "rgb(16, 19, 15)",
        );
        const row = table.locator("tbody").getByRole("row").first();
        await row.hover();
        await expect(row).toHaveCSS(
          "background-color", theme === "light" ? "rgb(244, 245, 243)" : "rgb(23, 27, 21)",
        );

        if (nextTab) {
          const tabList = page.getByRole("tablist");
          const selectedTab = page.getByRole("tab", { selected: true });
          await expect(selectedTab).toHaveCSS("background-color", "rgb(141, 198, 63)");
          await expect(selectedTab).toHaveCSS("color", "rgb(17, 24, 17)");
          const gaps = await tabList.evaluate((element) => {
            const track = element.getBoundingClientRect();
            const tabs = Array.from(
              element.querySelectorAll('[role="tab"]'),
              (tab) => tab.getBoundingClientRect(),
            );
            return [
              tabs[0].left - track.left,
              track.right - tabs[tabs.length - 1].right,
              ...tabs.flatMap((tab, index) => [
                tab.top - track.top,
                track.bottom - tab.bottom,
                index === 0 ? 0 : tab.left - tabs[index - 1].right,
              ]),
            ];
          });
          expect(Math.max(...gaps.map(Math.abs))).toBeLessThan(0.5);

          const tab = page.getByRole("tab", { name: nextTab, exact: true });
          await tab.click();
          await expect(tab).toHaveAttribute("aria-selected", "true");
          await expect(tab).toHaveCSS("background-color", "rgb(141, 198, 63)");
        }
      });
    }
  });

  test(`uses the ${theme} button palette across the app`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    const surface = theme === "light" ? "rgb(255, 255, 255)" : "rgb(20, 23, 19)";
    const hover = theme === "light" ? "rgb(230, 233, 227)" : "rgb(38, 45, 35)";
    const border = theme === "light" ? "rgb(226, 229, 223)" : "rgb(46, 53, 43)";
    const hoverBorder = theme === "light" ? "rgb(207, 213, 202)" : "rgb(67, 75, 61)";

    await page.goto("/workflows");
    const refresh = page.getByRole("button", { name: "Refresh workflows", exact: true });
    await expect(refresh).toBeEnabled({ timeout: 20_000 });
    await expect(refresh).toHaveCSS("background-color", surface);
    await expect(refresh).toHaveCSS("border-top-color", border);
    await refresh.hover();
    await expect(refresh).toHaveCSS("background-color", hover);
    await expect(refresh).toHaveCSS("border-top-color", hoverBorder);

    const launcher = page.getByRole("button", { name: "New workflow", exact: true });
    await expect(launcher).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await launcher.hover();
    await expect(launcher).toHaveCSS("background-color", hover);

    await page.getByRole("button", { name: "Filter Start Time", exact: true }).click();
    const filter = page.getByRole("dialog", { name: "Start time filter", exact: true });
    await filter.getByTestId("nv-date-picker-calendar-today-button").click();
    await page.mouse.move(0, 0);
    const apply = filter.getByRole("button", { name: "Apply", exact: true });
    await expect(apply).toHaveCSS("background-color", "rgb(141, 198, 63)");
    await expect(apply).toHaveCSS("color", "rgb(17, 24, 17)");
    await apply.hover();
    await expect(apply).toHaveCSS("background-color", "rgb(179, 224, 122)");

    await page.goto("/dhcp");
    await page.getByRole("button", { name: "Clear lease 10.0.0.10", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("button", { name: "Cancel", exact: true }))
      .toHaveCSS("background-color", surface);
    const destructive = dialog.getByRole("button", { name: "Clear lease", exact: true });
    await expect(destructive).toHaveCSS(
      "background-color", theme === "light" ? "rgb(192, 57, 43)" : "rgb(255, 133, 116)",
    );
    await expect(destructive).toHaveCSS(
      "color", theme === "light" ? "rgb(255, 255, 255)" : "rgb(17, 24, 17)",
    );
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
