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

import { useMemo } from "react";
import Link from "next/link";
import { Diff, parseDiff } from "react-diff-view";
import "react-diff-view/style/index.css";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/native-select";
import { useConfigDiff } from "@/lib/config-store-api";
import { cn, formatDate } from "@/lib/utils";
import type { ConfigVersion, DiffResponse } from "@/types/config-store.types";
import { ErrorCard } from "./error-card";
import { fileUrl, type FileType } from "./navigation";

type VersionPair = {
  versions: ConfigVersion[];
  from: number;
  to: number;
  onChange: (from: number, to: number) => void;
};

export function Comparison({
  uuid,
  filename,
  type,
  ...pair
}: VersionPair & { uuid: string; filename: string; type: FileType }) {
  const { data, error, isLoading, mutate } = useConfigDiff(uuid, filename, pair.from, pair.to, type);
  const loaded = data?.from_version === pair.from && data.to_version === pair.to;
  if (error?.status === 404 && !loaded)
    return (
      <ErrorCard title="One or both of these versions don’t exist.">
        <Link href={fileUrl(uuid, type, filename, true)} className="text-[var(--app-link)] underline">
          Choose from version history
        </Link>
      </ErrorCard>
    );
  if (error && !loaded)
    return (
      <ErrorCard title="Could not compare versions.">
        <Button size="sm" variant="outline" onClick={() => void mutate()}>
          Retry
        </Button>
      </ErrorCard>
    );
  if (!data) return <p role="status">Loading comparison…</p>;
  return <DiffPanel data={data} loading={isLoading} {...pair} />;
}

function DiffPanel({
  data,
  loading,
  versions,
  from,
  to,
  onChange,
}: VersionPair & { data: DiffResponse; loading: boolean }) {
  const stats = data.diff_stats;
  const sameLength = stats.from_lines === stats.to_lines;
  const hunks = useMemo(() => {
    if (!data.diff) return [];
    try {
      const parsed = parseDiff(data.diff)[0]?.hunks;
      return parsed?.length ? parsed : null;
    } catch {
      return null;
    }
  }, [data]);

  return (
    <>
      {/* Stays visible while scrolling, after the version pickers have left the screen. */}
      <div
        role="group"
        aria-label="Comparison summary"
        className="sticky top-[52px] z-10 flex flex-wrap items-center gap-x-4 gap-y-1 bg-[var(--app-page)] py-1 text-body-regular-sm"
      >
        <strong className="text-body-bold-md">
          v{from} → v{to}
        </strong>
        <dl className={cn("flex flex-wrap gap-x-4 gap-y-1", loading && "opacity-50")}>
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
      <Card className="min-w-0 overflow-hidden rounded-md shadow-none">
        <section
          aria-label="Configuration comparison"
          aria-busy={loading}
          className="diff-light overflow-x-auto text-body-regular-sm"
        >
          {/* On phones, columns keep a readable width and scroll sideways with their headers. */}
          <div className="max-md:min-w-160">
            <div className="grid grid-cols-2 border-b border-base bg-surface-sunken">
              {[from, to].map((selected, i) => {
                const v = versions.find(({ version }) => version === selected);
                return (
                  <div
                    key={i}
                    className="flex flex-wrap content-start items-center justify-between gap-2 border-base p-3 [overflow-wrap:anywhere] last:border-l"
                  >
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
            <div className={loading ? "opacity-50" : undefined}>
              {!hunks ? (
                <pre className="overflow-auto p-4">{data.diff}</pre>
              ) : !hunks.length ? (
                <p className="p-4">No differences to display</p>
              ) : (
                // Only the changed sections and their nearby lines, with a rule where lines are skipped.
                <div className="text-mono-sm leading-6 [&_.diff-code]:[overflow-wrap:anywhere] [&_.diff-code]:[word-break:normal] [&_.diff-code]:py-1 [&_.diff-gutter]:py-1 [&_.diff-code]:px-2 [&_.diff-code-insert]:before:content-['+_'] [&_.diff-code-delete]:before:content-['−_'] [&_.diff-hunk+.diff-hunk]:border-t [&_.diff-hunk+.diff-hunk]:border-base">
                  <Diff viewType="split" diffType="modify" hunks={hunks} />
                </div>
              )}
            </div>
          </div>
        </section>
      </Card>
    </>
  );
}
