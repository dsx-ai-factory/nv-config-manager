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

import type {
  StateHistory,
  Workflow,
  WorkflowStage,
  WorkflowStageReview,
} from "@/types/data-table.types";
import { ALL_WORKFLOW_DATA } from "./index";
import { createWorkflowDetail } from "./workflowDetails";

// Deterministic workflows that exercise the workflow lifecycle and stage histories,
// including the approval lifecycle. Each one is a DeployWorkflow, whose second stage
// (`perform_configuration_diff`) can require approval. Reachable by id in development mocks
// and listed in the development workflow table.

type StageState = StateHistory["state"];
type WorkflowSummary = Omit<Workflow, "stages" | "result">;

interface StageSpec {
  /** Final state of the stage; `history` ends with it. */
  history: StageState[];
  approvers?: string[];
  rejecters?: string[];
  threshold?: number;
  noDiff?: boolean;
}

interface StateExample {
  slug: string;
  device: string;
  status: string;
  pendingApproval: boolean;
  closed: boolean;
  stages: [StageSpec, StageSpec, StageSpec, StageSpec];
}

const started = Date.UTC(2025, 2, 20, 9, 0, 0);
const minutes = (count: number) =>
  new Date(started + count * 60_000).toISOString();

const done: StageSpec = { history: ["NOT_STARTED", "IN_PROGRESS", "COMPLETE"] };
const waiting: StageSpec = { history: ["NOT_STARTED"] };
const pendingReview = (approvers: string[] = []): StageSpec => ({
  history: ["NOT_STARTED", "IN_PROGRESS", "PENDING_APPROVAL"],
  approvers,
  threshold: 2,
});

const EXAMPLES: StateExample[] = [
  {
    slug: "pending-approval",
    device: "STATE-PENDING-LEAF-01",
    status: "RUNNING",
    pendingApproval: true,
    closed: false,
    stages: [done, pendingReview(), waiting, waiting],
  },
  {
    slug: "pending-approval-partial",
    device: "STATE-PARTIAL-LEAF-02",
    status: "RUNNING",
    pendingApproval: true,
    closed: false,
    stages: [done, pendingReview(["reviewer-a"]), waiting, waiting],
  },
  {
    slug: "approved",
    device: "STATE-APPROVED-LEAF-03",
    status: "RUNNING",
    pendingApproval: false,
    closed: false,
    stages: [
      done,
      {
        history: ["NOT_STARTED", "IN_PROGRESS", "PENDING_APPROVAL", "APPROVED"],
        approvers: ["reviewer-a", "reviewer-b"],
        threshold: 2,
      },
      waiting,
      waiting,
    ],
  },
  {
    slug: "rejected",
    device: "STATE-REJECTED-LEAF-04",
    status: "COMPLETED",
    pendingApproval: false,
    closed: true,
    stages: [
      done,
      {
        history: [
          "NOT_STARTED",
          "IN_PROGRESS",
          "PENDING_APPROVAL",
          "REJECTED",
          "COMPLETE",
        ],
        approvers: ["reviewer-a"],
        rejecters: ["reviewer-b"],
        threshold: 2,
      },
      { history: ["NOT_STARTED", "UNREACHABLE"] },
      { history: ["NOT_STARTED", "UNREACHABLE"] },
    ],
  },
  {
    slug: "terminated",
    device: "STATE-TERMINATED-LEAF-05",
    status: "TERMINATED",
    pendingApproval: false,
    closed: true,
    stages: [
      done,
      {
        history: [
          "NOT_STARTED",
          "IN_PROGRESS",
          "PENDING_APPROVAL",
          "APPROVED",
          "COMPLETE",
        ],
        approvers: ["reviewer-a", "reviewer-b"],
        threshold: 2,
      },
      // Terminated mid-flight: the stage never recorded a final state.
      { history: ["NOT_STARTED", "IN_PROGRESS"] },
      waiting,
    ],
  },
  {
    slug: "not-started",
    device: "STATE-NOT-STARTED-LEAF-06",
    status: "NOT_STARTED",
    pendingApproval: false,
    closed: false,
    stages: [waiting, waiting, waiting, waiting],
  },
  {
    slug: "unreachable-stage",
    device: "STATE-UNREACHABLE-LEAF-07",
    status: "COMPLETED",
    pendingApproval: false,
    closed: true,
    stages: [
      done,
      {
        history: ["NOT_STARTED", "IN_PROGRESS", "COMPLETE"],
        noDiff: true,
      },
      // Unreachable stages are hidden from the stage list.
      { history: ["NOT_STARTED", "UNREACHABLE"] },
      done,
    ],
  },
  {
    slug: "failed",
    device: "STATE-FAILED-LEAF-08",
    status: "FAILED",
    pendingApproval: false,
    closed: true,
    stages: [
      done,
      {
        history: [
          "NOT_STARTED",
          "IN_PROGRESS",
          "PENDING_APPROVAL",
          "APPROVED",
          "COMPLETE",
        ],
        approvers: ["reviewer-a", "reviewer-b"],
        threshold: 2,
      },
      { history: ["NOT_STARTED", "IN_PROGRESS", "FAILED"] },
      waiting,
    ],
  },
];

function stageTimeline(example: StateExample, index: number) {
  const initialTime = minutes(index);
  let cursor = Date.parse(initialTime);
  return example.stages.map((spec) => {
    const approvers: WorkflowStageReview[] = [];
    const rejecters: WorkflowStageReview[] = [];
    const state_history = spec.history.map((state, order): StateHistory => {
      if (order === 0) return { state, time: initialTime };
      cursor += 30_000;
      const entry = { state, time: new Date(cursor).toISOString() };
      if (state === "PENDING_APPROVAL") {
        for (const user of spec.approvers ?? []) {
          cursor += 15_000;
          approvers.push({ user, time: cursor / 1000 });
        }
        for (const user of spec.rejecters ?? []) {
          cursor += 15_000;
          rejecters.push({ user, time: cursor / 1000 });
        }
      }
      return entry;
    });
    return { state_history, approvers, rejecters };
  });
}

const template = ALL_WORKFLOW_DATA.workflows.find(
  (workflow) => workflow.workflow_type === "DeployWorkflow",
)!;

function summaryFor(example: StateExample, index: number): WorkflowSummary {
  const id = `state-example-${example.slug}`;
  const failed = example.stages.some(({ history }) => history.at(-1) === "FAILED");
  const deviceId = `00000000-0000-4000-9000-${String(index + 1).padStart(12, "0")}`;
  const lastEvent = Math.max(
    ...stageTimeline(example, index).flatMap(({ state_history }) =>
      state_history.map(({ time }) => Date.parse(time)),
    ),
  );
  return {
    ...template,
    id,
    workflow_input: {
      ...(template.workflow_input as Record<string, unknown>),
      device_id: deviceId,
    },
    started_by: "state-example",
    start_time: minutes(index),
    close_time: example.closed
      ? new Date(lastEvent + 30_000).toISOString()
      : null,
    status: example.status,
    pending_approval: example.pendingApproval,
    failed_stage: failed,
    search_attributes: {
      ...template.search_attributes,
      Site: ["PDX01"],
      User: ["state-example"],
      DeviceName: [example.device],
      DeviceID: [deviceId],
      PendingApproval: [example.pendingApproval],
      FailedStage: [failed],
    },
    href: `https://temporal-ui.example.com/namespaces/default/workflows/${id}`,
  };
}

export const STATE_EXAMPLE_SUMMARIES: WorkflowSummary[] =
  EXAMPLES.map((example, index) => summaryFor(example, index));

function detailFor(
  example: StateExample,
  summary: WorkflowSummary,
  index: number,
): Workflow {
  // Start from the generated completed detail so every stage keeps its example output.
  const base = createWorkflowDetail({
    ...summary,
    status: "COMPLETED",
    pending_approval: false,
  })!;
  const timeline = stageTimeline(example, index);
  const stages = base.stages.map((stage, stageIndex): WorkflowStage => {
    const spec = example.stages[stageIndex];
    const state = spec.history[spec.history.length - 1];
    const rejecters = spec.rejecters ?? [];
    const output = stage.output as Record<string, unknown>;
    return {
      ...stage,
      state,
      output: ["NOT_STARTED", "UNREACHABLE", "FAILED"].includes(state)
        ? null
        : spec.history.includes("REJECTED")
          ? {
              ...output,
              approved: false,
              display: `Configuration Diff Rejected by ${rejecters.join(", ")}:\n\`\`\`\n${output.diff}\n\`\`\``,
            }
          : spec.noDiff
            ? {
                diff: "",
                has_diff: false,
                approved: false,
                display:
                  "No diff between the latest configuration render and the configuration on the switch.",
              }
            : stage.output,
      ...timeline[stageIndex],
      requires_approval: stage.requires_approval && !spec.noDiff,
      approval_threshold:
        stage.requires_approval && !spec.noDiff ? (spec.threshold ?? 1) : 0,
      retryable: true,
      retry_count: 0,
      execution_time: state === "COMPLETE" || state === "APPROVED" ? 3 : null,
      traceback:
        state === "FAILED"
          ? 'Traceback (most recent call last):\n  File "/example/deploy.py", line 12, in apply_configuration\n    connect()\nConnectionError: sample device is unreachable'
          : null,
    };
  });
  return { ...summary, result: null, stages };
}

export const STATE_EXAMPLE_DETAILS: Workflow[] = EXAMPLES.map(
  (example, index) => detailFor(example, STATE_EXAMPLE_SUMMARIES[index], index),
);

export function findStateExampleDetail(id: string): Workflow | undefined {
  return STATE_EXAMPLE_DETAILS.find((workflow) => workflow.id === id);
}
