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

import fs from "node:fs/promises";
import path from "node:path";

import { expect, test, type Locator, type Page } from "@playwright/test";

import { CONFIG_STORE_DEVICES } from "@/mocks/data/configStoreData";

const SCREENSHOT_DIR = path.resolve(
  __dirname,
  "../../../docs/assets/images/pages",
);
const CONFIG_SYNC_TIMESTAMP_METRIC =
  "nv_config_manager_dhcp_cache_last_refresh_timestamp_seconds";
const CAPTURE_TIME = new Date("2026-07-10T18:00:00Z");
const devices = CONFIG_STORE_DEVICES.filter(({ active }) => active).map(
  (device, index) => ({
    ...device,
    latest_update: new Date(
      CAPTURE_TIME.getTime() - index * 3600000,
    ).toISOString(),
  }),
);

test.use({
  locale: "en-US",
  timezoneId: "America/Los_Angeles",
  serviceWorkers: "block",
});

test.beforeEach(async ({ page, baseURL }) => {
  await page.clock.setFixedTime(CAPTURE_TIME);
  await page.addInitScript(() => {
    window.BYPASS_MSW = true;
  });
  await page.route("**/api/config", (route) =>
    route.fulfill({
      json: {
        configStoreApiUrl: baseURL,
        dhcpUrl: baseURL,
        dcimUrl: "https://nautobot.example.com",
        dcimProvider: "nautobot",
        dcimDisplayName: "Nautobot",
        renderServiceUrl: baseURL,
        workflowApiUrl: baseURL,
        ztpUrl: baseURL,
        temporalUiUrl: "https://temporal.example.com",
        grafanaUrl: "https://grafana.example.com",
      },
    }),
  );
  await page.route("**/healthcheck", (route) =>
    route.fulfill({ json: { status: "ok" } }),
  );
  await page.route("**/whoami", (route) =>
    route.fulfill({ json: { user: "demo", roles: ["all"] } }),
  );
  await page.route("**/v1/workflow/metadata?include=form", (route) =>
    route.fulfill({ json: { workflows: [] } }),
  );
  await page.route("**/v1/admin/devices/search?*", (route) =>
    route.fulfill({ json: devices }),
  );
});

type PageScreenshot = {
  route: string;
  title: string;
  image: string;
  fn: (content: Locator) => Promise<void>;
  setup?: (page: Page) => Promise<void>;
  viewport?: { width: number; height: number };
};

const examples: PageScreenshot[] = [
  {
    route: "/",
    title: "Explore Config Manager",
    image: "explore.png",
    fn: prepareExplorePage,
  },
  {
    route: "/configs",
    title: "Device configurations",
    image: "configs.png",
    fn: prepareConfigPage,
  },
  {
    route: "/dhcp",
    title: "DHCP lease activity",
    image: "lease-dashboard.png",
    fn: prepareDhcpPage,
    setup: setupDhcpMocks,
    viewport: { width: 1440, height: 1000 },
  },
];

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} pages`, () => {
    test.use({ colorScheme: theme });
    test.beforeEach(async ({ page }) => {
      await page.addInitScript(
        (value) => localStorage.setItem("theme", value),
        theme,
      );
      await fs.mkdir(path.join(SCREENSHOT_DIR, theme), { recursive: true });
    });

    for (const example of examples) {
      test(`captures ${example.title} page`, async ({ page }) => {
        if (example.viewport) await page.setViewportSize(example.viewport);
        if (example.setup) await example.setup(page);
        await page.goto(example.route);
        await expect(page.locator("html")).toHaveClass(
          new RegExp(`nv-${theme}`),
        );
        const content = page.getByRole("main");
        await expect(
          content.getByRole("heading", { name: example.title, exact: true }),
        ).toBeVisible();
        await example.fn(content);
        await expect(
          page.getByRole("banner").locator('a[aria-current="page"]'),
        ).toHaveAttribute("href", example.route);
        await page.evaluate(() => document.fonts.ready);
        await page.addStyleTag({
          content: "nextjs-portal { display: none !important; }",
        });

        await page.evaluate(() => window.scrollTo(0, 0));
        const contentBox = await content.boundingBox();
        if (!contentBox)
          throw new Error("Page content is unavailable for capture.");
        await page.screenshot({
          animations: "disabled",
          fullPage: true,
          // Include navigation and all content, stopping before the footer.
          clip: {
            x: 0,
            y: 0,
            width: page.viewportSize()!.width,
            height: Math.ceil(contentBox.y + contentBox.height),
          },
          path: path.join(SCREENSHOT_DIR, theme, example.image),
        });
      });
    }
  });
}

async function prepareExplorePage(content: Locator): Promise<void> {
  await expect(
    content.getByRole("heading", { name: "Developer Resources", exact: true }),
  ).toBeVisible();
  await expect(
    content.getByRole("link", { name: /Grafana Dashboard/ }),
  ).toBeVisible();
}

async function prepareConfigPage(content: Locator): Promise<void> {
  await expect(
    content.getByRole("link", { name: "spine-001", exact: true }),
  ).toBeVisible();
  await expect(
    content.getByText(`All Devices (${devices.length})`, { exact: true }),
  ).toBeVisible();
  await expect(
    content.getByRole("tab", { name: "Intended Configs" }),
  ).toHaveAttribute("aria-selected", "true");
}

async function setupDhcpMocks(page: Page): Promise<void> {
  const configSyncTimestamp = CAPTURE_TIME.getTime() / 1000 - 240;
  await page.route("**/metrics", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/plain; version=0.0.4",
      body: `${CONFIG_SYNC_TIMESTAMP_METRIC}{ip_version="4"} ${configSyncTimestamp}\n`,
    });
  });
  await page.route("**/summary*", async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        active_lease_count: 3,
        reservation_count: 18,
        pool_count: 1,
      },
    });
  });
  await page.route("**/lease?*", async (route) => {
    await route.fulfill({
      status: 200,
      json: {
        next_cursor: null,
        leases: [
          {
            ip_address: "10.217.162.42",
            hostname: "SPINE1-GP1-CIN3-PDX01",
            hw_address: "02:05:91:48:df:cf",
            subnet: "10.217.162.0/24",
            state: 0,
            cltt: 1783700000,
            valid_lft: 7200,
            expires_at: "2026-07-10T18:00:00Z",
          },
          {
            ip_address: "10.217.162.51",
            hostname: "LEAF1-GP1-CIN2-PDX01",
            client_id: "00:4d:54:32:34:31:35:58",
            subnet: "10.217.162.0/24",
            state: 0,
            cltt: 1783700300,
            valid_lft: 7200,
            expires_at: "2026-07-10T18:05:00Z",
          },
          {
            ip_address: "10.217.162.52",
            hostname: "LEAF2-GP1-CIN1-PDX01",
            hw_address: "02:05:91:48:df:d0",
            subnet: "10.217.162.0/24",
            state: 0,
            cltt: 1783700600,
            valid_lft: 7200,
            expires_at: "2026-07-10T18:10:00Z",
          },
        ],
      },
    });
  });
}

async function prepareDhcpPage(content: Locator): Promise<void> {
  const dashboard = content.getByTestId("dhcp-dashboard");
  await expect(dashboard.getByText("SPINE1-GP1-CIN3-PDX01")).toBeVisible();
  await expect(dashboard.getByText("4m", { exact: true })).toBeVisible();
  await expect(
    dashboard.getByRole("searchbox", { name: "Filter displayed DHCP data" }),
  ).toBeVisible();
}
