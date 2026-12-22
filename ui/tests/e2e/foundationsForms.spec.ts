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
import { mockServerCatalogAndUser, SERVER_WORKFLOW_FORMS } from "./shared/apiMocks";
import type { WorkflowFormResponse } from "@/types/workflow-catalog.types";

for (const theme of ["light", "dark"] as const) {
test(`keeps labelled native variant radios keyboard-selectable in ${theme} mode without submitting`, async ({ page }) => {
  await page.addInitScript((value) => localStorage.setItem("theme", value), theme);
  const posts: string[] = [];
  page.on("request", (request) => { if (request.method() === "POST") posts.push(request.url()); });
  await mockServerCatalogAndUser(page, ["executor"]);
  await page.goto("/workflows/new/ib-pkey-member-add");
  await expect(page.locator("html")).toHaveClass(new RegExp(`nv-${theme}`));
  const group = page.getByRole("radiogroup", { name: "Input method", exact: true });
  const radios = group.getByRole("radio");
  await expect(radios).toHaveCount(2);
  await expect(radios.first()).toHaveAttribute("type", "radio");
  expect(await radios.first().evaluate((element) => element.tagName)).toBe("INPUT");
  await radios.first().focus();
  await expect(radios.first()).toBeChecked();
  await page.keyboard.down("ArrowRight");
  try {
    await expect(radios.nth(1)).toBeFocused();
    await expect(radios.nth(1)).toBeChecked();
  } finally {
    await page.keyboard.up("ArrowRight");
  }
  await expect(page.getByLabel("GUID 1", { exact: true })).toBeVisible();
  await page.keyboard.down("ArrowRight");
  try {
    await expect(radios.first()).toBeFocused();
    await expect(radios.first()).toBeChecked();
  } finally {
    await page.keyboard.up("ArrowRight");
  }
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("Device 1", { exact: true })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(radios.first()).toBeFocused();
  await page.keyboard.press("Space");
  await page.keyboard.press("Enter");
  await expect(radios.first()).toBeChecked();
  expect(posts).toEqual([]);
  await page.getByText("By GUIDs", { exact: true }).click();
  await expect(radios.nth(1)).toBeChecked();
});
}

test("keeps checkbox Space activation and Enter suppression", async ({ page }) => {
  const posts: string[] = [];
  page.on("request", (request) => { if (request.method() === "POST") posts.push(request.url()); });
  await mockServerCatalogAndUser(page, ["reader", "executor"]);
  await page.goto("/workflows/new/deploy");
  const checkbox = page.getByRole("checkbox", { name: "Use commit-confirm", exact: true });
  await expect(checkbox).toBeChecked();
  await checkbox.focus();
  await page.keyboard.press("Space");
  await expect(checkbox).not.toBeChecked();
  await page.keyboard.press("Enter");
  await expect(checkbox).not.toBeChecked();
  await expect(page.getByText("Site is required", { exact: true })).toHaveCount(0);
  expect(posts).toEqual([]);
  await page.getByText("Use commit-confirm", { exact: true }).click();
  await expect(checkbox).toBeChecked();
});

test("device status supports closed typeahead and keyboard activation", async ({ page }) => {
  await page.goto("/configs");
  const control = page.getByRole("combobox", { name: "Device status" });
  await control.focus();
  await page.keyboard.type("all");
  await expect(control).toHaveText("All devices");
  const retired = page.getByRole("link", { name: "decomm-001" });
  await expect(retired).toBeVisible();
  await page.keyboard.press("Space");
  await expect(page.getByRole("option", { name: "All devices" })).toBeFocused();
  await page.keyboard.press("Home");
  await expect(page.getByRole("option", { name: "Active devices" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(control).toHaveText("Active devices");
  await expect(page.getByRole("link", { name: "spine-001" })).toBeVisible();
  await expect(retired).toHaveCount(0);
});

test("renders a server-described multiline field with native edits, labels and resizing", async ({ page }) => {
  await mockServerCatalogAndUser(page, ["reader", "executor"]);
  const form = structuredClone(SERVER_WORKFLOW_FORMS.BackupWorkflow) as WorkflowFormResponse;
  form.schema.properties = {
    ...(form.schema.properties as Record<string, unknown>),
    notes: { type: "string", title: "Notes", default: "first\nsecond" },
  };
  form.ui_schema.notes = { "ui:widget": "textarea", "ui:options": { rows: 4 }, "ui:help": "Additional context." };
  delete form.ui_schema["ui:order"];
  await page.route("**/v1/workflow/backup/form", (route) => route.fulfill({ json: form }));
  await page.goto("/workflows/new/backup");
  const notes = page.getByRole("textbox", { name: "Notes", exact: true });
  await expect(notes).toHaveValue("first\nsecond");
  await expect(notes).toHaveAttribute("rows", "4");
  expect(await notes.evaluate((element) => element.tagName)).toBe("TEXTAREA");
  expect(await notes.evaluate((element) => getComputedStyle(element).resize)).toBe("vertical");
  await page.getByText("Notes", { exact: true }).click();
  await expect(notes).toBeFocused();
  await notes.fill("updated\ncontext");
  await expect(notes).toHaveValue("updated\ncontext");
  await notes.fill("");
  await expect(notes).toHaveValue("");
});
