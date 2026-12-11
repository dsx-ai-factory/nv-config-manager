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

import { ALL_WORKFLOW_DATA } from "./index";
import { STATE_EXAMPLE_SUMMARIES } from "./stateExamples";
import { WORKFLOW_DETAIL_EXAMPLES } from "./workflowDetails";

type WorkflowSummary = (typeof ALL_WORKFLOW_DATA.workflows)[number];

const developmentWorkflowCount = 200;
const firstDevelopmentStart = Date.UTC(2025, 2, 18, 8);
const sites = ["PDX01", "RNO1", "SJC01"];
const users = ["dev-operator", "dev-automation", "dev-reviewer", "dev-admin"];
const states = [
  { status: "COMPLETED", pendingApproval: false },
  { status: "RUNNING", pendingApproval: false },
  { status: "FAILED", pendingApproval: false },
  { status: "RUNNING", pendingApproval: true },
  { status: "TERMINATED", pendingApproval: false },
  { status: "NOT_STARTED", pendingApproval: false },
];
const templates = [
  ...ALL_WORKFLOW_DATA.workflows,
  ...WORKFLOW_DETAIL_EXAMPLES.map(({ stages, result, ...summary }) => {
    void stages;
    void result;
    return summary;
  }),
];

const additionalWorkflows = Array.from(
  {
    length: Math.max(
      0,
      developmentWorkflowCount -
        ALL_WORKFLOW_DATA.workflows.length -
        STATE_EXAMPLE_SUMMARIES.length,
    ),
  },
  (_, index): WorkflowSummary => {
    const template = templates[index % templates.length];
    const { status, pendingApproval } = states[index % states.length];
    const hasApprovalStage = WORKFLOW_DETAIL_EXAMPLES.find(
      (workflow) => workflow.workflow_type === template.workflow_type,
    )?.stages.some((stage) => stage.requires_approval);
    const waitingForApproval = pendingApproval && Boolean(hasApprovalStage);
    const serial = String(index + 1).padStart(4, "0");
    const id = `dev-table-workflow-${serial}`;
    const site = sites[index % sites.length];
    const user = users[index % users.length];
    const isInfiniBand = /^(Infiniband|IB)/.test(template.workflow_type);
    const role = isInfiniBand
      ? "ib-leaf"
      : index % 2 === 0
        ? "cin-leaf"
        : "cin-spine";
    const startedAt = firstDevelopmentStart + index * 30 * 60_000;
    const terminal =
      status === "COMPLETED" || status === "FAILED" || status === "TERMINATED";
    const failedStage = status === "FAILED";
    const deviceId = `00000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`;
    const input = template.workflow_input as Record<string, unknown>;

    return {
      ...template,
      id,
      workflow_input:
        "device_id" in input ? { ...input, device_id: deviceId } : input,
      started_by: user,
      start_time: new Date(startedAt).toISOString(),
      close_time: terminal
        ? new Date(startedAt + (3 + (index % 18)) * 60_000).toISOString()
        : null,
      status,
      pending_approval: waitingForApproval,
      failed_stage: failedStage,
      search_attributes: {
        ...template.search_attributes,
        Site: [site],
        DeviceID: [deviceId],
        DeviceName: [`DEV-${site}-${isInfiniBand ? "IB" : "SW"}-${serial}`],
        DeviceRole: [role],
        DevicePlatform: [isInfiniBand ? "mlnx-os" : "cumulus-linux"],
        User: [user],
        PendingApproval: [waitingForApproval],
        FailedStage: [failedStage],
      },
      href: `https://temporal-ui.example.com/namespaces/default/workflows/${id}`,
    };
  },
);

// Keep expanded data out of the shared fixture exports used by Playwright tests.
export const DEVELOPMENT_WORKFLOWS: WorkflowSummary[] = [
  ...ALL_WORKFLOW_DATA.workflows,
  ...additionalWorkflows,
  // Named workflows covering every approval and execution state.
  ...STATE_EXAMPLE_SUMMARIES,
];
