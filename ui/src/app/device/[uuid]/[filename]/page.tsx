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

import { use } from "react";
import { useSearchParams } from "next/navigation";
import { useConfigFile, useConfigVersions } from "@/lib/config-store-api";
import { useRuntimeConfig } from "@/config/runtime";
import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { CodeBlock } from "@/components/ui/code-block";
import { formatDate } from "@/lib/utils";
import { downloadConfigFile } from "@/lib/download-config";
import { ArrowLeft, History, Download } from "lucide-react";
import Link from "next/link";

export default function ConfigFilePage({ 
  params 
}: Readonly<{ 
  params: Promise<{ uuid: string; filename: string }>
}>) {
  const { uuid, filename } = use(params);
  const searchParams = useSearchParams();
  const fileType = (searchParams?.get("file_type") as "intended" | "backup") || "intended";
  const versionParam = searchParams?.get("version");
  const version = versionParam ? Number.parseInt(versionParam, 10) : undefined;
  const decodedFilename = decodeURIComponent(filename);
  const { config: runtimeConfig, isError: configError } = useRuntimeConfig();
  const { data: config, error, isLoading } = useConfigFile(uuid, decodedFilename, fileType, version);
  const { data: versions } = useConfigVersions(uuid, decodedFilename, fileType);
  
  // Check if the current version is the latest
  const isLatestVersion = versions ? config?.version === versions.versions[0]?.version : !version;
  const isViewingHistoricVersion = version && !isLatestVersion;

  if (isLoading || (!runtimeConfig && !configError)) {
    return (
      <PageContainer as="main" className="flex flex-col gap-8">
        <PageHeader title={decodedFilename} headingClassName="[overflow-wrap:anywhere]" />
        <div className="flex items-center justify-center">
          <p>Loading config file...</p>
        </div>
      </PageContainer>
    );
  }

  const loadError = error ?? configError;
  if (loadError) {
    return (
      <PageContainer as="main" className="flex flex-col gap-8">
        <PageHeader title={decodedFilename} headingClassName="[overflow-wrap:anywhere]" />
        <Card className="border-feedback-danger">
          <CardHeader>
            <CardTitle className="text-feedback-danger">Error Loading Config</CardTitle>
            <CardDescription>{loadError.message}</CardDescription>
          </CardHeader>
        </Card>
      </PageContainer>
    );
  }

  if (!config) {
    return (
      <PageContainer as="main" className="flex flex-col gap-8">
        <PageHeader title={decodedFilename} headingClassName="[overflow-wrap:anywhere]" />
        <Card>
          <CardHeader>
            <CardTitle>Config Not Found</CardTitle>
          </CardHeader>
        </Card>
      </PageContainer>
    );
  }

  return (
    <PageContainer as="main" className="flex flex-col gap-8">
      <div className="min-w-0">
        <div className="mb-2 flex items-center gap-4">
          <Button variant="ghost" size="sm" asChild>
            <Link href={`/device/${uuid}?file_type=${fileType}`} className="no-underline">
              <ArrowLeft className="mr-2 h-4 w-4" />
              Back to Device
            </Link>
          </Button>
        </div>
        <PageHeader
          title={decodedFilename}
          className="min-w-0"
          description={config.device ? `${config.device.name} - ${config.device.site}` : undefined}
          headingClassName="[overflow-wrap:anywhere]"
          descriptionClassName="[overflow-wrap:anywhere]"
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                onClick={() =>
                  downloadConfigFile(
                    config.content,
                    `${config.device?.name ?? uuid}_${decodedFilename}`
                  )
                }
              >
                <Download className="mr-2 h-4 w-4" />
                Download
              </Button>
              {isViewingHistoricVersion && (
                <Button variant="outline" asChild>
                  <Link
                    href={`/device/${uuid}/${filename}?file_type=${fileType}`}
                    className="no-underline"
                  >
                    View Latest Version
                  </Link>
                </Button>
              )}
              <Button asChild>
                <Link
                  href={`/device/${uuid}/${filename}/history?file_type=${fileType}`}
                  className="no-underline"
                >
                  <History className="mr-2 h-4 w-4" />
                  View History
                </Link>
              </Button>
            </div>
          }
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>File Metadata</CardTitle>
          {isViewingHistoricVersion && (
            <div className="flex">
              <Badge variant="outline" className="text-feedback-warning border-feedback-warning">
                Viewing Historic Version
              </Badge>
            </div>
          )}
        </CardHeader>
        <CardContent>
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <span className="text-body-regular-md text-secondary">Version:</span>{" "}
              <Badge variant={isViewingHistoricVersion ? "outline" : "secondary"}>v{config.version}</Badge>
              {isLatestVersion && <span className="text-body-regular-sm text-secondary ml-2">(latest)</span>}
            </div>
            <div>
              <span className="text-body-regular-md text-secondary">Author:</span>{" "}
              <span className="text-body-regular-md">{config.author}</span>
            </div>
            <div>
              <span className="text-body-regular-md text-secondary">Modified:</span>{" "}
              <span className="text-body-regular-md">{formatDate(config.created_at)}</span>
            </div>
            <div>
              <span className="text-body-regular-md text-secondary">Hash:</span>{" "}
              <code className="rounded-sm bg-surface-sunken px-density-xs py-density-xxs text-mono-sm">
                {config.content_hash.substring(0, 12)}...
              </code>
            </div>
          </div>
          {config.commit_message && (
            <div className="mt-4">
              <span className="text-body-regular-md text-secondary">Commit Message:</span>
              <p className="mt-density-xs rounded-md bg-surface-sunken p-density-md text-body-regular-md">
                {config.commit_message}
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>File Content</CardTitle>
          <CardDescription>
            {config.content.split('\n').length} lines
          </CardDescription>
        </CardHeader>
        <CardContent>
          <CodeBlock code={config.content} filename={decodedFilename} />
        </CardContent>
      </Card>
    </PageContainer>
  );
}
