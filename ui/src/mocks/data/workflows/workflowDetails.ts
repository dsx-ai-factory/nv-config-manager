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
  Workflow,
  WorkflowStage,
  StateHistory,
} from "@/types/data-table.types";
import { ALL_WORKFLOW_DATA } from "./index";
import { CONFIG_DIFF_WORKFLOW } from "./configDiffWorkflow";
import definitions from "./stage-definitions.json";

type Summary = Omit<Workflow, "stages" | "result">;
const started = "2026-06-08T16:00:00Z";
const finished = "2026-06-08T16:05:00Z";
const configuration =
  "- set:\n    system:\n      hostname: sample-leaf\n    interface:\n      swp1:\n        link:\n          mtu: 9216\n";
const diff =
  "--- running/startup.yaml\n+++ intended/startup.yaml\n@@ -1,2 +1,2 @@\n hostname: sample-leaf\n-mtu: 1500\n+mtu: 9216\n";
const fence = (value: string, language = "") =>
  `\`\`\`${language}\n${value}\n\`\`\``;
const table = (headers: string[], rows: string[][]) =>
  [headers, headers.map(() => "---"), ...rows]
    .map((row) => `| ${row.join(" | ")} |`)
    .join("\n");
const deviceTable = table(
  ["name", "platform", "role", "site", "primary_ip4"],
  [
    ["sample-leaf", "cumulus-linux", "leaf", "PDX01", "192.0.2.12"],
    ["sample-spine", "cumulus-linux", "spine", "PDX01", "192.0.2.13"],
  ],
);
const link =
  "[sample-leaf/startup.yaml](https://config-manager.example.com/device/sample-leaf/startup.yaml?file_type=intended)";

// Invented examples based on each executor's display format. No backend is run.
// When workflows change, manually copy their registered workflow names and each
// stage decorator's name, description, dependencies, and approval requirement from
// packages/workflows/src/nv_config_manager_workflows/workflows/ into
// stage-definitions.json, then update these output examples for the changed stages.
function stageOutput(type: string, name: string): Record<string, unknown> {
  const displayByStage: Record<string, string> = {
    load_running_configuration: `Loaded running configuration for **sample-leaf**.\n\n${fence(configuration, "yaml")}`,
    load_intended_configuration: `Loaded intended configuration from ${link}.`,
    load_tenant_configuration: `Loaded tenant configuration for **Example Tenant**.\n\n${fence(configuration, "yaml")}`,
    check_drift: `Configuration drift detected for **sample-leaf**.\n\n${fence(diff)}`,
    perform_configuration_diff: `Configuration Diff\n${fence(diff)}`,
    validate_configuration_diff:
      "Validated tenant diff: only tenant interfaces and VRFs are modified.",
    apply_configuration: `Applied intended configuration to **sample-leaf**.\n\n${link}`,
    persist_backup: `Saved running configuration to ${link}. Commit: \`example-backup-001\`.`,
    perform_backup:
      "Started [Configuration Backup](https://temporal.example.com/namespaces/default/workflows/example-backup-001).",
    pre_reprovision_backup:
      "Completed [pre-reprovision backup](https://temporal.example.com/namespaces/default/workflows/example-pre-backup).",
    perform_backups: table(
      ["Device", "Workflow", "Status"],
      [
        [
          "sample-leaf",
          "[Backup](https://temporal.example.com/workflows/backup-leaf)",
          "Completed",
        ],
        [
          "sample-spine",
          "[Backup](https://temporal.example.com/workflows/backup-spine)",
          "Completed",
        ],
      ],
    ),
    get_device_mac_table: table(
      ["interface", "mac_address", "vlan"],
      [
        ["swp1", "02:00:00:00:00:11", "100"],
        ["swp2", "02:00:00:00:00:12", "200"],
      ],
    ),
    get_device_neighbors: table(
      ["interface", "neighbor", "neighbor_port"],
      [
        ["swp1", "sample-host-01", "eth0"],
        ["swp2", "sample-host-02", "eth0"],
      ],
    ),
    get_connected_host_data: table(
      ["Switch", "Interface", "Host", "LLDP Port Description"],
      [
        ["sample-leaf", "swp1", "sample-host-01", "eth0"],
        ["sample-leaf", "swp2", "sample-host-02", "eth0"],
      ],
    ),
    get_switch_port: "Resolved interface **swp1** on **sample-leaf**.",
    get_interface_neighbor_data: table(
      ["Local interface", "Remote host", "Remote interface"],
      [["swp1", "sample-spine", "swp51"]],
    ),
    get_device_intended_neighbors: table(
      ["interface", "intended_neighbor", "intended_port"],
      [["swp1", "sample-spine", "swp51"]],
    ),
    get_device_actual_neighbors: table(
      ["interface", "actual_neighbor", "actual_port"],
      [["swp1", "sample-spine", "swp51"]],
    ),
    validate_device_hostname: "Hostname **sample-leaf** matches inventory.",
    validate_connections: table(
      ["Device", "Interface", "Intended", "Actual", "Result"],
      [
        [
          "sample-leaf",
          "swp1",
          "sample-spine:swp51",
          "sample-spine:swp51",
          "Passed",
        ],
      ],
    ),
    validate_devices:
      "Validated **2 devices**, **4 interfaces**.\n\n" +
      table(
        ["Device", "Result"],
        [
          ["sample-leaf", "Passed"],
          ["sample-spine", "Passed"],
        ],
      ),
    generate_consolidated_report:
      "## Hardware validation report\n\n" +
      table(
        ["Device", "Fans", "PSU", "Voltage", "Result"],
        [["sample-leaf", "OK", "OK", "OK", "Passed"]],
      ),
    validate_fabric_health: "No unhealthy ports found in the network fabric.",
    get_ib_ports_from_ufm: table(
      ["GUID", "Port", "State", "Speed"],
      [["0x0000000000000011", "1", "Active", "NDR"]],
    ),
    compare_states: table(
      ["Switch", "Port", "Expected", "Actual", "Result"],
      [["sample-ib-leaf", "1", "Active", "Active", "Passed"]],
    ),
    resolve_ufm: "Resolved UFM manager **ufm.example.com** for **PDX01**.",
    resolve_context:
      "Resolved fabric context for **ufm.example.com** → site **PDX01**.",
    validate_pkey: "PKey **0x8001** is available in fabric **PDX01**.",
    create_pkey: "Created partition **Example Tenant** with PKey **0x8001**.",
    verify_pkey: table(
      ["PKey", "Partition", "State"],
      [["0x8001", "Example Tenant", "Verified"]],
    ),
    record_dcim: "Recorded partition **0x8001** in the DCIM.",
    resolve_guids: table(
      ["Device", "Port", "GUID"],
      [["sample-ib-leaf", "1", "0x0000000000000011"]],
    ),
    resolve_desired:
      "Desired partition members: **2**.\n\n" +
      table(
        ["GUID", "Membership"],
        [
          ["0x0000000000000011", "full"],
          ["0x0000000000000012", "limited"],
        ],
      ),
    query_current:
      "Current partition members: **1**.\n\n" +
      table(["GUID", "Membership"], [["0x0000000000000011", "full"]]),
    validate_diff:
      "## Partition membership diff\n\n" +
      table(
        ["GUID", "Action", "Membership"],
        [["0x0000000000000012", "Add", "limited"]],
      ),
    add_members: "Added **2 members** to partition **0x8001**.",
    remove_members: "Removed **2 members** from partition **0x8001**.",
    verify_members: "Verified **2 members** in partition **0x8001**.",
    verify_removed:
      "Verified that the requested GUIDs are absent from partition **0x8001**.",
    record_assignments: "Recorded **2 port assignments** in the DCIM.",
    remove_assignments: "Removed **2 port assignments** from the DCIM.",
    cleanup_partition: "Partition **0x8001** retained: active members remain.",
    update_dcim: "Updated **2 partition assignments** in the DCIM.",
    update_ufm: "Applied partition membership changes to **ufm.example.com**.",
    verify_ufm:
      "Verified that fabric membership matches the requested partition state.",
    discover: table(
      ["Device", "Interface", "Discovered GUID"],
      [["sample-ib-leaf", "ib1", "0x0000000000000011"]],
    ),
    sync: "Dry run: **1 interface GUID** would be updated in the DCIM.",
    review_shared_diff: `Shared diff for **2 devices**\n\n${fence(diff)}`,
    apply_configurations: table(
      ["Device", "Result"],
      [
        ["sample-leaf", "Applied"],
        ["sample-spine", "Applied"],
      ],
    ),
    collect_diffs: table(
      ["Device", "Has diff"],
      [
        ["sample-leaf", "Yes"],
        ["sample-spine", "No"],
      ],
    ),
    group_and_batch: "Grouped **2 devices** into **1 configuration batch**.",
    execute_batches:
      "Completed [Batch Deploy](https://temporal.example.com/workflows/example-batch-deploy).",
    approve_upgrade: "Upgrade **sample-leaf** from **5.10.0** to **5.11.0**.",
    get_intended_os_version: "Intended OS version: **3.12.3002**.",
    get_intended_neighbors: table(
      ["Switch", "Port", "Neighbor", "Neighbor port"],
      [["sample-ib-leaf", "1", "sample-ib-spine", "17"]],
    ),
    get_current_os_versions: table(
      ["Partition", "Version", "Active"],
      [
        ["1", "3.11.1002", "Yes"],
        ["2", "3.11.1002", "No"],
      ],
    ),
    download_os:
      "Downloaded **example-switch-os.img** and verified its checksum.",
    upgrade_partition_1:
      "Partition **1** upgraded to **3.12.3002**; switch reloaded successfully.",
    upgrade_partition_2: "Partition **2** upgraded to **3.12.3002**.",
    cleanup_os: "Removed temporary OS image from **sample-ib-leaf**.",
    update_device_configuration:
      "Updated intended OS version and validated the rendered configuration.",
    perform_upgrade:
      "ZTP upgrade completed. Device is reachable with the requested OS version.",
    get_current_state: table(
      ["Device", "Firmware", "Reachable"],
      [["sample-nvlink", "1.0.0", "Yes"]],
    ),
    compare_versions: "Firmware change required: **1.0.0** → **1.1.0**.",
    update_context_and_validate:
      "Updated firmware context and validated the render target.",
    execute_firmware_upgrade:
      "Firmware image installed. Device reboot completed.",
    validate_firmware_upgrade:
      "Verified firmware **1.1.0** and device reachability.",
    execute_ztp:
      "ZTP completed successfully for **sample-leaf** at **192.0.2.12**.",
    rotate_passwords: table(
      ["Device", "User", "Result"],
      [
        ["sample-leaf", "admin", "Rotated"],
        ["sample-spine", "admin", "Rotated"],
      ],
    ),
    validate_ticket: "Ticket EXAMPLE-123: Network diagnostics [Open]",
    resolve_devices: "Resolved **2 devices**.\n\n" + deviceTable,
    run_diagnostics:
      "## sample-leaf\n\n" +
      fence("$ show interface swp1\nState: UP\nMTU: 9216\nErrors: 0"),
    collect_tech_support:
      "Collected **2 tech-support bundles** from the selected devices.",
    assemble_output:
      "Assembled **diagnostics-EXAMPLE-123.txt** (256 bytes)\n\n" +
      fence("sample-leaf: all checks passed\nsample-spine: all checks passed"),
    upload_attachment:
      "Uploaded diagnostics → [attachment](https://tickets.example.com/attachments/example-diagnostics.txt)",
    upload_tech_support: "Uploaded **2 tech-support bundles**.",
    post_comment: "Posted comment `example-comment-001` on EXAMPLE-123.",
    create_spx_overlay:
      "Created overlay **Example Overlay** with route distinguisher **65000:101**.\n\n" +
      table(
        ["Device", "VRF", "Result"],
        [["sample-leaf", "EXAMPLE_VRF", "Created"]],
      ),
    delete_spx_overlay:
      "Deleted **3 unused VRFs** and overlay **Example Overlay**.",
    get_device_and_vrf: table(
      ["Device", "VRF", "Tenant"],
      [["sample-leaf", "EXAMPLE_VRF", "Example Tenant"]],
    ),
    assign_vrf_to_device: "Assigned VRF **EXAMPLE_VRF** to **sample-leaf**.",
    assign_vrf_to_ports: table(
      ["Device", "Interface", "VRF"],
      [
        ["sample-leaf", "swp1", "EXAMPLE_VRF"],
        ["sample-leaf", "swp2", "EXAMPLE_VRF"],
      ],
    ),
    assign_spx_overlay:
      "Completed [overlay assignment](https://temporal.example.com/workflows/example-overlay-assignment).",
    determine_deployment_action:
      "Tenant configuration changed; render and tenant deployment are required.",
    render_tenant_config:
      "Requested tenant configuration render for **Example Tenant**.",
    wait_for_render:
      "Tenant configuration render completed; commit **example-render-001**.",
    deploy:
      "Completed [Tenant Deploy](https://temporal.example.com/workflows/example-tenant-deploy).",
    get_bmc_switches: deviceTable,
    discover_hosts: table(
      ["Host", "BMC", "Status"],
      [["sample-host-01", "192.0.2.21", "Discovered"]],
    ),
    set_host_password:
      "Updated BMC credentials for **sample-host-01**. Credential values are omitted.",
    power_on_host: "Requested power on for **sample-host-01**.",
    wait_for_power_on: "Host **sample-host-01** is powered on.",
    discover_addl_hosts:
      "Discovered **1 additional host** through the managed switches.",
    set_addl_host_password:
      "Updated credentials for the additional host. Credential values are omitted.",
    power_on_addl_hosts: "Requested power on for **1 additional host**.",
    wait_for_addl_power_on: "All additional hosts are powered on.",
    discover_host_details: table(
      ["Host", "Model", "Serial"],
      [["sample-host-01", "Example Server", "EXAMPLE-001"]],
    ),
    update_dpu_mapping: "Updated **1 DPU-to-host mapping**.",
    write_to_dcim: "Recorded discovered host inventory in the DCIM.",
    approve_factory_reset:
      "Factory reset requested for **sample-host-01**. Review the discovered inventory before approving.",
    factory_reset_hosts: "Factory reset completed for **sample-host-01**.",
    hello_world: "Hello, world!",
    running: "Workflow is running and waiting for a signal.",
    prompt: "Please approve the greeting.",
    greet: "Hello, demo!",
    goodbye: "Goodbye, demo!",
  };
  if (
    [
      "get_device_data",
      "get_device_info",
      "get_devices",
      "get_devices_to_validate",
      "discover_devices",
      "get_switch_data",
      "get_device",
      "get_ufm_device",
    ].includes(name)
  )
    return { display: deviceTable };
  if (/^get_(platform|environment_|inventory)/.test(name))
    return {
      display: table(
        ["Device", "Check", "Result"],
        [["sample-leaf", name.replace(/^get_/, ""), "OK"]],
      ),
    };
  if (name === "format_result")
    return {
      display:
        `## ${type.replace(/Workflow$/, "")} results\n\n` +
        table(
          ["Device", "Result"],
          [
            ["sample-leaf", "Success"],
            ["sample-spine", "Success"],
          ],
        ),
    };
  const display = displayByStage[name];
  if (!display)
    throw new Error(`Missing workflow output example: ${type}.${name}`);
  return {
    display,
    ...(/diff|check_drift/.test(name) ? { diff, has_diff: true } : {}),
  };
}

export function createWorkflowDetail(summary: Summary): Workflow | undefined {
  if (summary.id === CONFIG_DIFF_WORKFLOW.id) return CONFIG_DIFF_WORKFLOW;
  const definition = definitions.find(
    (item) => item.name === summary.workflow_type,
  );
  if (!definition) return undefined;
  const running = summary.status === "RUNNING";
  const pendingIndex = summary.pending_approval
    ? definition.stages.findIndex((stage) => stage.requires_approval)
    : -1;
  const startTime = Date.parse(summary.start_time);
  const endTime = summary.close_time
    ? Date.parse(summary.close_time)
    : startTime + definition.stages.length * 60_000;
  return {
    ...summary,
    result: null,
    stages: definition.stages.map((stage, index): WorkflowStage => {
      let state: StateHistory["state"] = "COMPLETE";
      if (
        summary.status === "NOT_STARTED" ||
        (pendingIndex >= 0 && index > pendingIndex)
      )
        state = "NOT_STARTED";
      else if (index === pendingIndex) state = "PENDING_APPROVAL";
      else if (index === definition.stages.length - 1) {
        if (running && pendingIndex < 0) state = "IN_PROGRESS";
        if (["FAILED", "TIMED_OUT"].includes(summary.status)) state = "FAILED";
      }
      return {
        name: stage.name,
        description: stage.description,
        depends_on: stage.depends_on,
        requires_approval: stage.requires_approval,
        state,
        output:
          state === "NOT_STARTED" || state === "FAILED"
            ? null
            : stageOutput(summary.workflow_type, stage.name),
        approvers: [],
        rejecters: [],
        approval_threshold: stage.requires_approval ? 1 : 0,
        state_history: [
          { state: "NOT_STARTED", time: summary.start_time },
          ...(state === "NOT_STARTED"
            ? []
            : [
                {
                  state,
                  time: new Date(
                    startTime +
                      ((endTime - startTime) * (index + 1)) /
                        definition.stages.length,
                  ).toISOString(),
                },
              ]),
        ],
        retryable: true,
        retry_count: 0,
        execution_time: state === "COMPLETE" ? 3 : null,
        traceback:
          state === "FAILED"
            ? `Traceback (most recent call last):\n  File "/example/workflow.py", line 12, in ${stage.name}\n    perform_operation()\nConnectionError: sample-device at 192.0.2.12 is unreachable`
            : null,
      };
    }),
  };
}

export const WORKFLOW_DETAIL_EXAMPLES: Workflow[] = definitions.map(
  (definition) => {
    if (definition.name === "ConfigDiffWorkflow") return CONFIG_DIFF_WORKFLOW;
    const summary = ALL_WORKFLOW_DATA.workflows.find(
      (workflow) => workflow.workflow_type === definition.name,
    );
    return createWorkflowDetail({
      ...summary,
      id: `example-${definition.name}`,
      workflow_type: definition.name,
      workflow_input: summary?.workflow_input || {
        user: "demo",
        device_id: "sample-device",
      },
      started_by: "demo",
      start_time: started,
      close_time: finished,
      status: "COMPLETED",
      pending_approval: false,
      search_attributes: summary?.search_attributes || {
        Site: ["PDX01"],
        User: ["demo"],
        ReadRoles: ["all"],
        ExecuteRoles: ["all"],
      },
      href: `https://temporal.example.com/namespaces/default/workflows/example-${definition.name}`,
    })!;
  },
);

export function findWorkflowDetail(
  id: string,
  summaries: Summary[] = ALL_WORKFLOW_DATA.workflows,
): Workflow | undefined {
  const example = WORKFLOW_DETAIL_EXAMPLES.find(
    (workflow) => workflow.id === id,
  );
  if (example) return example;
  const summary = summaries.find((workflow) => workflow.id === id);
  return summary ? createWorkflowDetail(summary) : undefined;
}
