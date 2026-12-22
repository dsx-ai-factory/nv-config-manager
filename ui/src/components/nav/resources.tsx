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
import { Anchor } from "@nvidia/foundations-react-core/Anchor";
import { Clock3, CodeXml, Database, LineChart, type LucideIcon } from "lucide-react";

import { useRuntimeConfig, type RuntimeConfig } from "@/config/runtime";
import { cn } from "@/lib/utils";

export interface Resource {
  name: string;
  href: string;
  icon: LucideIcon;
  description?: string;
  shortName?: string;
}

export function useResources() {
  const { config, isError, isLoading } = useRuntimeConfig();
  if (!config) {
    return {
      resources: null,
      message: isLoading && !isError ? "Loading resources…" : "Could not load resources.",
    };
  }
  return { resources: getResources(config), message: null };
}

function getResources(config: RuntimeConfig) {
  const documentation: Resource[] = [
    ["Workflow API", config.workflowApiUrl],
    ["Config Store API", config.configStoreApiUrl],
    ["Render Service API", config.renderServiceUrl],
    ["ZTP API", config.ztpUrl],
    ["DHCP API", config.dhcpUrl],
  ]
    .filter(([, url]) => url)
    .map(([name, url]) => ({
      name,
      href: `${url.replace(/\/+$/, "")}/docs`,
      icon: CodeXml,
    }));

  const infrastructure: Resource[] = [];
  if (config.dcimUrl) {
    infrastructure.push({
      name: config.dcimDisplayName || "DCIM",
      href: config.dcimUrl,
      icon: Database,
      description: "Network source of truth",
    });
  }

  const monitoring: Resource[] = [];
  if (config.grafanaUrl) {
    monitoring.push({
      name: "Grafana Dashboard",
      shortName: "Grafana",
      href: config.grafanaUrl,
      icon: LineChart,
      description: "Observability and diagnostics",
    });
  }
  if (config.temporalUiUrl) {
    monitoring.push({
      name: "Temporal UI",
      href: config.temporalUiUrl,
      icon: Clock3,
      description: "Workflow execution engine",
    });
  }

  // Explore lists Temporal first, while the Monitoring menu leads with Grafana.
  const externalServices = [...infrastructure, ...monitoring.slice().reverse()];
  return { documentation, infrastructure, monitoring, externalServices };
}

export function ResourceLink({
  resource,
  compact = false,
  onClick,
}: {
  resource: Resource;
  compact?: boolean;
  onClick?: () => void;
}) {
  const Icon = resource.icon;
  return (
    <Anchor
      href={resource.href}
      kind="standalone"
      external
      onClick={onClick}
      className={cn(
        "w-full items-center gap-x-density-md [--background-color-interaction-hover:var(--app-accent-subtle)]",
        compact
          ? "flex justify-between rounded-sm p-density-md"
          : "grid grid-cols-[auto_1fr_auto] border-b border-base py-density-lg text-secondary hover:text-primary active:text-primary",
      )}
    >
      {!compact && <Icon aria-hidden="true" className="size-6 text-primary" />}
      <span className="[overflow-wrap:anywhere]">
        {compact ? (resource.shortName ?? resource.name) : resource.name}
      </span>
      {!compact && resource.description && (
        <span className="col-start-2 row-start-2 text-body-regular-sm text-secondary">{resource.description}</span>
      )}
    </Anchor>
  );
}
