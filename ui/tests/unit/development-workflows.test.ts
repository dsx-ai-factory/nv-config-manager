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

import { readFileSync, readdirSync } from "node:fs";

import { setupServer } from "msw/node";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { mockApiURL } from "@/config/mockApiUrl";
import { ALL_WORKFLOW_DATA } from "@/mocks/data/workflows";
import { DEVELOPMENT_WORKFLOWS } from "@/mocks/data/workflows/developmentWorkflows";
import { STATE_EXAMPLE_SUMMARIES } from "@/mocks/data/workflows/stateExamples";
import { findWorkflowDetail } from "@/mocks/data/workflows/workflowDetails";
import { workflowFetchingHandlers } from "@/mocks/handlers/workflowHandlers";
import type { WorkflowListResponse } from "@/types/data-table.types";

const server = setupServer(...workflowFetchingHandlers);
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterAll(() => server.close());

describe("development workflow table data", () => {
  it("provides 200 unique summaries without expanding the shared fixtures", () => {
    expect(DEVELOPMENT_WORKFLOWS).toHaveLength(200);
    expect(new Set(DEVELOPMENT_WORKFLOWS.map(({ id }) => id)).size).toBe(200);
    expect(ALL_WORKFLOW_DATA.workflows).toHaveLength(39);
    expect(DEVELOPMENT_WORKFLOWS.slice(0, 39)).toEqual(ALL_WORKFLOW_DATA.workflows);

    const fixtureDirectory = new URL("../../src/mocks/data/workflows/fixtures/", import.meta.url);
    const originals = readdirSync(fixtureDirectory)
      .filter((name) => name.endsWith(".json"))
      .flatMap((name) => {
        const collection = JSON.parse(readFileSync(new URL(name, fixtureDirectory), "utf8")) as {
          workflows: typeof ALL_WORKFLOW_DATA.workflows;
        };
        return collection.workflows;
      });
    const byId = (left: { id: string }, right: { id: string }) => left.id.localeCompare(right.id);
    expect([...ALL_WORKFLOW_DATA.workflows].sort(byId)).toEqual(originals.sort(byId));
  });

  it("covers varied workflows and coherent synthetic execution states", () => {
    const generated = DEVELOPMENT_WORKFLOWS.filter(({ id }) => id.startsWith("dev-table-workflow-"));
    expect(generated).toHaveLength(200 - 39 - STATE_EXAMPLE_SUMMARIES.length);
    expect(new Set(generated.map(({ workflow_type }) => workflow_type)).size).toBeGreaterThan(20);
    expect(new Set(generated.map(({ search_attributes }) => search_attributes.Site[0])).size).toBeGreaterThan(1);
    expect(new Set(generated.map(({ started_by }) => started_by)).size).toBeGreaterThan(1);
    expect(new Set(generated.map(({ search_attributes }) => search_attributes.DeviceID[0])).size).toBe(200 - 39 - STATE_EXAMPLE_SUMMARIES.length);
    expect(new Set(generated.map(({ status }) => status))).toEqual(new Set([
      "COMPLETED", "RUNNING", "FAILED", "TERMINATED", "NOT_STARTED",
    ]));
    expect(generated.some(({ pending_approval }) => pending_approval)).toBe(true);

    for (const workflow of generated) {
      const startedAt = Date.parse(workflow.start_time);
      expect(Number.isFinite(startedAt)).toBe(true);
      expect(new Date(startedAt).getUTCFullYear()).toBe(2025);
      expect(new Date(startedAt).getUTCMonth()).toBe(2);
      expect(workflow.search_attributes.User).toEqual([workflow.started_by]);
      expect(workflow.search_attributes.PendingApproval).toEqual([workflow.pending_approval]);
      expect(workflow.search_attributes.FailedStage).toEqual([workflow.failed_stage]);
      expect(workflow.failed_stage).toBe(workflow.status === "FAILED");
      const input = workflow.workflow_input as Record<string, unknown>;
      if ("device_id" in input) expect(input.device_id).toBe(workflow.search_attributes.DeviceID[0]);
      expect(workflow.href.endsWith(`/${workflow.id}`)).toBe(true);
      if (workflow.pending_approval) expect(workflow.status).toBe("RUNNING");
      if (["COMPLETED", "FAILED", "TERMINATED"].includes(workflow.status)) {
        expect(workflow.close_time).not.toBeNull();
        expect(Date.parse(workflow.close_time!)).toBeGreaterThan(startedAt);
      } else {
        expect(workflow.close_time).toBeNull();
      }
    }
  });

  it("keeps generated stage events within each workflow timeline and omits success output on failures", () => {
    for (const summary of DEVELOPMENT_WORKFLOWS.filter(({ id }) =>
      id.startsWith("dev-table-workflow-"),
    )) {
      const detail = findWorkflowDetail(summary.id, DEVELOPMENT_WORKFLOWS)!;
      for (const stage of detail.stages) {
        if (stage.state === "NOT_STARTED") {
          expect(stage.state_history).toEqual([
            { state: "NOT_STARTED", time: summary.start_time },
          ]);
        }
        if (stage.state === "FAILED") expect(stage.output).toBeNull();
        for (const event of stage.state_history) {
          expect(Date.parse(event.time)).toBeGreaterThanOrEqual(
            Date.parse(summary.start_time),
          );
          if (summary.close_time)
            expect(Date.parse(event.time)).toBeLessThanOrEqual(
              Date.parse(summary.close_time),
            );
          expect(new Date(event.time).getUTCFullYear()).toBe(2025);
        }
      }
    }
  });

  it("serves complete 50/100-row pagination and filters generated rows through MSW", async () => {
    const generated = DEVELOPMENT_WORKFLOWS.find(({ id }) => id.startsWith("dev-table-workflow-"))!;
    const getPage = async (params: Record<string, string>): Promise<WorkflowListResponse> => {
      const response = await fetch(`${mockApiURL}/v1/workflow?${new URLSearchParams(params)}`);
      expect(response.ok).toBe(true);
      return response.json();
    };
    const [last50, first100, last100, exact, byType] = await Promise.all([
      getPage({ limit: "50", next_page_token: "3" }),
      getPage({ limit: "100" }),
      getPage({ limit: "100", next_page_token: "1" }),
      getPage({ workflow_id: generated.id }),
      getPage({ workflow_type: generated.workflow_type, limit: "200" }),
    ]);

    expect(last50).toMatchObject({ total_count: 200, page_count: 4, next_page_token: null });
    expect(last50.workflows).toHaveLength(50);
    expect(first100).toMatchObject({ total_count: 200, page_count: 2, next_page_token: "1" });
    expect(last100).toMatchObject({ total_count: 200, page_count: 2, next_page_token: null });
    expect(first100.workflows).toHaveLength(100);
    expect(last100.workflows).toHaveLength(100);
    expect(new Set([...first100.workflows, ...last100.workflows].map(({ id }) => id)).size).toBe(200);
    expect(exact.total_count).toBe(1);
    expect(exact.workflows).toEqual([generated]);
    expect(byType.workflows.every(({ workflow_type }) => workflow_type === generated.workflow_type)).toBe(true);
    expect(byType.workflows.some(({ id }) => id === generated.id)).toBe(true);
  });
});
