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

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Download, FileCode2, GitCompare, Info, TriangleAlert } from "lucide-react";
import { PageContainer } from "@/components/layout/page-container";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { CodeBlock } from "@/components/ui/code-block";
import { Table, TableHead, TableHeader, TableBody, TableRow, TableCell } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useToast } from "@/components/ui/use-toast";
import { useRuntimeConfig } from "@/config/runtime";
import { fetchConfigFile, useConfigFile, useDeviceConfigs, useConfigVersions } from "@/lib/config-store-api";
import { downloadConfigFile } from "@/lib/download-config";
import { cn, formatDate } from "@/lib/utils";
import type { ConfigFile, ConfigVersion } from "@/types/config-store.types";
import { DeviceHeader } from "./device-header";
import { fileUrl, openRow, useFileType } from "./navigation";
import { Comparison, ComparisonSkeleton } from "./comparison";
import { ErrorCard } from "./error-card";
import { configTableStyles } from "./config-table";

// The shared configuration table plus a leading checkbox column.
const versionTableStyles = {
  table: cn(configTableStyles.table, "[&_input]:align-middle"),
  head: cn(configTableStyles.head, "first:pr-0 md:first:w-[34px]"),
  row: cn(
    configTableStyles.row,
    "aria-selected:bg-[var(--app-accent-subtle)] max-md:grid-cols-[18px_repeat(2,minmax(0,1fr))]",
  ),
  cell: cn(
    configTableStyles.cell,
    "md:first:w-[34px] md:first:pr-0 max-md:col-[2/-1] max-md:first:col-[1]",
    "last:max-w-none md:last:w-1/3 xl:whitespace-nowrap xl:last:w-full",
  ),
};

// Only the names are shown, but the response holds every file's contents, so
// reuse the list that the device page loaded instead of requesting it again.
const reuseFileList = { revalidateIfStale: false, revalidateOnFocus: false, revalidateOnReconnect: false };

type FileParams = { uuid: string; filename: string };
export type FilePageProps = { params: Promise<FileParams> };

function comparedVersions(params: URLSearchParams | null): [number, number] | undefined {
  const [from, to] = ["from_version", "to_version"].map((key) => Number(params?.get(key))).sort((a, b) => a - b);
  return Number.isInteger(from) && Number.isInteger(to) && from > 0 && from !== to ? [from, to] : undefined;
}

export function FileView(props: FileParams & { history?: boolean }) {
  const type = useFileType();
  const uuid = decodeURIComponent(props.uuid);
  const filename = decodeURIComponent(props.filename);
  return (
    <PageContainer as="main" className="flex flex-col gap-4">
      <FilePanel key={fileUrl(uuid, type, filename)} {...{ uuid, filename, type }} history={props.history} />
    </PageContainer>
  );
}

function FilePanel({
  uuid,
  filename,
  history = false,
  type,
}: FileParams & { history?: boolean; type: ConfigFile["file_type"] }) {
  const params = useSearchParams();
  const version = history ? undefined : Number(params?.get("version")) || undefined;
  const { config, isError } = useRuntimeConfig();
  const file = useConfigFile(history ? null : uuid, filename, type, version);
  const revisions = useConfigVersions(uuid, filename, type);
  // The URL holds the open comparison, so Back, refresh and shared links work.
  const compared = history ? comparedVersions(params) : undefined;
  // Comparisons have no file list.
  const files = useDeviceConfigs(compared ? null : uuid, type, reuseFileList);
  const [picked, setSelected] = useState<number[]>(compared ?? []);
  const [downloading, setDownloading] = useState(false);
  const { toast } = useToast();
  const router = useRouter();

  const device = file.data?.device ?? revisions.data?.device ?? files.data?.[0]?.device;
  const url = fileUrl(uuid, type, filename);
  const historyUrl = fileUrl(uuid, type, filename, true);
  // The file page still works without its versions.
  const { error: loadError, isLoading } = history ? revisions : file;
  const error = isError || loadError;
  const pending = !config || isLoading;
  const pairLabel = ([from, to]: number[]) => `Compare v${from} → v${to}`;
  const comparisonUrl = (from: number, to: number) => `${historyUrl}&from_version=${from}&to_version=${to}`;
  const versions = revisions.data?.versions ?? [];
  // A comparison link can name versions that are not listed, which could not be unchecked.
  const selected = picked.filter((v) => versions.some(({ version }) => version === v));
  const pair = selected.length === 2 ? pairLabel(selected) : undefined;

  async function download() {
    if (!config || downloading) return;
    setDownloading(true);
    try {
      // The history page has no contents loaded, so get the latest version.
      const { content } = file.data ?? (await fetchConfigFile(config.configStoreApiUrl, uuid, filename, type));
      downloadConfigFile(content, `${device?.name ?? uuid}_${filename}`);
    } catch (err) {
      toast({
        title: "Download failed",
        description: err instanceof Error ? err.message : "Could not download the file.",
        variant: "destructive",
      });
    } finally {
      setDownloading(false);
    }
  }

  return (
    <>
      <DeviceHeader
        {...{ uuid, device, type, filename, history }}
        comparison={compared && pairLabel(compared)}
      />
      {compared && (
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <span
                tabIndex={0}
                className="inline-flex w-fit max-w-full cursor-default items-center gap-1.5 text-body-regular-md text-secondary"
              >
                <Info aria-hidden className="size-(--text-16) shrink-0" />
                Stored versions, not a live device diff
              </span>
            </TooltipTrigger>
            <TooltipContent align="start" className="max-w-[min(24rem,calc(100vw-2.5rem))]">
              Diffs only the two selected Config Store versions, not the running device configuration. To
              compare against the live device, run the Configuration Diff workflow.
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      )}
      {error ? (
        <ErrorCard title={history ? "Error Loading History" : "Error Loading Config"}>{error.message}</ErrorCard>
      ) : pending && compared ? (
        <ComparisonSkeleton />
      ) : pending ? (
        <p role="status">{history ? "Loading version history..." : "Loading config file..."}</p>
      ) : compared ? (
        <Comparison
          {...{ uuid, filename, type, versions }}
          from={compared[0]}
          to={compared[1]}
          onChange={(from, to) => {
            setSelected([from, to]);
            // Replace, so Back returns to the version list in one step.
            router.replace(comparisonUrl(from, to), { scroll: false });
          }}
        />
      ) : (
        <Card className="grid min-w-0 overflow-hidden rounded-md shadow-none text-body-regular-sm md:grid-cols-[240px_minmax(0,1fr)]">
          <nav
            aria-label="Configuration files"
            className="flex flex-wrap gap-1 border-b border-base bg-surface-sunken p-2 text-body-regular-md md:flex-col md:flex-nowrap md:border-r md:border-b-0"
          >
            <strong className="hidden p-2 text-body-bold-sm text-secondary md:block">Files</strong>
            {files.data?.map((f) => (
              <Link
                key={f.filename}
                href={fileUrl(uuid, type, f.filename)}
                aria-current={filename === f.filename ? "page" : undefined}
                className="flex min-w-0 items-center gap-2 rounded-sm p-2 text-mono-md text-secondary [overflow-wrap:anywhere] hover:bg-interaction-hover aria-[current=page]:bg-[var(--app-accent-subtle)] aria-[current=page]:text-[var(--app-link)]"
              >
                <FileCode2 className="size-(--text-16) shrink-0" />
                {f.filename}
              </Link>
            ))}
            {files.error && (
              <span role="alert" className="p-2 text-feedback-danger">
                Could not load file list.
              </span>
            )}
          </nav>
          <div className="min-w-0 [overflow-wrap:anywhere]">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-base px-4 py-3">
              <h2 className="text-title-sm">{filename}</h2>
              <Button
                variant="outline"
                size="sm"
                disabled={downloading || (history ? !versions.length : !file.data)}
                onClick={() => void download()}
              >
                <Download className="size-(--text-14) -translate-y-px" />
                Download
              </Button>
            </div>
            <nav
              aria-label="File view"
              className="flex border-b border-base text-body-regular-md text-secondary [&_a]:px-4 [&_a]:py-3 [&_a[aria-current]]:border-b-2 [&_a[aria-current]]:border-[var(--color-brand)] [&_a[aria-current]]:font-bold [&_a[aria-current]]:text-primary"
            >
              <Link href={url} aria-current={!history ? "page" : undefined}>
                File content
              </Link>
              <Link href={historyUrl} aria-current={history ? "page" : undefined}>
                Version history
              </Link>
            </nav>
            {history ? (
              <VersionList
                {...{ versions, selected, setSelected, url, pair }}
                compare={() => router.push(comparisonUrl(selected[0], selected[1]))}
              />
            ) : file.data ? (
              <FileContent
                file={file.data}
                filename={filename}
                historic={!!version && version !== versions[0]?.version}
                url={url}
              />
            ) : (
              <p className="p-4">Config Not Found</p>
            )}
          </div>
        </Card>
      )}
    </>
  );
}

function FileContent({
  file,
  filename,
  historic,
  url,
}: {
  file: ConfigFile;
  filename: string;
  historic: boolean;
  url: string;
}) {
  return (
    <>
      {historic && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-feedback-warning bg-feedback-warning px-4 py-2 text-primary">
          <span className="flex items-center gap-2">
            <TriangleAlert aria-hidden className="size-(--text-16) shrink-0 text-feedback-warning" />
            Viewing historical version v{file.version}
          </span>
          <Link href={url} className="font-bold underline">
            View latest
          </Link>
        </div>
      )}
      <details open className="border-b border-base px-4 py-3 text-body-regular-md">
        <summary className="cursor-pointer">
          Version details <Badge variant="outline">v{file.version}</Badge>{" "}
          {!historic && <span className="text-secondary">(latest)</span>}
        </summary>
        <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-2 [&_div]:flex [&_div]:gap-1.5 [&_dt]:shrink-0 [&_dt]:text-secondary">
          <div>
            <dt>Author</dt>
            <dd>{file.author}</dd>
          </div>
          <div>
            <dt>Modified</dt>
            <dd>{formatDate(file.created_at)}</dd>
          </div>
          <div>
            <dt>Hash</dt>
            <dd>
              <code title={file.content_hash}>{file.content_hash.slice(0, 12)}…</code>
            </dd>
          </div>
          {file.commit_message && (
            <div className="w-full max-md:flex-col">
              <dt>Commit message</dt>
              <dd className="min-w-0">
                <CommitMessage key={file.id} text={file.commit_message} />
              </dd>
            </div>
          )}
        </dl>
      </details>
      <CodeBlock
        key={file.id}
        code={file.content}
        filename={filename}
        showSummary
        className="rounded-none border-0"
      />
    </>
  );
}

function CommitMessage({ text }: { text: string }) {
  const ref = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [truncated, setTruncated] = useState(false);

  // Offer the toggle only when the clamp hides text at the current width.
  useEffect(() => {
    const element = ref.current;
    if (!element || expanded) return;
    const measure = () => {
      // A collapsed section has no height, so keep the last measurement.
      if (element.clientHeight) setTruncated(element.scrollHeight > element.clientHeight);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [expanded]);

  return (
    <>
      <p ref={ref} className={expanded ? undefined : "line-clamp-2"}>
        {text}
      </p>
      {truncated && (
        <button
          type="button"
          className="cursor-pointer text-[var(--app-link)]"
          aria-expanded={expanded}
          aria-label={expanded ? "Show less of commit message" : "Show more of commit message"}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Show less" : "Show more"}
        </button>
      )}
    </>
  );
}

function VersionList({
  versions,
  selected,
  setSelected,
  url,
  pair,
  compare,
}: {
  versions: ConfigVersion[];
  selected: number[];
  setSelected: (values: number[]) => void;
  url: string;
  pair?: string;
  compare: () => void;
}) {
  if (!versions.length) return <p className="p-4">No version history available</p>;
  return (
    <section aria-label="Stored versions">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <span role="status" className="text-secondary">
          {pair
            ? "2 versions selected"
            : selected.length
              ? "Select one more version"
              : "Select two versions to compare"}
        </span>
        <div className="flex items-center gap-2">
          {!!selected.length && (
            <button className="cursor-pointer text-[var(--app-link)]" onClick={() => setSelected([])}>
              Clear
            </button>
          )}
          <Button size="sm" disabled={!pair} variant={pair ? "default" : "outline"} onClick={compare}>
            <GitCompare className="size-(--text-16)" />
            {pair ?? "Compare"}
          </Button>
        </div>
      </div>
      <Table className={versionTableStyles.table}>
        <TableHeader className="max-md:hidden">
          <TableRow>
            {["Select", "Version", "Modified", "Author", "Commit message"].map((h) => (
              <TableHead className={versionTableStyles.head} key={h}>
                {h === "Select" ? <span className="sr-only">{h}</span> : h}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody className="max-md:block">
          {versions.map(({ version, created_at, author, commit_message }, i) => {
            const checked = selected.includes(version);
            return (
              <TableRow
                key={version}
                className={versionTableStyles.row}
                aria-selected={checked}
                onClick={openRow}
              >
                <TableCell className={versionTableStyles.cell}>
                  <Checkbox
                    aria-label={`Select v${version}`}
                    checked={checked}
                    disabled={!!pair && !checked}
                    onCheckedChange={(value) =>
                      setSelected(
                        value
                          ? [...selected, version].sort((a, b) => a - b)
                          : selected.filter((v) => v !== version),
                      )
                    }
                  />
                </TableCell>
                <TableCell className={versionTableStyles.cell}>
                  <Link className="text-[var(--app-link)]" href={url + "&version=" + version}>
                    v{version}
                  </Link>{" "}
                  {i === 0 && <Badge variant="secondary">Latest</Badge>}
                </TableCell>
                <TableCell className={versionTableStyles.cell} data-label="Modified">
                  {formatDate(created_at)}
                </TableCell>
                <TableCell className={versionTableStyles.cell} data-label="Author">
                  {author}
                </TableCell>
                <TableCell className={versionTableStyles.cell} data-label="Commit message">
                  {/* Zero width with a full minimum fills the cell without widening the column. */}
                  <span className="block truncate md:w-0 md:min-w-full" title={commit_message}>
                    {commit_message}
                  </span>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <div className="border-t border-base px-4 py-3 text-secondary">
        {versions.length} stored {versions.length === 1 ? "version" : "versions"}
        {versions.length >= 100 ? " shown" : ""}
      </div>
    </section>
  );
}
