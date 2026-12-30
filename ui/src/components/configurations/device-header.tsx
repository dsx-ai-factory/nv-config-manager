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

import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { useRuntimeConfig } from "@/config/runtime";
import type { DeviceMetadata } from "@/types/config-store.types";
import { fileUrl, type FileType } from "./navigation";

export function DeviceHeader({
  uuid,
  device,
  type,
  filename,
  history,
  comparison,
}: {
  uuid: string;
  device?: DeviceMetadata | null;
  type: FileType;
  filename?: string;
  history?: boolean;
  comparison?: string;
}) {
  const { config } = useRuntimeConfig();
  const name = device?.name || uuid;
  // The device page lists the site in its description; file pages have none.
  const title = filename && device?.site ? `${name} - ${device.site}` : name;
  const url = device?.device_url || device?.nautobot_url;
  const description = [device?.site, device?.role, device?.platform, device?.rack].filter(Boolean).join(" · ");
  return (
    <>
      <nav
        aria-label="Breadcrumb"
        className="flex flex-wrap gap-2 text-body-regular-sm text-secondary [overflow-wrap:anywhere] [&_a]:text-[var(--app-link)] [&_a:hover]:underline"
      >
        <Link href={`/configs?file_type=${type}`}>Configurations</Link> <span aria-hidden>/</span>
        {filename ? (
          <>
            <Link href={fileUrl(uuid, type)}>{name}</Link> <span aria-hidden>/</span>
            {history ? (
              <>
                <Link href={fileUrl(uuid, type, filename)}>{filename}</Link> <span aria-hidden>/</span>{" "}
                {comparison ? (
                  <>
                    <Link href={fileUrl(uuid, type, filename, true)}>Version history</Link> <span aria-hidden>/</span> {comparison}
                  </>
                ) : (
                  "History"
                )}
              </>
            ) : (
              filename
            )}
          </>
        ) : (
          name
        )}
      </nav>
      <PageHeader
        headingClassName="max-md:text-[24px]! max-md:leading-8!"
        title={comparison ? filename : title}
        descriptionAs="div"
        description={
          comparison
            ? `${title} · ${type === "backup" ? "Backup" : "Intended"}`
            : filename
              ? undefined
              : (
                  <>
                    {description && <p>{description}</p>}
                    <p className="mt-1">
                      UUID:{" "}
                      <code className="rounded-sm bg-surface-sunken px-density-xs py-density-xxs text-mono-sm">
                        {uuid}
                      </code>
                    </p>
                  </>
                )
        }
        actions={
          !comparison &&
          url &&
          /^https?:\/\//i.test(url) && (
            <Button size="sm" variant="outline" asChild>
              <a href={url} target="_blank" rel="noopener noreferrer">
                View in {config?.dcimDisplayName || "DCIM"} <ArrowUpRight className="size-(--text-14)" />
              </a>
            </Button>
          )
        }
      />
    </>
  );
}
