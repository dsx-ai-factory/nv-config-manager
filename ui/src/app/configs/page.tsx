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

import { useState, useEffect } from "react";
import Link from "next/link";
import { ChevronRight, Loader2, Search, Trash2 } from "lucide-react";
import { ConfigTable } from "@/components/configurations/config-table";
import { ConfigTabs, fileUrl, Timestamp, useFileType } from "@/components/configurations/navigation";
import { PageContainer } from "@/components/layout/page-container";
import { PageHeader } from "@/components/layout/page-header";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useToast } from "@/components/ui/use-toast";
import { useRuntimeConfig } from "@/config/runtime";
import { deleteDevice, searchDevices, fetchDeviceConfigs } from "@/lib/config-store-api";
import { downloadConfigsAsZip, type ConfigForDownload } from "@/lib/download-config";
import type { DeviceWithLatestConfig } from "@/types/config-store.types";

const limit = 100;

function TruncatedText({ text }: { text: string }) {
  return (
    <span className="block truncate" title={text}>
      {text}
    </span>
  );
}

export default function ConfigsPage() {
  const { config, isLoading: configLoading, isError: configError } = useRuntimeConfig();
  const { toast } = useToast();
  const [deleteTarget, setDeleteTarget] = useState<DeviceWithLatestConfig | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const type = useFileType();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<{ fileType: typeof type; devices: DeviceWithLatestConfig[] }>({
    fileType: type,
    devices: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Error>();
  const [slowRequest, setSlowRequest] = useState(false);
  const [includeInactive, setIncludeInactive] = useState(false);
  const api = config?.configStoreApiUrl;
  const filter = query.trim();
  const pending = configLoading || (!!api && loading);

  useEffect(() => {
    if (!api) return;
    const controller = new AbortController();
    const { signal } = controller;
    setLoading(true);
    setError(undefined);
    setSlowRequest(false);

    let spinner: ReturnType<typeof setTimeout>;
    const timer = setTimeout(async () => {
      spinner = setTimeout(() => setSlowRequest(true), 300);
      try {
        const devices = await searchDevices(api, filter, limit, type, includeInactive, signal);
        if (!signal.aborted) setResults({ fileType: type, devices });
      } catch (err) {
        if (!signal.aborted) {
          setError(err instanceof Error ? err : new Error("Failed to load devices"));
          setResults({ fileType: type, devices: [] });
        }
      } finally {
        clearTimeout(spinner);
        if (!signal.aborted) setLoading(false);
      }
    }, 300);

    return () => {
      clearTimeout(timer);
      clearTimeout(spinner);
      controller.abort();
    };
  }, [api, filter, type, includeInactive]);

  // Preview local matches while searching, but never reuse results from the other tab.
  const loaded = results.fileType === type ? results.devices : [];
  // Multiple files can share the latest timestamp for a device.
  const devices = new Map(loaded.map((row) => [row.uuid, row]));
  const needle = filter.toLowerCase();
  const rows = [...devices.values()].filter((row) => {
    // Without the name cache the API can fall back to an unfiltered list.
    const matches = row.name.toLowerCase().includes(needle);
    return matches && (includeInactive || row.active);
  });

  const canDelete =
    !!deleteTarget &&
    !pending &&
    !error &&
    !configError &&
    devices.get(deleteTarget.uuid)?.active === false;

  async function confirmDelete() {
    if (!api || !deleteTarget || !canDelete || deleting) return;
    setDeleting(true);
    try {
      const result = await deleteDevice(api, deleteTarget.uuid);
      setResults((current) => ({
        ...current,
        devices: current.devices.filter((row) => row.uuid !== deleteTarget.uuid),
      }));
      toast({ title: "Device configs deleted", description: result.message });
    } catch (err) {
      toast({
        title: "Delete failed",
        description: err instanceof Error ? err.message : "Failed to delete device configs.",
        variant: "destructive",
      });
    } finally {
      setDeleting(false);
      setDeleteTarget(null);
    }
  }

  async function download(devices: DeviceWithLatestConfig[]) {
    if (!api || downloading) return;
    setDownloading(true);
    try {
      const files: ConfigForDownload[] = [];
      for (const device of devices) {
        const configs = await fetchDeviceConfigs(api, device.uuid, type);
        const duplicate = devices.some((other) => other.name === device.name && other.uuid !== device.uuid);
        for (const file of configs)
          files.push({
            filename: file.filename,
            content: file.content,
            deviceName: duplicate ? `${device.name}-${device.uuid}` : device.name,
          });
      }
      if (!files.length) throw new Error("No configuration files found for the displayed devices.");
      await downloadConfigsAsZip(files);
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
      <PageHeader
        title="Device configurations"
        headingClassName="max-md:text-[22px]! max-md:leading-7!"
        description="Browse the latest stored configurations by device."
        descriptionClassName="hidden md:block"
      />
      <ConfigTabs type={type}>
        {api && configError && (
          <p role="status" className="mb-2 text-body-regular-sm text-secondary">
            Using the last known Config Store URL. Deletion is disabled until runtime configuration refreshes.
          </p>
        )}
        <ConfigTable<DeviceWithLatestConfig>
          key={type}
          items="devices"
          rows={rows}
          id={(d) => d.uuid}
          loading={pending}
          error={api ? error : configError}
          downloading={downloading}
          download={download}
          isMuted={(d) => d.active === false}
          renderActions={(d) => (
            <div className="grid grid-cols-2 place-items-center gap-1 max-md:h-10 max-md:w-21">
              <ChevronRight aria-hidden className="size-(--text-16) text-secondary" />
              {d.active === false && (
                <TooltipProvider>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="w-7 px-0 text-feedback-danger enabled:hover:bg-feedback-danger-subtle-hover max-md:size-10"
                        aria-label={`Delete configurations for ${d.name}`}
                        disabled={pending || deleting || !!configError}
                        onClick={() => setDeleteTarget(d)}
                      >
                        <Trash2 className="size-(--text-16)" />
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="left">Delete device configurations</TooltipContent>
                  </Tooltip>
                </TooltipProvider>
              )}
            </div>
          )}
          controls={
            <>
              <div className="relative min-w-0 md:w-[340px]">
                <span className="pointer-events-none absolute top-1/2 left-3 z-10 -translate-y-1/2 text-secondary">
                  {configLoading || (loading && slowRequest) ? (
                    <span role="status">
                      <Loader2 aria-hidden className="size-(--text-16) animate-spin" />
                      <span className="sr-only">Loading devices...</span>
                    </span>
                  ) : (
                    <Search aria-hidden className="size-(--text-16)" />
                  )}
                </span>
                <Input
                  type="search"
                  aria-label="Search devices"
                  placeholder="Search devices"
                  className="[&_input]:pl-8!"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <NativeSelect
                aria-label="Device status"
                className="md:w-44"
                sideOffset={8}
                dismissible={false}
                items={[
                  { value: "active", children: "Active devices" },
                  { value: "all", children: "All devices" },
                ]}
                value={includeInactive ? "all" : "active"}
                onValueChange={(value) => setIncludeInactive(value === "all")}
              />
            </>
          }
          columns={[
            {
              label: "Device",
              className: "md:w-1/5",
              value: (d) => d.name,
              render: (d) => (
                <div className="flex flex-wrap items-center gap-2 xl:flex-nowrap">
                  <Link
                    className={d.active === false ? "min-w-0" : "min-w-0 md:truncate"}
                    href={fileUrl(d.uuid, type)}
                    title={d.name}
                  >
                    {d.name}
                  </Link>
                  {d.active === false && (
                    <Badge variant="outline" className="border-accent-gray bg-transparent font-regular text-primary">
                      Inactive
                    </Badge>
                  )}
                </div>
              ),
            },
            { label: "Site", className: "md:w-24 lg:w-[8%] lg:max-xl:px-1", value: (d) => d.site },
            {
              label: "Last updated",
              className: "text-balance md:w-28 lg:w-[14%]",
              value: (d) => d.latest_update,
              render: (d) => <Timestamp value={d.latest_update} />,
            },
            {
              label: "Author",
              className: "min-w-0 md:w-1/6 lg:w-1/5",
              render: (d) => <TruncatedText text={d.latest_author} />,
            },
            {
              label: "Latest change",
              className: "min-w-0 text-secondary",
              render: (d) => <TruncatedText text={d.latest_message} />,
            },
          ]}
        />
        {!pending && !error && loaded.length >= limit && (
          <p className="mt-2 text-body-regular-sm text-secondary">
            Results are limited to {limit} devices. Narrow your search to find other devices.
          </p>
        )}
      </ConfigTabs>
      <Dialog
        open={!!deleteTarget}
        onOpenChange={(open) => {
          if (!open && !deleting) setDeleteTarget(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Permanently Delete Device Configs?</DialogTitle>
            <DialogDescription className="wrap-anywhere">
              This will permanently delete all intended and backup configurations and their version history
              for <strong>{deleteTarget?.name}</strong> ({deleteTarget?.uuid}). This action
              cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" disabled={deleting} onClick={() => setDeleteTarget(null)}>
              Cancel
            </Button>
            <Button variant="destructive" disabled={deleting || !canDelete} onClick={confirmDelete}>
              {deleting ? "Deleting…" : "Delete Permanently"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </PageContainer>
  );
}
