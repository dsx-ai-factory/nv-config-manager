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
  if (isError || !config) {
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
    <a
      href={resource.href}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onClick}
      className={cn(
        "items-center gap-x-2.5 text-body-regular-md text-primary focus-visible:outline-2 focus-visible:outline-[var(--app-focus)]",
        compact
          ? "flex rounded-[4px] px-2.5 py-2 hover:bg-[var(--app-accent-subtle)]"
          : "group/resource grid grid-cols-[auto_1fr_auto] border-b border-base py-3 leading-5 hover:text-[color:var(--app-link)]",
      )}
    >
      {!compact && (
        <Icon
          aria-hidden="true"
          className={cn("size-4 shrink-0 text-secondary", Icon === CodeXml && "-translate-y-px")}
        />
      )}
      <span className="[overflow-wrap:anywhere] group-hover/resource:underline">
        {compact ? (resource.shortName ?? resource.name) : resource.name}
      </span>
      <i aria-hidden="true" className="nv-icon nv-icon-open-external ml-auto shrink-0 text-secondary" />
      {!compact && resource.description && (
        <span className="col-start-2 text-body-regular-sm text-secondary">{resource.description}</span>
      )}
    </a>
  );
}
