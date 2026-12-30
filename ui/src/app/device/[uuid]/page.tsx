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
"use client";

import { use, useState } from "react";
import Link from "next/link";
import { History } from "lucide-react";
import { ConfigTable } from "@/components/configurations/config-table";
import { DeviceHeader } from "@/components/configurations/device-header";
import { ConfigTabs, fileUrl, Timestamp, useFileType } from "@/components/configurations/navigation";
import { PageContainer } from "@/components/layout/page-container";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/use-toast";
import { useRuntimeConfig } from "@/config/runtime";
import { useDeviceConfigs } from "@/lib/config-store-api";
import { downloadConfigsAsZip } from "@/lib/download-config";
import type { ConfigFile } from "@/types/config-store.types";

export default function DevicePage({ params }: { params: Promise<{ uuid: string }> }) {
  const uuid = decodeURIComponent(use(params).uuid);
  const type = useFileType();
  const { config, isError, retry: retryConfig } = useRuntimeConfig();
  const { data, error, isLoading, mutate } = useDeviceConfigs(uuid, type);
  const { toast } = useToast();
  const [downloading, setDownloading] = useState(false);
  const device = data?.[0]?.device;

  async function download(files: ConfigFile[]) {
    if (downloading) return;
    setDownloading(true);
    try {
      await downloadConfigsAsZip(
        files.map((f) => ({
          filename: f.filename,
          content: f.content,
          deviceName: device?.name,
        })),
        { filename: `${device?.name ?? uuid}-configs.zip` },
      );
    } catch (err) {
      toast({
        title: "Download failed",
        description: err instanceof Error ? err.message : "Could not download files.",
        variant: "destructive",
      });
    } finally {
      setDownloading(false);
    }
  }

  return (
    <PageContainer as="main" className="flex flex-col gap-4">
      <DeviceHeader uuid={uuid} device={device} type={type} />
      <ConfigTabs type={type}>
        <ConfigTable<ConfigFile>
          key={fileUrl(uuid, type)}
          items="files"
          rows={data ?? []}
          id={(f) => f.filename}
          loading={isLoading || (!config && !isError)}
          error={isError || error}
          retry={() => (isError ? retryConfig() : mutate())}
          downloading={downloading}
          download={download}
          controls={<h2 className="text-title-sm">Configuration files</h2>}
          renderActions={(f) => (
            <Button asChild variant="ghost" size="sm" className="border-0! whitespace-nowrap max-md:h-10">
              <Link aria-label={`History for ${f.filename}`} href={fileUrl(uuid, type, f.filename, true)}>
                <History className="size-(--text-14)" />
                History
              </Link>
            </Button>
          )}
          initialSort="Modified"
          columns={[
            {
              label: "Filename",
              value: (f) => f.filename,
              render: (f) => <Link href={fileUrl(uuid, type, f.filename)}>{f.filename}</Link>,
            },
            { label: "Version", value: (f) => f.version, render: (f) => `v${f.version}` },
            { label: "Author", value: (f) => f.author },
            {
              label: "Modified",
              value: (f) => Date.parse(f.created_at),
              render: (f) => <Timestamp value={f.created_at} />,
            },
          ]}
        />
      </ConfigTabs>
    </PageContainer>
  );
}
