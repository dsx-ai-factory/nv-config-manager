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
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { mockApiURL } from "@/config/mockApiUrl";
import { CONFIG_DIFF_WORKFLOW } from "@/mocks/data/workflows/configDiffWorkflow";
import configDiffSummaries from "@/mocks/data/workflows/fixtures/config_diff.json";
import { workflowFetchingHandlers } from "@/mocks/handlers/workflowHandlers";

const server = setupServer(...workflowFetchingHandlers);
beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterAll(() => server.close());

describe("Configuration Diff workflow detail mock", () => {
  it("matches the existing workflow list entry", () => {
    expect(CONFIG_DIFF_WORKFLOW.id).toBe("docs-config-diff-01");
    expect(CONFIG_DIFF_WORKFLOW).toMatchObject(
      configDiffSummaries.workflows[0],
    );
  });

  it("represents a completed read-only comparison with the workflow's three stages", () => {
    expect(CONFIG_DIFF_WORKFLOW.workflow_type).toBe("ConfigDiffWorkflow");
    expect(CONFIG_DIFF_WORKFLOW.status).toBe("COMPLETED");
    expect(CONFIG_DIFF_WORKFLOW.pending_approval).toBe(false);
    expect(
      CONFIG_DIFF_WORKFLOW.stages.map(({ name, depends_on }) => ({
        name,
        depends_on,
      })),
    ).toEqual([
      { name: "get_device_data", depends_on: [] },
      { name: "load_intended_configuration", depends_on: ["get_device_data"] },
      {
        name: "perform_configuration_diff",
        depends_on: ["load_intended_configuration"],
      },
    ]);
    for (const stage of CONFIG_DIFF_WORKFLOW.stages) {
      expect(stage.state).toBe("COMPLETE");
      expect(stage.requires_approval).toBe(false);
      expect(stage.approvers).toEqual([]);
      expect(stage.rejecters).toEqual([]);
      expect(stage.traceback).toBeNull();
      const states = stage.state_history;
      expect(states[states.length - 1].state).toBe("COMPLETE");
    }
  });

  it("returns the same diff in the stage display and workflow result", () => {
    const output = CONFIG_DIFF_WORKFLOW.stages[2].output as {
      diff: string;
      has_diff: boolean;
      display: string;
    };
    expect(output.has_diff).toBe(true);
    expect(output.diff).toMatch(/^--- /m);
    expect(output.diff).toMatch(/^\+\+\+ /m);
    expect(output.diff).toMatch(/^-[^-]/m);
    expect(output.diff).toMatch(/^\+[^+]/m);
    expect(output.display).toBe(
      `Configuration Diff\n\`\`\`\n${output.diff}\n\`\`\``,
    );
    expect(CONFIG_DIFF_WORKFLOW.result).toEqual({
      diff: output.diff,
      has_diff: true,
    });
  });

  it("serves the detail fixture through the actual development MSW handler", async () => {
    const response = await fetch(
      `${mockApiURL}/v1/workflow/docs-config-diff-01`,
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(CONFIG_DIFF_WORKFLOW);
  });
});
