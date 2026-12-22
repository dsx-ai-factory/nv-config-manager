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

test("Explore shows the three destinations and configured services", async ({ page }) => {
  await page.goto("/");
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1 })).toHaveText("Explore Config Manager");
  await expect(main.getByRole("heading", { level: 2 })).toHaveText([
    "Workflows",
    "Configurations",
    "DHCP",
    "External services",
    "Developer resources",
  ]);
  const service = main.getByRole("link", { name: /Nautobot/ });
  await expect(service).toHaveAttribute("href", "https://nautobot.example.com");
  await expect(service.getByText("Network source of truth")).toBeVisible();
  await expect(main.getByRole("link", { name: /Grafana|Temporal UI/ })).toHaveCount(0);
  await expect(page.getByTestId("dhcp-dashboard")).toHaveCount(0);

  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await expect(nav.getByRole("link", { name: "Explore" })).toHaveAttribute("aria-current", "page");
  await expect(nav.getByRole("link", { name: "Workflows" })).toHaveText("Workflows");
  await nav.getByRole("button", { name: "Resources" }).click();
  await expect(nav.getByRole("heading")).toHaveText(["API documentation", "Infrastructure"]);
  await expect(nav.getByRole("link", { name: "Nautobot" })).toHaveAttribute(
    "href",
    "https://nautobot.example.com",
  );

  const apis = ["Workflow API", "Config Store API", "Render Service API", "ZTP API", "DHCP API"];
  for (const [index, name] of apis.entries()) {
    for (const container of [main, nav]) {
      const link = container.getByRole("link", { name: `${name} (opens in a new tab)`, exact: true });
      await expect(link).toHaveClass(/nv-anchor--kind-standalone/);
      await expect(link).toHaveAttribute("href", `http://localhost:${9000 + index}/docs`);
      await expect(link).toHaveAttribute("target", "_blank");
      await expect(link).toHaveAttribute("rel", "noopener noreferrer");
      await expect(link.locator(".lucide-code-xml")).toHaveCount(container === main ? 1 : 0);
      await expect(link.locator(".nv-icon-open-external")).toBeVisible();
    }
  }
});

for (const [theme, hoverColor] of [
  ["light", "rgb(233, 245, 210)"],
  ["dark", "rgba(118, 185, 0, 0.16)"],
]) {
  test(`Explore and Resources use a green hover highlight in ${theme} mode`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
    await page.goto("/");
    const main = page.getByRole("main");
    const nav = page.getByRole("navigation", { name: "Main navigation" });
    await main.getByRole("link", { name: /Inspect DHCP/ }).focus();
    for (const [container, name] of [[main, "Nautobot"], [main, "Workflow API"], [nav, "Workflow API"]] as const) {
      if (container === nav) await nav.getByRole("button", { name: "Resources" }).press("Enter");
      const link = container.getByRole("link", { name });
      await expect(link).toBeVisible();
      await page.keyboard.press("Tab");
      await expect(link).toBeFocused();
      await expect(link).toHaveCSS("outline-style", "solid");
      await expect(link).not.toHaveCSS("background-color", hoverColor);
      await link.hover();
      await expect(link).toHaveCSS("background-color", hoverColor);
      await expect(link).toHaveCSS("text-decoration-line", "none");
      await expect(link.getByText(name, { exact: true })).toHaveCSS("text-decoration-line", "none");
    }
  });
}

test("Explore and the Resources menu share loading and configuration error messages", async ({ page }) => {
  let releaseConfig!: () => void;
  const gate = new Promise<void>((resolve) => { releaseConfig = resolve; });
  await page.route("**/api/config", async (route) => {
    await gate;
    await route.fulfill({ status: 503, json: { message: "Service unavailable" } });
  });

  await page.goto("/");
  const main = page.getByRole("main");
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  const toggle = nav.getByRole("button", { name: "Resources" });
  await toggle.click();
  await expect(main.getByRole("status")).toHaveText("Loading resources…");
  await expect(nav.getByRole("status")).toHaveText("Loading resources…");

  releaseConfig();
  await expect(main.getByRole("status")).toHaveText("Could not load resources.");
  await expect(nav.getByRole("status")).toHaveText("Could not load resources.");
  await expect(main.getByRole("link")).toHaveCount(3);
  await toggle.click();
  await toggle.click();
  await expect(nav.getByRole("status")).toBeVisible();
  await expect(nav.getByRole("status")).toHaveText("Could not load resources.");
});

test("Resources follows the configured DCIM provider and monitoring URLs", async ({ page }) => {
  await page.route("**/api/config", (route) =>
    route.fulfill({
      json: {
        workflowApiUrl: "http://localhost:9000/",
        configStoreApiUrl: "http://localhost:9001",
        renderServiceUrl: "http://localhost:9002",
        ztpUrl: "http://localhost:9003",
        dhcpUrl: "http://localhost:9004",
        dcimDisplayName: "NetBox",
        dcimUrl: "https://netbox.example.com",
        grafanaUrl: "https://grafana.example.com/d/overview",
        temporalUiUrl: "https://temporal.example.com",
      },
    }),
  );
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  const toggle = nav.getByRole("button", { name: "Resources" });
  await toggle.click();
  await expect(nav.getByRole("heading")).toHaveText([
    "API documentation",
    "Monitoring",
    "Infrastructure",
  ]);
  for (const container of [page.getByRole("main"), nav]) {
    await expect(container.getByRole("link", { name: /NetBox/ })).toHaveAttribute(
      "href",
      "https://netbox.example.com",
    );
    await expect(container.getByRole("link", { name: /Grafana/ })).toHaveAttribute(
      "href",
      "https://grafana.example.com/d/overview",
    );
    await expect(container.getByRole("link", { name: /Temporal UI/ })).toHaveAttribute(
      "href",
      "https://temporal.example.com",
    );
    await expect(container.getByRole("link", { name: "Workflow API" })).toHaveAttribute(
      "href",
      "http://localhost:9000/docs",
    );
  }
  await page.getByRole("heading", { level: 1 }).click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});

test("Explore cards have one keyboard stop per destination", async ({ page }) => {
  await page.goto("/");
  const main = page.getByRole("main");
  await main.getByRole("link", { name: /View Workflows/ }).focus();
  for (const name of [/Browse Configurations/, /Inspect DHCP/]) {
    await page.keyboard.press("Tab");
    const card = main.getByRole("link", { name });
    await expect(card).toBeFocused();
    await expect(card).toHaveCSS("outline-style", "solid");
  }
  await page.keyboard.press("Enter");
  await page.waitForURL("**/dhcp");
});

for (const [action, path, title] of [
  ["View Workflows", "/workflows", "Workflows"],
  ["Browse Configurations", "/configs", "Configurations"],
  ["Inspect DHCP", "/dhcp", "DHCP"],
]) {
  test(`Explore opens ${title} and keeps Resources available`, async ({ page }) => {
    await page.goto("/");
    await page.getByText(action, { exact: true }).click();
    await page.waitForURL(`**${path}`);
    const nav = page.getByRole("navigation", { name: "Main navigation" });
    await expect(nav.getByRole("link", { name: title })).toHaveAttribute("aria-current", "page");
    await nav.getByRole("button", { name: "Resources" }).click();
    await expect(nav.getByRole("link", { name: "Workflow API" })).toBeVisible();
    if (path === "/dhcp") {
      await expect(
        page.getByRole("heading", { name: "DHCP lease activity", level: 1 }),
      ).toBeVisible();
    }
  });
}

for (const [layout, width] of [["desktop", 1440], ["mobile", 390]] as const) {
  test(`Resources restores focus after opening a new tab on ${layout}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.context().route("http://localhost:9000/docs", (route) =>
      route.fulfill({ contentType: "text/html", body: "<title>Workflow API</title>" }),
    );
    await page.goto("/");
    const nav = page.getByRole("navigation", { name: "Main navigation" });
    const menu = nav.getByRole("button", { name: "Toggle navigation" });
    const resources = nav.getByRole("button", { name: "Resources" });
    if (layout === "mobile") await menu.press("Enter");
    await resources.press("Enter");

    const [tab] = await Promise.all([
      page.context().waitForEvent("page"),
      nav.getByRole("link", { name: "Workflow API" }).press("Enter"),
    ]);
    await expect(tab).toHaveURL("http://localhost:9000/docs");
    await tab.close();
    await page.bringToFront();

    const trigger = layout === "mobile" ? menu : resources;
    await expect(trigger).toHaveAttribute("aria-expanded", "false");
    await expect(trigger).toBeFocused();
  });
}

test("resizing moves focus from a resource link to the visible navigation button", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  const menu = nav.getByRole("button", { name: "Toggle navigation" });
  const resources = nav.getByRole("button", { name: "Resources" });
  const link = nav.getByRole("link", { name: "Workflow API" });

  await menu.press("Enter");
  await resources.press("Enter");
  await link.focus();
  await page.setViewportSize({ width: 1024, height: 800 });
  await expect(resources).toHaveAttribute("aria-expanded", "false");
  await expect(resources).toBeFocused();

  await resources.press("Enter");
  await link.focus();
  await page.setViewportSize({ width: 390, height: 800 });
  await expect(menu).toHaveAttribute("aria-expanded", "false");
  await expect(menu).toBeFocused();
});

test("resizing moves focus only when a navigation control disappears", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  const menu = nav.getByRole("button", { name: "Toggle navigation" });
  await menu.focus();
  await page.setViewportSize({ width: 1024, height: 800 });
  await expect(nav.getByRole("button", { name: "Resources" })).toBeFocused();

  const workflows = nav.getByRole("link", { name: "Workflows" });
  await workflows.focus();
  await page.setViewportSize({ width: 390, height: 800 });
  await expect(menu).toBeFocused();

  await menu.press("Enter");
  await workflows.focus();
  await page.setViewportSize({ width: 1024, height: 800 });
  await expect(workflows).toBeFocused();
});

test("leaving Resources by Tab or outside click does not return focus to the trigger", async ({ page }) => {
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  const resources = nav.getByRole("button", { name: "Resources" });
  await resources.press("Enter");
  await nav.getByRole("link", { name: "Nautobot" }).press("Tab");
  await expect(resources).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByRole("button", { name: "New workflow", exact: true })).toBeFocused();

  await resources.press("Enter");
  await nav.getByRole("link", { name: "Workflow API" }).focus();
  await page.getByRole("heading", { level: 1 }).click();
  await expect(resources).toHaveAttribute("aria-expanded", "false");
  await expect(resources).not.toBeFocused();
});

test("mobile navigation closes nested Resources first and restores keyboard focus", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 640 });
  await page.goto("/");
  const toggle = page.getByRole("button", { name: "Toggle navigation" });
  const resources = page.getByRole("button", { name: "Resources" });
  await expect(resources).toBeHidden();
  await toggle.click();
  await resources.press("Enter");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("banner").getByRole("link", { name: "Workflow API" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(resources).toBeFocused();
  await expect(resources).toHaveAttribute("aria-expanded", "false");
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await expect(resources).toBeHidden();
  await toggle.click();
  await page.getByRole("banner").getByRole("link", { name: "Configurations" }).click();
  await page.waitForURL("**/configs");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});
