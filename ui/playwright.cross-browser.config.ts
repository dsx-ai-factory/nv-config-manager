/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import { defineConfig, devices } from "@playwright/test";

import baseConfig from "./playwright.config";

export default defineConfig(baseConfig, {
  outputDir: ".cache/foundations-followups/app/test-results",
  reporter: [
    ["html", { outputFolder: ".cache/foundations-followups/app/report", open: "never" }],
    ["list"],
    ["json", { outputFile: ".cache/foundations-followups/app/test-results/results.json" }],
    ["junit", { outputFile: ".cache/foundations-followups/app/test-results/results.xml" }],
  ],
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "firefox", use: { ...devices["Desktop Firefox"] } },
    { name: "webkit", use: { ...devices["Desktop Safari"] } },
  ],
});
