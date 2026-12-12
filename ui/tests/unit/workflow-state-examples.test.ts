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

import { setupServer } from "msw/node";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { mockApiURL } from "@/config/mockApiUrl";
import { DEVELOPMENT_WORKFLOWS } from "@/mocks/data/workflows/developmentWorkflows";
import {
  STATE_EXAMPLE_DETAILS,
  STATE_EXAMPLE_SUMMARIES,
} from "@/mocks/data/workflows/stateExamples";
import {
  createWorkflowFetchingHandlers,
  workflowFetchingHandlers,
} from "@/mocks/handlers/workflowHandlers";
import type { Workflow } from "@/types/data-table.types";

const server = setupServer(...workflowFetchingHandlers);
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
beforeEach(() => server.resetHandlers(...createWorkflowFetchingHandlers()));
afterAll(() => server.close());

const bySlug = (slug: string) =>
  STATE_EXAMPLE_DETAILS.find(({ id }) => id === `state-example-${slug}`)!;
const approvalStage = (workflow: Workflow) =>
  workflow.stages.find((stage) => stage.requires_approval)!;

describe("workflow state examples", () => {
  it("covers workflow statuses and stage states in their histories", () => {
    expect(new Set(STATE_EXAMPLE_DETAILS.map(({ status }) => status))).toEqual(
      new Set(["RUNNING", "FAILED", "TERMINATED", "NOT_STARTED", "COMPLETED"]),
    );
    expect(
      new Set(
        STATE_EXAMPLE_DETAILS.flatMap(({ stages }) =>
          stages.flatMap(({ state_history }) =>
            state_history.map(({ state }) => state),
          ),
        ),
      ),
    ).toEqual(
      new Set([
        "NOT_STARTED",
        "IN_PROGRESS",
        "PENDING_APPROVAL",
        "COMPLETE",
        "APPROVED",
        "REJECTED",
        "UNREACHABLE",
        "FAILED",
      ]),
    );
  });

  it("lists each example once and keeps summaries consistent with their details", () => {
    const listed = DEVELOPMENT_WORKFLOWS.filter(({ id }) =>
      id.startsWith("state-example-"),
    );
    expect(listed).toEqual(STATE_EXAMPLE_SUMMARIES);
    expect(new Set(listed.map(({ id }) => id)).size).toBe(
      STATE_EXAMPLE_SUMMARIES.length,
    );
    for (const detail of STATE_EXAMPLE_DETAILS) {
      const { stages, result, ...summary } = detail;
      void stages;
      void result;
      expect(STATE_EXAMPLE_SUMMARIES).toContainEqual(summary);
      expect(detail.search_attributes.PendingApproval).toEqual([
        detail.pending_approval,
      ]);
      expect(detail.failed_stage).toBe(
        detail.stages.some(({ state }) => state === "FAILED"),
      );
      expect(detail.search_attributes.FailedStage).toEqual([detail.failed_stage]);
      expect(detail.workflow_input).toMatchObject({
        device_id: detail.search_attributes.DeviceID[0],
      });
      for (const stage of detail.stages) {
        expect(stage.state_history[stage.state_history.length - 1].state).toBe(
          stage.state,
        );
        if (stage.state === "NOT_STARTED") expect(stage.output).toBeNull();
      }
    }
  });

  it("models the approval lifecycle with reviewers and thresholds", () => {
    const pending = approvalStage(bySlug("pending-approval"));
    expect(pending).toMatchObject({
      state: "PENDING_APPROVAL",
      approvers: [],
      rejecters: [],
      approval_threshold: 2,
    });
    expect(bySlug("pending-approval").pending_approval).toBe(true);

    const partial = approvalStage(bySlug("pending-approval-partial"));
    expect(partial.state).toBe("PENDING_APPROVAL");
    expect(partial.approvers).toHaveLength(1);
    expect(partial.approvers.length).toBeLessThan(partial.approval_threshold);

    const approved = approvalStage(bySlug("approved"));
    expect(approved.state).toBe("APPROVED");
    expect(approved.approvers.length).toBeGreaterThanOrEqual(
      approved.approval_threshold,
    );
    expect(bySlug("approved").pending_approval).toBe(false);
    expect(bySlug("approved").stages.slice(2).map(({ state }) => state)).toEqual([
      "NOT_STARTED",
      "NOT_STARTED",
    ]);

    const rejected = bySlug("rejected");
    expect(approvalStage(rejected)).toMatchObject({ state: "COMPLETE" });
    expect(
      approvalStage(rejected).state_history.slice(-2).map(({ state }) => state),
    ).toEqual(["REJECTED", "COMPLETE"]);
    expect(approvalStage(rejected).rejecters).toHaveLength(1);
    expect(rejected).toMatchObject({ status: "COMPLETED", failed_stage: false });
    expect(
      rejected.stages.slice(2).every(({ state }) => state === "UNREACHABLE"),
    ).toBe(true);
    expect(approvalStage(rejected).output).toMatchObject({
      display: expect.stringContaining("Rejected by reviewer-b"),
      diff: expect.stringContaining("@@"),
    });
    const decisiveTime = approved.approvers.at(-1)!.time * 1000;
    expect(
      Date.parse(approved.state_history.at(-1)!.time),
    ).toBeGreaterThanOrEqual(decisiveTime);
  });

  it("stops mid-flight for terminated workflows and marks unreachable stages", () => {
    const terminated = bySlug("terminated");
    expect(terminated.close_time).not.toBeNull();
    expect(terminated.stages.map(({ state }) => state)).toEqual([
      "COMPLETE",
      "COMPLETE",
      "IN_PROGRESS",
      "NOT_STARTED",
    ]);
    expect(
      bySlug("unreachable-stage").stages.map(({ state }) => state),
    ).toEqual(["COMPLETE", "COMPLETE", "UNREACHABLE", "COMPLETE"]);
    expect(bySlug("unreachable-stage").stages[1]).toMatchObject({
      requires_approval: false,
      output: { diff: "", has_diff: false },
    });
    expect(bySlug("not-started").close_time).toBeNull();
    const diffComplete = terminated.stages[1].state_history.at(-1)!.time;
    const applyStart = terminated.stages[2].state_history[1].time;
    expect(Date.parse(applyStart)).toBeGreaterThan(Date.parse(diffComplete));
    expect(Date.parse(terminated.close_time!)).toBeGreaterThan(
      Date.parse(applyStart),
    );
    expect(bySlug("failed").stages[2]).toMatchObject({
      state: "FAILED",
      traceback: expect.stringContaining("ConnectionError"),
    });
  });

  it("persists approval and rejection signals in subsequent mock reads", async () => {
    server.resetHandlers(...createWorkflowFetchingHandlers());
    try {
      const pendingId = "state-example-pending-approval";
      const approveUrl = `${mockApiURL}/v1/workflow/${pendingId}/approve/perform_configuration_diff`;
      expect((await fetch(approveUrl, { method: "POST" })).status).toBe(200);
      expect((await fetch(approveUrl, { method: "POST" })).status).toBe(200);
      const partial: Workflow = await (await fetch(`${mockApiURL}/v1/workflow/${pendingId}`)).json();
      expect(approvalStage(partial).approvers).toHaveLength(1);
      expect(partial.pending_approval).toBe(true);
      expect((await fetch(`${mockApiURL}/v1/workflow/${pendingId}/unknown/perform_configuration_diff`, { method: "POST" })).status).toBe(404);
      for (const [slug, signal, expected] of [
        ["pending-approval-partial", "approve", "APPROVED"],
        ["pending-approval", "reject", "COMPLETE"],
      ]) {
        const id = `state-example-${slug}`;
        const signalResponse = await fetch(
          `${mockApiURL}/v1/workflow/${id}/${signal}/perform_configuration_diff`,
          { method: "POST" },
        );
        expect(signalResponse.status).toBe(200);
        const response = await fetch(`${mockApiURL}/v1/workflow/${id}`);
        const detail: Workflow = await response.json();
        expect(approvalStage(detail).state).toBe(expected);
        expect(approvalStage(detail).output).toMatchObject({
          diff: expect.stringContaining("@@"),
          approved: signal === "approve",
          display: expect.stringContaining("Configuration Diff"),
        });
        if (signal === "reject") {
          expect(
            approvalStage(detail).state_history.slice(-2).map(({ state }) => state),
          ).toEqual(["REJECTED", "COMPLETE"]);
          expect(detail).toMatchObject({ status: "COMPLETED", failed_stage: false });
          expect(detail.stages.slice(2).map(({ state }) => state)).toEqual([
            "UNREACHABLE",
            "UNREACHABLE",
          ]);
        }
        expect(detail.pending_approval).toBe(false);
        expect(detail.search_attributes.PendingApproval).toEqual([false]);
      }
    } finally {
      server.resetHandlers();
    }
  }, 15_000);

  it.each([
    ["approve", "Approved", true],
    ["reject", "Rejected", false],
  ])("preserves the upgrade stage output on %s", async (signal, decision, approved) => {
    const url = `${mockApiURL}/v1/workflow/dev-table-workflow-0106`;
    const before: Workflow = await (await fetch(url)).json();
    const original = approvalStage(before);
    expect(original).toMatchObject({ name: "approve_upgrade", state: "PENDING_APPROVAL" });
    const output = original.output as { display: string };

    const response = await fetch(`${url}/${signal}/${original.name}`, { method: "POST" });
    expect(response.ok).toBe(true);
    const updated: Workflow = await (await fetch(url)).json();
    expect(approvalStage(updated).output).toEqual({
      ...output,
      approved,
      display: `${output.display}\n\n${decision} by joliao@nvidia.com`,
    });
  }, 12_000);

  it("serves every example by id through the detail endpoint", async () => {
    for (const example of STATE_EXAMPLE_DETAILS) {
      const response = await fetch(`${mockApiURL}/v1/workflow/${example.id}`);
      expect(response.ok).toBe(true);
      expect(await response.json()).toEqual(example);
    }
  }, 30_000);
});
