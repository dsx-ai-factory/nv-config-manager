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
import { FORBIDDEN_WORKFLOW_ID } from "@/mocks/data";
import { createGenericWorkflow } from "@/mocks/data/workflows/genericWorkflow";
import { CONFIG_DIFF_WORKFLOW } from "@/mocks/data/workflows/configDiffWorkflow";
import { DEPLOY_PENDING_APPROVAL_WORKFLOW } from "../shared/deployPendingApprovalFixture";
import type { WorkflowStage } from "@/types/data-table.types";

const createWorkflowWithStage = ({
  id,
  retryable,
  stageName,
  stageState,
  status,
}: {
  id: string;
  retryable: boolean;
  stageName: string;
  stageState: "FAILED" | "PENDING_APPROVAL";
  status: string;
}) => {
  const workflow = createGenericWorkflow(id);
  workflow.workflow_type = "DeployWorkflow";
  workflow.status = status;
  workflow.pending_approval = stageState === "PENDING_APPROVAL";
  workflow.search_attributes = {
    ExecuteRoles: ["all"],
    ReadRoles: ["all"],
    User: ["joliao"],
  };
  workflow.stages = [
    {
      name: stageName,
      description: `${stageName} description`,
      requires_approval: stageState === "PENDING_APPROVAL",
      state: stageState,
      output: { display: `${stageName} output` },
      depends_on: [],
      approvers: [],
      rejecters: [],
      approval_threshold: stageState === "PENDING_APPROVAL" ? 1 : 0,
      state_history: [
        {
          state: "IN_PROGRESS",
          time: "2025-07-03T22:12:19.012499+00:00",
        },
        {
          state: stageState,
          time: "2025-07-03T22:12:22.864934+00:00",
        },
      ],
      retryable,
      retry_count: 0,
      traceback: stageState === "FAILED" ? "failed stage" : null,
      execution_time: null,
    },
  ];
  return workflow;
};

type StageState = "NOT_STARTED" | "PENDING_APPROVAL" | "COMPLETE";

const createApprovalStage = (name: string, state: StageState): WorkflowStage => ({
  name,
  description: `${name} description`,
  requires_approval: true,
  state,
  output: { display: `${name} output` },
  depends_on: [],
  approvers: [],
  rejecters: [],
  approval_threshold: 1,
  state_history: [
    {
      state: "IN_PROGRESS",
      time: "2025-07-03T22:12:19.012499+00:00",
    },
  ],
  retryable: false,
  retry_count: 0,
  traceback: null,
  execution_time: null,
});

const createTwoApprovalWorkflow = (id: string, firstApproved: boolean) => {
  const workflow = createGenericWorkflow(id);
  workflow.workflow_type = "DeployWorkflow";
  workflow.status = "RUNNING";
  workflow.pending_approval = true;
  workflow.search_attributes = {
    ExecuteRoles: ["all"],
    ReadRoles: ["all"],
    User: ["joliao"],
  };
  workflow.stages = [
    createApprovalStage("review", firstApproved ? "COMPLETE" : "PENDING_APPROVAL"),
    createApprovalStage("cabling", firstApproved ? "PENDING_APPROVAL" : "NOT_STARTED"),
  ];
  return workflow;
};

test.describe("Workflow Detail Page", () => {
  test("renders the completed Configuration Diff fixture with read-only stage output", async ({ page }) => {
    const mutations: string[] = [];
    const copied: string[] = [];
    await page.exposeFunction("__recordWorkflowDiff", (value: string) => { copied.push(value); });
    await page.addInitScript(() => {
      if (!localStorage.getItem("theme")) localStorage.setItem("theme", "light");
      Object.defineProperty(navigator, "clipboard", {
        configurable: true,
        value: {
          writeText: (value: string) => (window as unknown as {
            __recordWorkflowDiff: (text: string) => Promise<void>;
          }).__recordWorkflowDiff(value),
        },
      });
    });
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (request.method() !== "GET" && path.startsWith(`/v1/workflow/${CONFIG_DIFF_WORKFLOW.id}`)) {
        mutations.push(`${request.method()} ${path}`);
      }
    });
    await page.goto(`/workflows/${CONFIG_DIFF_WORKFLOW.id}`);

    const summary = page.getByRole("group", { name: "Workflow stages", exact: true });
    const details = page.getByRole("group", { name: "Stage details", exact: true });
    await expect(page.getByRole("heading", { name: "ConfigDiffWorkflow", exact: true, level: 2 })).toBeVisible();
    await expect(summary.getByText("COMPLETED", { exact: true })).toBeVisible();
    await expect(summary.getByRole("term").filter({ hasText: /^Device$/ })).toBeVisible();
    await expect(summary.getByRole("definition").filter({ hasText: "LEAF2-GP1-CIN2-PDX01" })).toBeVisible();
    await expect(summary.getByRole("button", { name: "Terminate", exact: true })).toBeDisabled();
    await expect(summary.getByRole("button", { name: /^Select / })).toHaveCount(3);

    const getDevice = summary.getByRole("button", { name: "Select Get the device data if not provided already.", exact: true });
    const loadIntended = summary.getByRole("button", { name: "Select Load the latest intended configuration from the Config Store.", exact: true });
    const compare = summary.getByRole("button", { name: "Select Compare the intended configuration against the live device.", exact: true });
    await expect(getDevice).toBeVisible();
    await expect(loadIntended).toBeVisible();
    await compare.click();
    await expect(compare).toHaveAttribute("aria-pressed", "true");
    const output = details.getByRole("region", { name: "Output", exact: true });
    await expect(output.getByText("Configuration Diff", { exact: true })).toBeVisible();
    const diff = output.locator("pre");
    await expect(diff).toContainText("@@");
    await expect(diff).toContainText("-        description: Temporary uplink");
    await expect(diff).toContainText("+        description: Uplink to SPINE1-GP1-CIN2-PDX01");
    await expect(diff).toContainText("-            198.51.100.0/31");
    await expect(diff).toContainText("+            198.51.100.2/31");
    await expect(diff).toContainText("+          mtu: 9216");

    // Prism consumes styled selector classes, so identify actual diff tokens by text.
    const deleted = diff.locator(".token").filter({ hasText: /^\s*-?\s*description: Temporary uplink\s*$/ }).first();
    const inserted = diff.locator(".token").filter({ hasText: /^\s*\+?\s*description: Uplink to SPINE1-GP1-CIN2-PDX01\s*$/ }).first();
    const context = diff.locator(".token").filter({ hasText: /^\s*swp1:\s*$/ }).first();
    const lineNumbers = diff.locator(".linenumber");
    for (const token of [deleted, inserted, context]) await expect(token).toBeVisible();
    await expect(lineNumbers.first()).toBeVisible();
    await expect(lineNumbers.first()).toHaveText("1");
    await expect(lineNumbers.nth(1)).toHaveText("2");
    const colors = () => Promise.all([deleted, inserted, context].map((token) => token.evaluate((element) => getComputedStyle(element).color)));
    await expect(page.locator("html")).toHaveClass(/nv-light/);
    const lightColors = await colors();
    expect(new Set(lightColors).size).toBe(3);

    await page.getByRole("button", { name: "Toggle theme", exact: true }).click();
    await expect(page.locator("html")).toHaveClass(/nv-dark/);
    await expect.poll(() => deleted.evaluate((element) => getComputedStyle(element).color)).not.toBe(lightColors[0]);
    await expect.poll(() => inserted.evaluate((element) => getComputedStyle(element).color)).not.toBe(lightColors[1]);
    const darkColors = await colors();
    expect(new Set(darkColors).size).toBe(3);
    await expect(lineNumbers.first()).toBeVisible();
    await page.reload();
    await compare.click();
    await expect(page.locator("html")).toHaveClass(/nv-dark/);
    await expect.poll(colors).toEqual(darkColors);
    expect(await page.evaluate(() => localStorage.getItem("theme"))).toBe("dark");
    await expect(lineNumbers.first()).toBeVisible();
    const copy = output.getByRole("button", { name: "Copy configuration", exact: true });
    await expect(copy).toHaveText("Copy");
    await copy.click();
    await expect.poll(() => copied).toEqual([(CONFIG_DIFF_WORKFLOW.result as { diff: string }).diff]);
    await expect(output.getByRole("button", { name: "Copied configuration", exact: true })).toHaveText("Copied");

    await expect(page.getByRole("button", { name: /^(Approve|Reject|Retry|Terminate)$/ }).and(page.locator(":enabled"))).toHaveCount(0);
    await loadIntended.click();
    await expect(loadIntended).toHaveAttribute("aria-pressed", "true");
    const configLink = output.getByRole("link", { name: "7ff67cec-4009-44d8-8f28-25e8a26764ec/startup.yaml", exact: true });
    await expect(configLink).toHaveAttribute(
      "href", "https://config-manager.example.com/device/7ff67cec-4009-44d8-8f28-25e8a26764ec/startup.yaml?file_type=intended",
    );
    await expect(configLink).toHaveCSS("text-decoration-line", "underline");
    await expect(configLink).toHaveCSS("text-decoration-style", "dotted");
    await configLink.hover();
    await expect(configLink).toHaveCSS("text-decoration-style", "solid");
    await loadIntended.hover();
    await expect(configLink).toHaveCSS("text-decoration-style", "dotted");
    await expect(output.locator("pre")).toHaveCount(0);
    await compare.click();
    await expect(diff).toContainText("+          mtu: 9216");
    await details.getByRole("button", { name: "Input Parameters", exact: true }).click();
    await expect(details.getByRole("region", { name: "Input Parameters", exact: true }).locator("pre")).toContainText('"device_id": "7ff67cec-4009-44d8-8f28-25e8a26764ec"');
    expect(mutations).toEqual([]);
  });

  test("renders the shared running Deploy fixture", async ({ page }) => {
    await page.goto(`/workflows/${DEPLOY_PENDING_APPROVAL_WORKFLOW.id}`);

    await expect(
      page.getByRole("heading", { name: "Workflow details" })
    ).toBeVisible();
    await expect(page.getByText("RUNNING", { exact: true })).toBeVisible();
    await expect(page.getByRole("term").filter({ hasText: /^Device$/ })).toBeVisible();
    await expect(page.getByRole("definition").filter({ hasText: "mock_device" })).toBeVisible();

    await page
      .getByRole("button", {
        name: "Select Retrieve the configuration diff.",
      })
      .click();

    await expect(
      page
        .getByRole("heading", {
          name: "Retrieve the configuration diff.",
          exact: true,
        })
        .last()
    ).toBeVisible();
    await expect(
      page.getByText("PENDING_APPROVAL", { exact: true }).last()
    ).toBeVisible();
    const approve = page.getByRole("button", { name: "Approve", exact: true });
    await expect(approve).toBeVisible();
    await expect(approve).toHaveCSS("color", "rgb(17, 24, 17)");
    await expect(approve).toHaveCSS("background-color", "rgb(141, 198, 63)");
    await expect(page.getByRole("button", { name: "Reject" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Terminate" })).toBeEnabled();
  });

  test("Test workflow detail page loads correctly", async ({ page }) => {
    await page.goto("/workflows/some-workflow-id");

    // Check for the main heading
    await expect(
      page.getByRole("heading", { name: "Workflow details" })
    ).toBeVisible();

    // Check for the Stages section by text content
    await expect(page.getByText("Stages")).toBeVisible();

    // Check for the stage details in the table using role
    const stageCell = page.getByRole("cell", {
      name: /Get the list of devices to validate for this site/,
    });
    await expect(stageCell).toBeVisible();

    // Check for the stage status badge within the cell
    await expect(
      stageCell.getByText("COMPLETE", { exact: true })
    ).toBeVisible();
  });

  test("displays stage details correctly", async ({ page }) => {
    await page.goto("/workflows/some-workflow-id");

    // Check the stage table structure
    const stageTable = page.getByRole("table");
    await expect(stageTable).toBeVisible();

    // Verify stage description in table cell
    const stageCell = page.getByRole("cell", {
      name: /Get the list of devices to validate for this site/,
    });
    await expect(stageCell).toBeVisible();

    // Verify stage status within the cell
    const statusBadge = stageCell.getByText("COMPLETE", { exact: true });
    await expect(statusBadge).toBeVisible();
  });

  test("displays forbidden error page when accessing unauthorized workflow", async ({
    page,
  }) => {
    await page.goto(`/workflows/${FORBIDDEN_WORKFLOW_ID}`);

    // The error title is the page heading inside the shared page frame
    await expect(
      page.getByRole("heading", { name: "Access Denied", level: 1 })
    ).toBeVisible();

    // Check for alert section with error content
    const alert = page.getByRole("alert").filter({
      has: page.getByText(
        "You do not have permission to access this resource."
      ),
    });
    await expect(alert).toBeVisible();

    // Check alert contents
    await expect(
      alert.getByRole("heading", { name: "Access Denied", level: 5 })
    ).toBeVisible();
    await expect(
      alert.getByText("You do not have permission to access this resource.")
    ).toBeVisible();

    // Check for action buttons
    const tryAgainButton = page.getByRole("button", { name: "Try Again" });
    await expect(tryAgainButton).toBeVisible();
    await expect(tryAgainButton).toHaveClass(/nv-button--kind-primary/);
    await expect(tryAgainButton).toHaveClass(/nv-button--color-brand/);

    // Check for workflows link
    const workflowsLink = page.getByRole("link", { name: "Go to Workflows" });
    await expect(workflowsLink).toBeVisible();
    await expect(workflowsLink).toHaveAttribute("href", "/workflows");

    // Click try again and verify we're still on error page (since it's forbidden)
    await tryAgainButton.click();
    await expect(
      page.getByRole("heading", { name: "Access Denied", level: 1 })
    ).toBeVisible();
  });

  test("shows pending approval stage actions", async ({ page }) => {
    const workflowId = "pending-approval-workflow";
    const stageName = "review_config";
    let approveCalled = false;
    const workflow = createWorkflowWithStage({
      id: workflowId,
      retryable: false,
      stageName,
      stageState: "PENDING_APPROVAL",
      status: "RUNNING",
    });

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      await route.fulfill({ status: 200, json: workflow });
    });
    await page.route(
      `**/v1/workflow/${workflowId}/approve/${stageName}`,
      async (route) => {
        approveCalled = true;
        await route.fulfill({
          status: 200,
          json: {
            id: workflowId,
            href: `https://url-to-temporal.com/namespaces/default/workflows/${workflowId}`,
          },
        });
      }
    );

    await page.goto(`/workflows/${workflowId}`);

    await expect(
      page.getByRole("heading", {
        name: `${stageName} description`,
        exact: true,
      }).last()
    ).toBeVisible();
    for (const label of ["Read Roles", "Execute Roles"]) {
      const pair = page.getByRole("term").filter({ hasText: label }).locator("..");
      await expect(pair.getByRole("definition")).toHaveText("all");
    }

    await page.getByRole("button", { name: "Approve" }).first().click();
    await expect.poll(() => approveCalled).toBe(true);
  });

  test("disables review buttons after reviewing and re-enables them for the next approval stage", async ({
    page,
  }) => {
    const workflowId = "two-approval-workflow";
    let firstApproved = false;
    const approveCalls: string[] = [];

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      await route.fulfill({
        status: 200,
        json: createTwoApprovalWorkflow(workflowId, firstApproved),
      });
    });
    await page.route(
      `**/v1/workflow/${workflowId}/approve/*`,
      async (route) => {
        approveCalls.push(route.request().url().split("/").pop() ?? "");
        firstApproved = true;
        await route.fulfill({
          status: 200,
          json: { id: workflowId, href: "https://url-to-temporal.com" },
        });
      }
    );

    await page.goto(`/workflows/${workflowId}`);

    const approve = page.getByRole("button", { name: "Approve" });
    await approve.click();
    await expect.poll(() => approveCalls).toEqual(["review"]);

    // The review stage stays pending until the next refresh. Its buttons stay locked.
    await expect(approve).toBeDisabled();

    // Once the poll shows cabling pending, its buttons must be usable.
    await expect(
      page.getByRole("button", { name: "Select cabling description" })
    ).toBeVisible();
    await page.getByRole("button", { name: "Select cabling description" }).click();
    await expect(approve).toBeEnabled();

    await approve.click();
    await expect.poll(() => approveCalls).toEqual(["review", "cabling"]);
  });

  test("requires confirmation before terminating a workflow", async ({ page }) => {
    const workflowId = "running-workflow";
    let terminateCalled = false;
    const workflow = createWorkflowWithStage({
      id: workflowId,
      retryable: false,
      stageName: "wait_for_approval",
      stageState: "PENDING_APPROVAL",
      status: "RUNNING",
    });

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      await route.fulfill({ status: 200, json: workflow });
    });
    await page.route(`**/v1/workflow/${workflowId}/terminate`, async (route) => {
      terminateCalled = true;
      workflow.status = "TERMINATED";
      await route.fulfill({
        status: 200,
        json: {
          id: workflowId,
          href: `https://url-to-temporal.com/namespaces/default/workflows/${workflowId}`,
        },
      });
    });

    await page.goto(`/workflows/${workflowId}`);
    await page.getByRole("button", { name: "Terminate" }).click();

    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page.getByText("Terminate Workflow?")).toBeVisible();
    await expect.poll(() => terminateCalled).toBe(false);

    await page.getByRole("button", { name: "Terminate Workflow" }).click();
    await expect.poll(() => terminateCalled).toBe(true);
    const summary = page.getByRole("group", { name: "Workflow stages", exact: true });
    await expect(summary.getByText("TERMINATED", { exact: true })).toBeVisible();
    await expect(summary.getByText("Workflow was successfully terminated.", { exact: true })).toBeVisible();
    await expect(summary.getByRole("button", { name: "Terminate", exact: true })).toBeDisabled();
  });

  test("refreshes the selected stage detail panel when stage data updates", async ({
    page,
  }) => {
    const workflowId = "refreshing-stage-workflow";
    const stageName = "render_config";
    let currentOutput = "initial stage output";

    const createRefreshingWorkflow = () => {
      const workflow = createGenericWorkflow(workflowId);
      workflow.workflow_type = "DeployWorkflow";
      workflow.status = "RUNNING";
      workflow.search_attributes = {
        ExecuteRoles: ["all"],
        ReadRoles: ["all"],
        User: ["joliao"],
      };
      workflow.stages = [
        {
          name: stageName,
          description: "Render config description",
          requires_approval: false,
          state: "IN_PROGRESS",
          output: { display: currentOutput },
          depends_on: [],
          approvers: [],
          rejecters: [],
          approval_threshold: 0,
          state_history: [
            {
              state: "IN_PROGRESS",
              time: "2025-07-03T22:12:19.012499+00:00",
            },
          ],
          retryable: false,
          retry_count: 0,
          traceback: null,
          execution_time: null,
        },
      ];
      return workflow;
    };

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      await route.fulfill({ status: 200, json: createRefreshingWorkflow() });
    });

    await page.goto(`/workflows/${workflowId}`);
    await expect(page.getByText("initial stage output")).toBeVisible();

    currentOutput = "refreshed stage output";
    await expect(page.getByText("refreshed stage output")).toBeVisible({
      timeout: 10000,
    });
    await expect(page.getByText("initial stage output")).toHaveCount(0);
  });

  for (const { retryable, status } of [
    { retryable: false, status: "RUNNING" },
    { retryable: false, status: "FAILED" },
    { retryable: true, status: "FAILED" },
    { retryable: true, status: "TERMINATED" },
    { retryable: true, status: "CANCELED" },
    { retryable: true, status: "TIMED_OUT" },
  ]) {
    test(`does not show retry for a failed stage with retryable=${retryable} and workflow status=${status}`, async ({
      page,
    }) => {
      const workflowId = `failed-stage-${retryable}-${status}`;
      const workflow = createWorkflowWithStage({
        id: workflowId,
        retryable,
        stageName: "apply_config",
        stageState: "FAILED",
        status,
      });

      await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
        await route.fulfill({ status: 200, json: workflow });
      });

      await page.goto(`/workflows/${workflowId}`);

      await expect(
        page.getByText("This failed stage cannot be retried.")
      ).toBeVisible();
      await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
    });
  }

  test("refreshes the workflow when retry finds it already closed", async ({
    page,
  }) => {
    const workflowId = "closed-before-retry";
    let status = "RUNNING";
    let retryCalled = false;
    let fetches = 0;

    // Install the clock before navigation, allowing initial React hydration to run.
    // Freeze polling after the retry control mounts; subsequent fetches must come
    // from the 409 handler rather than SWR's periodic refresh.
    const frozenAt = new Date("2026-01-01T00:00:00Z");
    await page.clock.install({ time: frozenAt });

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      fetches += 1;
      await route.fulfill({
        status: 200,
        json: createWorkflowWithStage({
          id: workflowId,
          retryable: true,
          stageName: "apply_config",
          stageState: "FAILED",
          status,
        }),
      });
    });
    await page.route(
      `**/v1/workflow/${workflowId}/retry/apply_config`,
      async (route) => {
        retryCalled = true;
        // The retry window expired after the page loaded.
        status = "FAILED";
        await route.fulfill({
          status: 409,
          json: {
            detail:
              "Workflow is not running (status: FAILED); refresh to see its current state",
          },
        });
      }
    );

    await page.goto(`/workflows/${workflowId}`);
    const retry = page.getByRole("button", { name: "Retry" });
    await expect(retry).toBeVisible();
    await page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1000);
    const fetchesBeforeRetry = fetches;
    await retry.click();

    await expect.poll(() => retryCalled).toBe(true);
    await expect.poll(() => fetches).toBeGreaterThan(fetchesBeforeRetry);
    await expect(
      page.getByText("Retry: Unavailable", { exact: true })
    ).toBeVisible();
    await expect(
      page.getByText("This failed stage cannot be retried.")
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
  });

  test("renders chained traceback errors with their frames and full messages", async ({
    page,
  }) => {
    const workflowId = "failed-workflow-with-traceback";
    const workflow = createWorkflowWithStage({
      id: workflowId,
      retryable: false,
      stageName: "apply_config",
      stageState: "FAILED",
      status: "FAILED",
    });
    workflow.stages[0].traceback = `Traceback (most recent call last):
  File "/app/inner.py", line 12, in load_config
    load_from_database()
ConnectionError: database: host: unreachable

The above exception was the direct cause of the following exception:

Traceback (most recent call last):
  File "/app/outer.py", line 28, in apply_config
    raise ServiceUnavailableError() from error
ServiceUnavailableError: service: retry later`;

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      await route.fulfill({ status: 200, json: workflow });
    });

    await page.goto(`/workflows/${workflowId}`);

    const tracebackCard = page.getByTestId("error-traceback-card");
    const errorTypes = tracebackCard.getByTestId("error-traceback-type");

    await expect(errorTypes).toHaveText([
      "ServiceUnavailableError",
      "ConnectionError",
    ]);
    await expect(
      tracebackCard.getByText("service: retry later", { exact: true })
    ).toBeVisible();
    await expect(
      tracebackCard.getByText("database: host: unreachable", { exact: true })
    ).toBeVisible();
    await expect(
      tracebackCard.getByText("/app/outer.py", { exact: true })
    ).toBeVisible();
    await expect(
      tracebackCard.getByText("/app/inner.py", { exact: true })
    ).toBeVisible();
    await expect(
      tracebackCard.getByText("Unknown Error", { exact: true })
    ).toHaveCount(0);
  });

  test("renders actionable Markdown output for a failed stage", async ({ page }) => {
    const workflowId = "failed-workflow-with-guidance";
    const workflow = createWorkflowWithStage({
      id: workflowId,
      retryable: true,
      stageName: "pre_reprovision_backup",
      stageState: "FAILED",
      status: "RUNNING",
    });
    workflow.stages[0].output = {
      display:
        "The intended configuration is invalid. Check the intended configuration [here](https://config.example.com/device/test/startup.yaml). Once it is fixed this stage can be retried. Review the [backup workflow](https://temporal.example.com/workflows/backup-test) for details.",
    };

    await page.route(`**/v1/workflow/${workflowId}`, async (route) => {
      await route.fulfill({ status: 200, json: workflow });
    });

    await page.goto(`/workflows/${workflowId}`);

    await expect(
      page.getByRole("link", { name: "here" })
    ).toHaveAttribute(
      "href",
      "https://config.example.com/device/test/startup.yaml"
    );
    await expect(
      page.getByRole("link", { name: "backup workflow" })
    ).toHaveAttribute(
      "href",
      "https://temporal.example.com/workflows/backup-test"
    );
    await expect(page.getByTestId("error-traceback-card")).toBeVisible();
    await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  });
});
