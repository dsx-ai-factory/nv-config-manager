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
import { mockServerCatalogAndUser } from "./shared/apiMocks";

test("tooltips describe focused controls and dismiss without moving focus", async ({ page }) => {
  await page.goto("/dhcp");
  const trigger = page.getByRole("button", { name: "About config sync age", exact: true });
  await trigger.focus();
  const tooltip = page.getByRole("tooltip");
  await expect(tooltip).toContainText("An old config likely means there is an issue");
  await expect(trigger).toHaveAttribute("aria-describedby", (await tooltip.getAttribute("id"))!);
  await page.keyboard.press("Escape");
  await expect(tooltip).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await page.getByRole("searchbox", { name: "Filter displayed DHCP data" }).focus();
  await trigger.hover();
  await expect(tooltip).toBeVisible();
  await page.mouse.move(0, 0, { steps: 8 });
  await expect(tooltip).toHaveCount(0);
});

test("a denied launcher action stays focusable with a tooltip inside its popover", async ({ page }) => {
  await mockServerCatalogAndUser(page, ["reader"]);
  await page.goto("/");
  const trigger = page.getByRole("button", { name: "New workflow", exact: true });
  await trigger.press("Enter");
  const popover = page.getByRole("dialog");
  const denied = popover.locator('button[aria-disabled="true"]').first();
  await expect(denied).toHaveJSProperty("disabled", false);
  await denied.focus();
  await expect(denied).toBeFocused();
  await expect(page.getByRole("tooltip")).toContainText("Required execute roles:");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await expect(popover).toBeVisible();
  await expect(denied).toBeFocused();
  const url = page.url();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(url);
  await expect(popover).toBeVisible();
  await expect(denied).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(popover).toBeHidden();
  await expect(trigger).toBeFocused();
});

test("a busy DHCP dialog traps focus and refuses dismissal without repeating the request", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  let deletes = 0;
  await page.route("**/lease/10.0.0.10", async (route) => {
    expect(route.request().method()).toBe("DELETE");
    deletes++;
    await gate;
    await route.fulfill({ status: 500, json: { detail: "Test clear failure" } });
  });
  try {
    await page.goto("/dhcp");
    await page.getByRole("button", { name: "Clear lease 10.0.0.10", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Clear DHCP lease?", exact: true });
    await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeFocused();
    for (let step = 0; step < 5; step++) {
      await page.keyboard.press("Tab");
      expect(await dialog.evaluate((element) => element.contains(document.activeElement))).toBe(true);
    }
    await dialog.getByRole("button", { name: "Clear lease", exact: true }).click();
    await expect.poll(() => deletes).toBe(1);
    await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();
    await page.mouse.click(2, 2);
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await expect(dialog).toBeVisible();
    expect(deletes).toBe(1);
    release();
    await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeEnabled();
    await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByRole("button", { name: "Clear lease 10.0.0.10", exact: true })).toBeVisible();
    expect(deletes).toBe(1);
  } finally { release(); }
});

test("the token-expiry dialog keeps its close button hidden and blocks outside dismissal", async ({ page }) => {
  await page.addInitScript(() => {
    const originalFetch = window.fetch;
    window.fetch = async (...args) => {
      // An opaque SSO redirect is surfaced by the existing fetcher as status 0.
      if (String(args[0]).endsWith("/healthcheck")) return Response.error();
      return originalFetch(...args);
    };
  });
  await page.goto("/");
  const dialog = page.getByRole("dialog", { name: "SSO Token Expired", exact: true });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Close", exact: true })).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: "Refresh", exact: true })).toBeFocused();
  await page.mouse.click(2, 2);
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(dialog.getByRole("button", { name: "Refresh", exact: true })).toBeFocused();
});

test("the rows select retains closed typeahead, Escape cancellation and keyboard selection", async ({ page }) => {
  await page.goto("/workflows");
  const trigger = page.getByRole("combobox").filter({ hasText: /Rows$/ });
  await expect(trigger).toHaveText("10 Rows");
  await trigger.focus();
  await page.keyboard.press("5");
  await expect(trigger).toHaveText("50 Rows");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await page.keyboard.press("Space");
  await expect(page.getByRole("listbox")).toBeVisible();
  await expect(page.getByRole("option", { name: "50 Rows", exact: true })).toBeFocused();
  await page.keyboard.press("Home");
  await expect(page.getByRole("option", { name: "10 Rows", exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(trigger).toHaveText("50 Rows");
  await page.keyboard.press("Space");
  await expect(page.getByRole("option", { name: "50 Rows", exact: true })).toBeFocused();
  const lastChoice = await page.getByRole("option").last().innerText();
  await page.keyboard.press("End");
  await expect(page.getByRole("option").last()).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(trigger).toHaveText(lastChoice);
  await expect(trigger).toBeFocused();
});

test("membership selects preserve keyboard changes and do not submit the workflow", async ({ page }) => {
  const posts: string[] = [];
  page.on("request", (request) => { if (request.method() === "POST") posts.push(request.url()); });
  await mockServerCatalogAndUser(page, ["executor"]);
  await page.goto("/workflows/new/ib-pkey-member-add");
  const trigger = page.getByRole("combobox", { name: "Membership Type for row 1", exact: true });
  await page.evaluate(() => document.fonts.ready);
  const labelOverflow = await trigger.evaluate((element) => {
    const label = [...element.childNodes].find((node) => node.nodeType === Node.TEXT_NODE)!;
    const range = document.createRange();
    range.selectNodeContents(label);
    const style = getComputedStyle(element);
    const availableWidth = element.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    return range.getBoundingClientRect().width - availableWidth;
  });
  expect(labelOverflow, "The full membership placeholder must fit beside its chevron").toBeLessThanOrEqual(1);
  await trigger.focus();
  await page.keyboard.press("Space");
  await expect(page.getByRole("listbox")).toBeVisible();
  await expect(page.getByRole("listbox")).toBeFocused();
  await page.keyboard.press("l");
  await expect(page.getByRole("option", { name: "limited", exact: true })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(trigger).toHaveText("limited");
  await expect(trigger).toBeFocused();
  await page.keyboard.press("f");
  await expect(trigger).toHaveText("full");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  expect(posts).toEqual([]);
});
