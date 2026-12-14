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
import { test, expect } from "@playwright/test";
import {
  shouldEnableMocks,
  MockGateInputs,
} from "../../src/mocks/shouldEnableMocks";

const baseInputs: MockGateInputs = {
  hasWindow: true,
  bypassWindowFlag: false,
  bypassEnvFlag: undefined,
  nodeEnv: "development",
};

test.describe("shouldEnableMocks", () => {
  test("enables mocks during next dev with no overrides", () => {
    expect(shouldEnableMocks(baseInputs)).toBe(true);
  });

  test("skips mocks during server-side rendering (no window)", () => {
    expect(shouldEnableMocks({ ...baseInputs, hasWindow: false })).toBe(false);
  });

  test("skips mocks outside development", () => {
    expect(shouldEnableMocks({ ...baseInputs, nodeEnv: "production" })).toBe(
      false
    );
    expect(shouldEnableMocks({ ...baseInputs, nodeEnv: "test" })).toBe(false);
    expect(shouldEnableMocks({ ...baseInputs, nodeEnv: undefined })).toBe(
      false
    );
  });

  test("skips mocks when window.BYPASS_MSW is set", () => {
    expect(
      shouldEnableMocks({ ...baseInputs, bypassWindowFlag: true })
    ).toBe(false);
  });

  test("skips mocks when NEXT_PUBLIC_BYPASS_MSW is truthy", () => {
    for (const value of ["true", "1", "yes", "on", "TRUE", " true "]) {
      expect(
        shouldEnableMocks({ ...baseInputs, bypassEnvFlag: value })
      ).toBe(false);
    }
  });

  test("keeps mocks enabled when NEXT_PUBLIC_BYPASS_MSW is falsy or absent", () => {
    for (const value of ["", "false", "0", "no", "off", undefined]) {
      expect(
        shouldEnableMocks({ ...baseInputs, bypassEnvFlag: value })
      ).toBe(true);
    }
  });
});

// Run against next dev: PLAYWRIGHT_TEST_DEV_MSW=true npx playwright test shouldEnableMocks.spec.ts
test("next dev waits for mocks before fetching header and workflow data", async ({
  page,
}) => {
  test.skip(
    process.env.PLAYWRIGHT_TEST_DEV_MSW !== "true",
    "Requires next dev with MSW enabled and the default local API URLs"
  );

  // Requests answered by MSW never reach Playwright's network routes.
  const escapedRequests: string[] = [];
  await page.route("http://localhost:9000/**", async (route) => {
    escapedRequests.push(route.request().url());
    await route.abort();
  });

  await page.goto("/workflows");
  await expect(page.getByRole("table").locator("tbody tr").nth(1)).toBeVisible();
  await page.getByRole("button", { name: "User roles", exact: true }).click();
  await expect(page.getByText("joliao@nvidia.com", { exact: true })).toBeVisible();
  expect(escapedRequests).toEqual([]);
});

test("next dev shows a recovery screen when mock service-worker registration is blocked", async ({
  page,
}) => {
  test.skip(
    process.env.PLAYWRIGHT_TEST_DEV_MSW !== "true",
    "Requires next dev with MSW enabled and the default local API URLs"
  );

  await page.addInitScript(() => {
    if (sessionStorage.getItem("allow-mock-registration")) return;
    ServiceWorkerContainer.prototype.register = async () => {
      throw new DOMException("Service worker registration blocked", "SecurityError");
    };
  });
  const escapedRequests: string[] = [];
  const shellApiRequests: string[] = [];
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("request", (request) => {
    const { pathname } = new URL(request.url());
    if (pathname.startsWith("/api/")) shellApiRequests.push(pathname);
  });
  await page.route("http://localhost:9000/**", async (route) => {
    escapedRequests.push(route.request().url());
    await route.abort();
  });

  await page.goto("/workflows");
  const alert = page.getByRole("alert").filter({ hasText: "Development mocks could not start" });
  await expect(alert).toBeVisible();
  await expect(alert).toContainText("NEXT_PUBLIC_BYPASS_MSW=true");
  await expect(page.getByRole("banner")).toHaveCount(0);
  await expect(page.getByRole("contentinfo")).toHaveCount(0);
  await expect(page.getByRole("table")).toHaveCount(0);
  expect(shellApiRequests).toEqual([]);
  expect(escapedRequests).toEqual([]);
  expect(pageErrors).toEqual([]);

  await page.evaluate(() => sessionStorage.setItem("allow-mock-registration", "true"));
  await alert.getByRole("button", { name: "Reload page" }).click();
  await expect(page.getByRole("table").locator("tbody tr").nth(1)).toBeVisible();
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("contentinfo")).toBeVisible();
  await expect(alert).toHaveCount(0);
  expect(escapedRequests).toEqual([]);
  expect(pageErrors).toEqual([]);
});
