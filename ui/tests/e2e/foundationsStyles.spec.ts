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
import { WORKFLOW_FORM_FIXTURES } from "@/mocks/data/workflowForms";

for (const theme of ["light", "dark"] as const) {
  test(`${theme} device status menu distinguishes hover, keyboard focus and selection`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    await page.goto("/configs");
    await page.getByRole("combobox", { name: "Device status" }).click();
    const active = page.getByRole("option", { name: "Active devices" });
    const all = page.getByRole("option", { name: "All devices" });
    await expect(active).toBeFocused();
    const highlight = await active.evaluate((el) => getComputedStyle(el).backgroundColor);
    if (theme === "light") expect(highlight).toBe("rgb(230, 233, 227)");
    expect(highlight).not.toBe("rgba(0, 0, 0, 0)");
    await expect(all).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await all.hover();
    await expect(all).toHaveCSS("background-color", highlight);
    await expect(active).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await expect(active).toHaveAttribute("aria-selected", "true");
    await page.mouse.move(0, 0);
    await expect(active).toHaveCSS("background-color", highlight);
    await expect(all).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await page.keyboard.press("End");
    await expect(all).toBeFocused();
    await expect(all).toHaveCSS("outline-width", "2px");
    await expect(all).toHaveCSS("outline-style", "solid");
    await expect(all).toHaveCSS("outline-color", theme === "light" ? "rgb(51, 82, 10)" : "rgb(154, 208, 74)");
    await expect(active).toHaveAttribute("aria-selected", "true");
    await expect(active).toHaveCSS("background-color", highlight);
    await expect(all).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await page.keyboard.press("Enter");
    await page.getByRole("combobox", { name: "Device status" }).click();
    await expect(all).toHaveAttribute("aria-selected", "true");
    await expect(all).toHaveCSS("background-color", highlight);
    await expect(active).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
  });

  test(`configuration tabs match navigation and toolbar controls show focus in ${theme} mode`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    await page.goto("/configs");
    await expect(page.locator("html")).toHaveClass(new RegExp(`nv-${theme}`));
    const search = page.getByRole("searchbox", { name: "Search devices" });
    const field = page.locator(".nv-input-shell").filter({ has: search });
    const status = page.getByRole("combobox", { name: "Device status" });
    const dropdown = page.locator(".nv-input-shell").filter({ has: status });
    const download = page.getByRole("button", { name: /Download all/ });
    const idle = theme === "light" ? "rgb(108, 113, 104)" : "rgb(131, 138, 125)";
    const hover = theme === "light" ? "rgb(82, 82, 82)" : "rgb(168, 175, 162)";
    await expect(download).toBeEnabled();
    await expect(download).toHaveCSS("font-weight", "700");
    await expect(download.locator("svg")).toHaveCSS("stroke-width", "2px");
    for (const control of [field, dropdown, download]) {
      await expect(control).toHaveCSS("border-top", `1px solid ${idle}`);
      await control.hover();
      await expect(control).toHaveCSS("border-top", `1px solid ${hover}`);
    }
    const green = theme === "light" ? "rgb(51, 82, 10)" : "rgb(154, 208, 74)";
    const expectFilterRing = async (control: Locator) => {
      await expect(control).toHaveCSS("outline-color", green);
      await expect(control).toHaveCSS("outline-style", "solid");
      await expect(control).toHaveCSS("outline-width", "1px");
      await expect(control).toHaveCSS("outline-offset", "-1px");
      await expect(control).toHaveCSS("border-top-color", green);
    };
    await search.click();
    await expectFilterRing(field);
    await page.keyboard.press("Tab");
    await expect(field).toHaveCSS("outline-color", "rgba(0, 0, 0, 0)");
    await expectFilterRing(dropdown);
    await page.keyboard.press("Shift+Tab");
    await expect(search).toBeFocused();
    await expectFilterRing(field);
    await page.keyboard.press("Tab");
    await expect(status).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(download).toBeFocused();
    await expect(download).toHaveCSS("outline-color", "rgb(90, 143, 0)");
    await expect(download).toHaveCSS("outline-style", "solid");
    await expect(download).toHaveCSS("outline-width", "2px");
    await expect(download).toHaveCSS("outline-offset", "-2px");
    await status.click();
    await expect(status).toHaveAttribute("aria-expanded", "true");
    await expectFilterRing(dropdown);
    await page.getByRole("option", { name: "All devices" }).click();
    await expect(status).toHaveText("All devices");
    await expect(status).toHaveAttribute("aria-expanded", "false");
    await expectFilterRing(dropdown);
    const inactive = page.getByRole("row").filter({ hasText: "decomm-001" });
    const secondary = theme === "light" ? "rgb(82, 82, 82)" : "rgb(168, 175, 162)";
    const danger = theme === "light" ? "rgb(180, 35, 24)" : "rgb(255, 155, 143)";
    await expect(inactive).toHaveCSS("opacity", "1");
    await expect(inactive.getByRole("link")).toHaveCSS("color", secondary);
    await expect(inactive.locator('td[data-label="Latest change"]')).toHaveCSS("color", secondary);
    const activeRow = page.getByRole("row").filter({ hasText: "leaf-001" });
    const activeBackground = await activeRow.evaluate((row) => getComputedStyle(row).backgroundColor);
    await expect(inactive).not.toHaveCSS("background-color", activeBackground);
    const badge = inactive.locator(".nv-badge");
    await expect(badge).toHaveText("Inactive");
    await expect(badge).toHaveCSS("font-weight", "400");
    await expect(badge).toContainClass("nv-badge--color-gray");
    const badgeBorder = theme === "light" ? "rgb(75, 75, 75)" : "rgb(167, 167, 167)";
    await expect(badge).toHaveCSS("border-top", `1px solid ${badgeBorder}`);
    await expect(badge).toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await expect(badge).toHaveCSS("color", theme === "light" ? "rgb(13, 13, 13)" : "rgb(244, 246, 241)");
    await expect(inactive.locator('td[data-label="Site"]')).toHaveText("PDX01");
    const updated = inactive.locator("time");
    await expect(updated).toHaveText(/\d+\/\d+\/\d{4} \d{2}:\d{2} [AP]M/);
    await expect(updated).toHaveAttribute("title", /\S/);
    const remove = inactive.getByRole("button", { name: "Delete configurations for decomm-001" });
    await expect(remove.locator("svg")).toHaveCSS("color", danger);
    await remove.hover();
    await expect(remove).toHaveCSS("background-color", theme === "light" ? "rgb(255, 215, 215)" : "rgb(75, 4, 4)");
    await expect(remove.locator("svg")).toHaveCSS("color", danger);
    await status.click();
    await page.keyboard.press("Escape");
    await expect(status).toHaveAttribute("aria-expanded", "false");
    await search.click();
    await expect(dropdown).toHaveCSS("outline-color", "rgba(0, 0, 0, 0)");
    const navigation = page.getByRole("navigation", { name: "Main navigation" })
      .getByRole("link", { name: "Configurations" });
    const brand = await navigation.evaluate((el) => getComputedStyle(el, "::before").borderBottomColor);
    for (const name of ["Intended", "Backup"]) {
      const tab = page.getByRole("tab", { name });
      await tab.click();
      await expect(tab).toHaveAttribute("aria-selected", "true");
      await expect.poll(() => tab.evaluate((el) => {
        const line = getComputedStyle(el, "::before");
        return {
          color: line.borderBottomColor,
          width: line.borderBottomWidth,
          inset: parseFloat(line.bottom) + parseFloat(getComputedStyle(el).borderBottomWidth),
        };
      })).toEqual({ color: brand, width: "2px", inset: 0 });
    }
  });

  test(`keeps workflow warnings readable in ${theme} mode`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    for (const variant of ["destructive", "warning", "membership"] as const) {
      const form = structuredClone(variant === "membership"
        ? WORKFLOW_FORM_FIXTURES.IBPKeyMemberUpdateWorkflow
        : WORKFLOW_FORM_FIXTURES.DeployWorkflow);
      if (variant !== "membership") {
        form.ui_schema.commit_confirm = {
          ...form.ui_schema.commit_confirm as object,
          "ui:helpVariant": variant,
        };
        form.requires.push("theme.help-variant.v1");
      }
      // Serve each schema through a catalog entry available in the shared mocks.
      await page.route("**/v1/workflow/deploy/form", (route) => route.fulfill({ json: form }));
      await page.goto("/workflows/new/deploy");
      const notice = page.getByRole("alert").filter({
        hasText: variant === "membership" ? "Any current members" : "Rollback if device",
      });
      await expect(notice).toBeVisible();
      const colors = await notice.evaluate((element) => {
        const style = getComputedStyle(element);
        const rgb = (color: string) => color.match(/[\d.]+/g)!.slice(0, 3).map(Number);
        const text = rgb(style.color);
        const background = rgb(style.backgroundColor);
        const luminance = (channels: number[]) => channels.map((value) => {
          const c = value / 255;
          return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
        }).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
        const values = [luminance(text), luminance(background)].sort((a, b) => a - b);
        return { text, border: style.borderTopColor, contrast: (values[1] + 0.05) / (values[0] + 0.05) };
      });
      expect(colors.contrast, variant).toBeGreaterThanOrEqual(4.5);
      expect(colors.text[0]).toBeGreaterThan(colors.text[2]);
      if (variant === "warning") {
        expect(colors.text[1]).toBeGreaterThan(colors.text[2]);
      } else {
        expect(colors.text[0]).toBeGreaterThan(colors.text[1]);
        if (theme === "dark") {
          expect(colors.text).toEqual([255, 155, 143]);
          expect(colors.border).toBe("rgb(136, 68, 62)");
        }
      }
    }
  });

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
    const activeTab = page.getByRole("navigation", { name: "Main navigation" })
      .locator('a[aria-current="page"]');
    await expect.poll(() => activeTab.evaluate((tab) =>
      getComputedStyle(tab, "::after").borderBottomColor,
    )).toBe("rgb(118, 185, 0)");
    const dashboardCard = page.getByRole("main").getByRole("link", { name: /Inspect DHCP/ });
    await expect(dashboardCard).toBeVisible();
    await expect(dashboardCard).toHaveClass(/nv-card-root--interactive/);
    await expect(dashboardCard).toHaveCSS(
      "background-color", theme === "light" ? "rgb(255, 255, 255)" : "rgb(25, 29, 23)",
    );
    await expect(dashboardCard).toHaveCSS(
      "border-top-color", theme === "light" ? "rgb(226, 229, 223)" : "rgb(46, 53, 43)",
    );
    const appearance = await page.locator("body").evaluate(async (body) => {
      // The Latin digit loads the bundled face and the Japanese text exercises
      // glyph fallback, which can otherwise trigger a CDN request in Firefox.
      const probe = document.createElement("span");
      probe.className = "text-mono-md";
      probe.textContent = "0 日本語";
      document.body.append(probe);
      probe.getBoundingClientRect();
      await document.fonts.ready;
      probe.remove();
      const mono = [...document.fonts].filter((font) => font.family.replaceAll('"', "") === "JetBrains Mono Local");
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
      ["/configs", "Backup"],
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
        // Skip the blank loading row; rows that replace it are not hovered until the mouse moves.
        const row = table.locator("tbody").getByRole("row").filter({ hasText: /\S/ }).first();
        await row.hover();
        await expect(row).toHaveCSS(
          "background-color", theme === "light" ? "rgb(244, 245, 243)" : "rgb(32, 37, 29)",
        );

        if (path === "/configs") {
          const tab = page.getByRole("tab", { name: "Backup", exact: true });
          await tab.click();
          await expect(tab).toHaveAttribute("aria-selected","true");
          await expect(tab).toHaveCSS("font-weight","700");
        } else if (nextTab) {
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
