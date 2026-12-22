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

import { ArrowRight, FileText, Network, Workflow } from "lucide-react";
import Link from "next/link";

import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { ResourceLink, useResources, type Resource } from "@/components/nav/resources";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";

export const dynamic = "force-dynamic";

const destinations = [
  {
    title: "Workflows",
    href: "/workflows",
    icon: Workflow,
    description: "Run automation and review changes before they reach your network.",
    action: "View Workflows",
  },
  {
    title: "Configurations",
    href: "/configs",
    icon: FileText,
    description: "Browse intended and backed-up files, with their complete version history.",
    action: "Browse Configurations",
  },
  {
    title: "DHCP",
    href: "/dhcp",
    icon: Network,
    description: "Find address allocations, inspect reservations, and manage leases.",
    action: "Inspect DHCP",
  },
];

function ResourceSection({ title, links }: { title: string; links: Resource[] }) {
  if (!links.length) return null;
  return (
    <section>
      <h2 className="mb-3.5 text-title-sm">{title}</h2>
      {links.map((resource) => (
        <ResourceLink key={resource.name} resource={resource} />
      ))}
    </section>
  );
}

function ExploreResources() {
  const { resources, message } = useResources();
  if (!resources) {
    return <p role="status" className="text-secondary">{message}</p>;
  }

  return (
    <div className="grid gap-7 min-[621px]:grid-cols-2 min-[621px]:gap-6">
      <ResourceSection title="External Services" links={resources.externalServices} />
      <ResourceSection title="Developer Resources" links={resources.documentation} />
    </div>
  );
}

export default function HomePage() {
  return (
    <PageContainer as="main">
      <p className="mb-2 text-label-semibold-sm uppercase tracking-[0.1em] text-secondary">
        Network Automation Workspace
      </p>
      <PageHeader
        className="mb-8 max-[701px]:[&_.nv-page-header-description]:hidden"
        title="Explore Config Manager"
        description="Your network operations, connected in one place."
      />
      <div className="mb-6 grid gap-4 min-[701px]:mb-[30px] min-[851px]:grid-cols-3">
        {destinations.map(({ title, href, icon: Icon, description, action }) => (
          <Card key={href} asChild interactive>
            <Link href={href}>
              <CardHeader className="gap-4 pb-2">
                <Icon
                  className="box-content size-6 bg-[var(--app-accent-subtle)] p-3 text-[color:var(--app-link)]"
                  aria-hidden="true"
                />
                <CardTitle as="h2" className="text-title-sm">{title}</CardTitle>
              </CardHeader>
              <CardContent>
                <CardDescription>{description}</CardDescription>
              </CardContent>
              <CardFooter>
                <span className="flex items-center gap-1 text-label-bold-md text-[color:var(--app-link)]">
                  {action} <ArrowRight className="size-3.5" aria-hidden="true" />
                </span>
              </CardFooter>
            </Link>
          </Card>
        ))}
      </div>
      <ExploreResources />
    </PageContainer>
  );
}
