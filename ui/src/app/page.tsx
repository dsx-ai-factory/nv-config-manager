"use client";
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

import { useRuntimeConfig } from "@/config/runtime";
import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  ExternalLink,
  Loader2,
  Workflow,
  FileText,
  Database,
  Clock,
  Zap,
  Server,
  Globe,
  BarChart3,
  Network,
} from "lucide-react";
import Link from "next/link";

// Force dynamic rendering since we need runtime config
export const dynamic = "force-dynamic";

interface ServiceLink {
  name: string;
  description: string;
  url: string;
  icon: React.ReactNode;
  type: "internal" | "api" | "external";
}

interface ServiceCardProps {
  readonly service: ServiceLink;
}

function ServiceCard({ service }: Readonly<ServiceCardProps>) {
  const isExternal = service.type !== "internal";
  const iconBgClass =
    service.type === "api"
      ? "bg-background-subtle text-primary"
      : "bg-brand/10 text-brand";

  const cardContent = (
    <Card className="h-full cursor-pointer rounded-lg shadow-sm transition-all hover:shadow-lg hover:border-brand">
      <CardHeader className="p-6">
        <div className="flex items-center gap-3">
          <div className={`rounded-lg p-2 ${iconBgClass}`}>{service.icon}</div>
          <div className="flex-1">
            <div className="flex items-center gap-2">
              <CardTitle className="text-body-semibold-xl font-[600] leading-none tracking-[-0.025em]">{service.name}</CardTitle>
              {isExternal && (
                <ExternalLink className="h-4 w-4 text-secondary" />
              )}
            </div>
          </div>
        </div>
      </CardHeader>
      <CardContent className="px-6 pb-6">
        <CardDescription className="text-body-regular-md leading-5">
          {service.description}
        </CardDescription>
      </CardContent>
    </Card>
  );

  if (isExternal) {
    return (
      <a
        href={service.url}
        target="_blank"
        rel="noopener noreferrer"
        className="card-link border-b-2 border-transparent"
      >
        {cardContent}
      </a>
    );
  }

  return (
    <Link href={service.url} className="card-link border-b-2 border-transparent">
      {cardContent}
    </Link>
  );
}

interface ServiceSectionProps {
  readonly title: string;
  readonly services: ServiceLink[];
}

function ServiceSection({ title, services }: Readonly<ServiceSectionProps>) {
  if (services.length === 0) return null;

  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-title-md font-[600] leading-8 tracking-[-0.025em]">{title}</h2>
      <div className="grid gap-4 md:grid-cols-2 min-[64rem]:grid-cols-3 min-[120rem]:grid-cols-4 min-[160rem]:grid-cols-5">
        {services.map((service) => (
          <ServiceCard key={service.name} service={service} />
        ))}
      </div>
    </section>
  );
}

/** Render the Config Manager splash page and service health overview. */
export default function HomePage() {
  const { config, isLoading } = useRuntimeConfig();

  if (isLoading || !config) {
    return (
      <PageContainer className="py-6 text-body-regular-lg">
        <div className="flex items-center justify-center min-h-[60vh]">
          <Loader2 className="h-8 w-8 animate-spin" />
          <p className="ml-2">Loading services...</p>
        </div>
      </PageContainer>
    );
  }

  const services: ServiceLink[] = [
    // Internal UI Pages
    {
      name: "Workflows",
      description: "View and run Temporal workflows",
      url: "/workflows",
      icon: <Workflow className="h-6 w-6" />,
      type: "internal",
    },
    {
      name: "Device Configs",
      description: "Browse and search device configurations",
      url: "/configs",
      icon: <FileText className="h-6 w-6" />,
      type: "internal",
    },
    {
      name: "DHCP Dashboard",
      description: "Inspect active leases, reservations, and configured pools",
      url: "/dhcp",
      icon: <Network className="h-6 w-6" />,
      type: "internal",
    },
    // External Services
    {
      name: config.dcimDisplayName,
      description: "Network Source of Truth",
      url: config.dcimUrl,
      icon: <Database className="h-6 w-6" />,
      type: "external",
    },
    // Temporal UI is conditionally added below if configured
    // API Documentation
    {
      name: "Workflow API",
      description: "Temporal workflow API",
      url: `${config.workflowApiUrl}/docs`,
      icon: <Server className="h-6 w-6" />,
      type: "api",
    },
    {
      name: "Config Store API",
      description: "Device configuration API",
      url: `${config.configStoreApiUrl}/docs`,
      icon: <Server className="h-6 w-6" />,
      type: "api",
    },
    {
      name: "Render Service API",
      description: "Configuration rendering service",
      url: `${config.renderServiceUrl}/docs`,
      icon: <Server className="h-6 w-6" />,
      type: "api",
    },
    {
      name: "ZTP API",
      description: "Zero Touch Provisioning service",
      url: `${config.ztpUrl}/docs`,
      icon: <Zap className="h-6 w-6" />,
      type: "api",
    },
    {
      name: "DHCP API",
      description: "DHCP configuration service",
      url: `${config.dhcpUrl}/docs`,
      icon: <Globe className="h-6 w-6" />,
      type: "api",
    },
  ];

  // Add Temporal UI if configured (external service - not a NVIDIA Config Manager-built UI)
  if (config.temporalUiUrl) {
    services.push({
      name: "Temporal UI",
      description: "Native Temporal workflow management interface",
      url: config.temporalUiUrl,
      icon: <Clock className="h-6 w-6" />,
      type: "external",
    });
  }

  if (config.grafanaUrl) {
    services.push({
      name: "Grafana Dashboard",
      description:
        "Platform observability dashboards for service health, error rates, and logs",
      url: config.grafanaUrl,
      icon: <BarChart3 className="h-6 w-6" />,
      type: "external",
    });
  }

  const internalServices = services.filter((s) => s.type === "internal");
  const externalServices = services.filter((s) => s.type === "external");
  const apiServices = services.filter((s) => s.type === "api");

  return (
    <PageContainer>
      <div className="flex flex-col gap-8">
        <PageHeader
          title="NVIDIA Config Manager"
          description="Network automation and configuration management platform"
          descriptionClassName="text-body-regular-xl text-(length:--text-20) leading-7"
        />

        <ServiceSection title="User Interfaces" services={internalServices} />
        <ServiceSection title="External Services" services={externalServices} />
        <ServiceSection title="API Documentation" services={apiServices} />
      </div>
    </PageContainer>
  );
}
