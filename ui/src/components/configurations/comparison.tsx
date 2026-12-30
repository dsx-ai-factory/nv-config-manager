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

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Diff, parseDiff } from "react-diff-view";
import "react-diff-view/style/index.css";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { LoadingSpinner } from "@/components/ui/loading-spinner";
import { NativeSelect } from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { useConfigDiff } from "@/lib/config-store-api";
import { cn, formatDate } from "@/lib/utils";
import type { ConfigVersion, DiffResponse } from "@/types/config-store.types";
import { fileUrl, type FileType } from "./navigation";
import { ErrorCard, RetryButton } from "./status-panel";

type VersionPair = {
  versions: ConfigVersion[];
  from: number;
  to: number;
  onChange: (from: number, to: number) => void;
};

const cardStyle = "min-w-0 overflow-hidden rounded-md shadow-none";
const summaryStyle = "flex min-h-8 flex-wrap items-center gap-x-4 gap-y-1 py-1 text-body-regular-sm";
const columnsStyle = "max-md:min-w-160";
const headerRowStyle = "grid grid-cols-2 border-b border-base";
const headerStyle =
  "flex flex-wrap content-start items-center justify-between gap-2 border-base p-3 [overflow-wrap:anywhere] last:border-l last:border-l-[var(--app-border-strong)]";

/** True once `active` has lasted 300 ms, so quick loads do not flicker. */
function useLasting(active: boolean) {
  const [lasting, setLasting] = useState(false);
  useEffect(() => {
    if (!active) return;
    const timer = setTimeout(() => setLasting(true), 300);
    return () => {
      clearTimeout(timer);
      setLasting(false);
    };
  }, [active]);
  return active && lasting;
}

export function ComparisonSkeleton() {
  return (
    <>
      <p role="status" className={cn(summaryStyle, "text-secondary")}>
        Loading comparison…
      </p>
      <Card aria-hidden className={cn(cardStyle, "overflow-x-auto text-body-regular-sm")}>
        <div className={columnsStyle}>
          <div className={headerRowStyle}>
            {[0, 1].map((column) => (
              <div key={column} className={headerStyle}>
                <Skeleton className="h-7 w-24" />
                <Skeleton className="h-4 w-48" />
              </div>
            ))}
          </div>
          <div className="grid grid-cols-2">
            {[0, 1].map((column) => (
              <div key={column} className="flex flex-col gap-3 p-3">
                {["w-1/2", "w-2/3", "w-1/3", "w-3/5", "w-2/5", "w-1/2"].map((width, row) => (
                  <Skeleton key={row} className={cn("h-4", width)} />
                ))}
              </div>
            ))}
          </div>
        </div>
      </Card>
    </>
  );
}

export function Comparison({
  uuid,
  filename,
  type,
  versions,
  from,
  to,
  onChange,
}: VersionPair & { uuid: string; filename: string; type: FileType }) {
  const { data, error, mutate } = useConfigDiff(uuid, filename, from, to, type);
  const loaded = data?.from_version === from && data.to_version === to;
  const failed = Boolean(error) && !loaded;
  const loading = !failed && !loaded;
  const showLoading = useLasting(loading && Boolean(data));

  if (!data && !failed) return <ComparisonSkeleton />;
  return (
    <>
      {data && !failed && <Summary data={data} dimmed={showLoading} />}
      <Card className={cardStyle}>
        <section
          aria-label="Configuration comparison"
          aria-busy={loading}
          className="diff-light overflow-x-auto text-body-regular-sm"
        >
          <div className={columnsStyle}>
            <div className={cn(headerRowStyle, "bg-surface-sunken")}>
              {[from, to].map((selected, i) => {
                const v = versions.find(({ version }) => version === selected);
                return (
                  <div key={i} className={headerStyle}>
                    <NativeSelect
                      aria-label={i ? "Newer version" : "Older version"}
                      size="small"
                      className="w-24"
                      dismissible={false}
                      value={String(selected)}
                      renderValue={() => `v${selected}`}
                      items={versions.map(({ version, created_at }) => ({
                        value: String(version),
                        children: `v${version} · ${new Date(created_at).toLocaleDateString()}`,
                        // Keep the older version on the left.
                        disabled: i ? version <= from : version >= to,
                      }))}
                      onValueChange={(next) => (i ? onChange(from, Number(next)) : onChange(Number(next), to))}
                    />
                    {v && (
                      <span className="text-secondary">
                        {v.author} · {formatDate(v.created_at)}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
            {data && !failed && (
              <div className="relative min-h-14">
                {showLoading && (
                  <div
                    role="status"
                    className="pointer-events-none absolute inset-x-3 top-3 z-1 flex md:justify-center"
                  >
                    <span className="sticky left-3 flex items-center gap-2 rounded-md border border-base bg-surface-base px-3 py-1 shadow-md">
                      <LoadingSpinner inline />
                      Loading v{from} → v{to}…
                    </span>
                  </div>
                )}
                <div className={showLoading ? "opacity-50" : undefined}>
                  <DiffLines diff={data.diff} />
                </div>
              </div>
            )}
          </div>
        </section>
      </Card>
      {failed &&
        (error?.status === 404 ? (
          <ErrorCard
            title="One or both of these versions don’t exist"
            action={
              <Button asChild size="sm" variant="outline">
                <Link href={fileUrl(uuid, type, filename, true)}>Choose from version history</Link>
              </Button>
            }
          />
        ) : (
          <ErrorCard
            title="We couldn’t compare these versions"
            description="Try again in a moment."
            action={<RetryButton retry={mutate} />}
          />
        ))}
    </>
  );
}

function Summary({ data, dimmed }: { data: DiffResponse; dimmed: boolean }) {
  const stats = data.diff_stats;
  const sameLength = stats.from_lines === stats.to_lines;
  return (
    <div
      role="group"
      aria-label="Comparison summary"
      className={cn(summaryStyle, "sticky top-[52px] z-10 bg-[var(--app-page)]")}
    >
      <strong className="text-body-bold-md">
        v{data.from_version} → v{data.to_version}
      </strong>
      <dl className={cn("flex flex-wrap gap-x-4 gap-y-1", dimmed && "opacity-50")}>
        {[
          {
            label: "Total lines",
            value: sameLength ? stats.to_lines : `${stats.from_lines} → ${stats.to_lines}`,
            note: sameLength && "(same)",
          },
          { label: "Additions", value: `+${stats.additions}`, color: "text-feedback-success" },
          { label: "Deletions", value: `−${stats.deletions}`, color: "text-feedback-danger" },
        ].map(({ label, value, color, note }) => (
          <div key={label} className="flex items-center gap-1.5">
            <dt className="text-secondary">{label}</dt>
            <dd>
              <span className={cn("text-body-bold-md", color)}>{value}</span>
              {note && <span className="text-secondary"> {note}</span>}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function DiffLines({ diff }: Pick<DiffResponse, "diff">) {
  const hunks = useMemo(() => {
    if (!diff) return [];
    try {
      // Zip, so runs of changed lines sit side by side instead of all old lines, then all new.
      const parsed = parseDiff(diff, { nearbySequences: "zip" })[0]?.hunks;
      return parsed?.length ? parsed : null;
    } catch {
      return null;
    }
  }, [diff]);

  if (!hunks) return <pre className="overflow-auto p-4">{diff}</pre>;
  if (!hunks.length) return <p className="p-4">No differences to display</p>;
  return (
    <div className="text-mono-sm leading-6 [&_.diff-code]:[overflow-wrap:anywhere] [&_.diff-code]:[word-break:normal] [&_.diff-code]:py-1 [&_.diff-gutter]:py-1 [&_.diff-code]:px-2 [&_.diff-code-insert]:before:content-['+_'] [&_.diff-code-delete]:before:content-['−_'] [&_.diff-hunk+.diff-hunk]:border-t [&_.diff-hunk+.diff-hunk]:border-base [&_.diff-line>td:nth-child(3)]:border-l [&_.diff-line>td:nth-child(3)]:border-[var(--app-border-strong)]">
      <Diff viewType="split" diffType="modify" hunks={hunks} />
    </div>
  );
}
