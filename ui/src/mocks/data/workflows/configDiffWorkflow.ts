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

import type { Workflow, WorkflowStage } from "@/types/data-table.types";
import configDiffWorkflows from "./fixtures/config_diff.json";

const summary = configDiffWorkflows.workflows[0];
const deviceId = summary.workflow_input.device_id;
const deviceName = summary.search_attributes.DeviceName[0];
const intendedConfigPath = `${deviceId}/startup.yaml`;
const intendedConfigUrl = `https://config-manager.example.com/device/${intendedConfigPath}?file_type=intended`;

// Invented NVUE configuration and RFC 5737 addresses for a read-only example.
const intendedConfig = [
  "- set:",
  "    interface:",
  "      swp1:",
  "        description: Uplink to SPINE1-GP1-CIN2-PDX01",
  "        ip:",
  "          address:",
  "            198.51.100.2/31: {}",
  "        link:",
  "          mtu: 9216",
  "    system:",
  `      hostname: ${deviceName}`,
  "",
].join("\n");

const diff = [
  `--- running/${deviceName}/startup.yaml`,
  `+++ intended/${deviceName}/startup.yaml`,
  "@@ -1,11 +1,11 @@",
  " - set:",
  "     interface:",
  "       swp1:",
  "-        description: Temporary uplink",
  "+        description: Uplink to SPINE1-GP1-CIN2-PDX01",
  "         ip:",
  "           address:",
  "-            198.51.100.0/31: {}",
  "+            198.51.100.2/31: {}",
  "         link:",
  "-          mtu: 1500",
  "+          mtu: 9216",
  "     system:",
  `       hostname: ${deviceName}`,
  "",
].join("\n");

const device = {
  id: deviceId,
  name: deviceName,
  role: summary.search_attributes.DeviceRole[0],
  site: summary.search_attributes.Site[0],
  platform: summary.search_attributes.DevicePlatform[0],
  device_type: "SN3700",
  rack: "EXAMPLE-RACK-01",
  position: 12,
  primary_ip4: "192.0.2.12",
  primary_ip6: null,
  host: "192.0.2.12",
  intent: null,
  render_enabled: false,
  deploy_enabled: false,
  backup_enabled: false,
  ztp_enabled: false,
  intended_config_file: "startup.yaml",
  intended_config_path: intendedConfigPath,
  backup_file: "startup.yaml",
  backup_path: intendedConfigPath,
  tenant_config_file: "tenant.yaml",
  tenant_config_path: `${deviceId}/tenant.yaml`,
};

function completedStage(
  stage: Pick<WorkflowStage, "name" | "description" | "depends_on" | "output">,
  startedAt: string,
  completedAt: string,
): WorkflowStage {
  return {
    ...stage,
    requires_approval: false,
    state: "COMPLETE",
    approvers: [],
    rejecters: [],
    approval_threshold: 0,
    state_history: [
      { state: "NOT_STARTED", time: summary.start_time },
      { state: "IN_PROGRESS", time: startedAt },
      { state: "COMPLETE", time: completedAt },
    ],
    retryable: true,
    retry_count: 0,
    traceback: null,
    execution_time: (Date.parse(completedAt) - Date.parse(startedAt)) / 1000,
  };
}

// Extend the canonical list summary so list/detail metadata cannot drift.
export const CONFIG_DIFF_WORKFLOW: Workflow = {
  ...summary,
  stages: [
    completedStage(
      {
        name: "get_device_data",
        description: "Get the device data if not provided already.",
        depends_on: [],
        output: {
          device,
          display: [
            "| name | platform | role | site | rack | position |",
            "| --- | --- | --- | --- | --- | --- |",
            `| ${device.name} | ${device.platform} | ${device.role} | ${device.site} | ${device.rack} | ${device.position} |`,
          ].join("\n"),
        },
      },
      summary.start_time,
      "2025-03-04T03:00:10Z",
    ),
    completedStage(
      {
        name: "load_intended_configuration",
        description:
          "Load the latest intended configuration from the Config Store.",
        depends_on: ["get_device_data"],
        output: {
          intended_config: intendedConfig,
          display: `Loaded intended configuration from [${intendedConfigPath}](${intendedConfigUrl}).`,
        },
      },
      "2025-03-04T03:00:10Z",
      "2025-03-04T03:00:20Z",
    ),
    completedStage(
      {
        name: "perform_configuration_diff",
        description:
          "Compare the intended configuration against the live device.",
        depends_on: ["load_intended_configuration"],
        output: {
          diff,
          has_diff: true,
          display: `Configuration Diff\n\`\`\`\n${diff}\n\`\`\``,
        },
      },
      "2025-03-04T03:00:20Z",
      summary.close_time,
    ),
  ],
  result: { diff, has_diff: true },
};
