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

import { useState, type ReactNode } from "react";
import { Download, SearchX } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/native-select";
import { Table, TableHeader, TableHead, TableRow, TableBody, TableCell } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { openRow } from "./navigation";
import { RetryButton, StatusPanel } from "./status-panel";

export const configTableStyles = {
  table: cn(
    "max-md:block",
    "[&_a]:border-b [&_a]:border-[var(--app-focus)] [&_a:hover]:text-[var(--app-link)]",
  ),
  head: "h-auto px-3 py-2.5 wrap-anywhere first:pl-4",
  row: cn(
    "cursor-pointer max-md:grid max-md:grid-cols-2 max-md:items-start max-md:gap-2",
    "max-md:border-b max-md:border-base max-md:p-3.5",
  ),
  cell: cn(
    "h-auto text-[13px] leading-[19px] wrap-anywhere last:max-w-lg",
    "md:px-3 md:py-1.5 md:first:pl-4",
    "max-md:block max-md:col-span-full max-md:border-0 max-md:p-0",
    "max-md:data-[label]:before:block max-md:data-[label]:before:content-[attr(data-label)]",
    "max-md:data-[label]:before:text-[12px] max-md:data-[label]:before:text-secondary",
  ),
};

type Column<T> = {
  label: string;
  className?: string;
  value?: (row: T) => string | number;
  render?: (row: T) => ReactNode;
};

type ConfigTableProps<T> = {
  items: "devices" | "files";
  rows: T[];
  id: (row: T) => string;
  columns: Column<T>[];
  isMuted?: (row: T) => boolean;
  renderActions?: (row: T) => ReactNode;
  initialSort?: string;
  controls?: ReactNode;

  loading: boolean;
  error?: Error;
  retry?: () => Promise<unknown>;
  downloading: boolean;
  download: (rows: T[]) => void;
};

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

export function ConfigTable<T>({
  items,
  rows,
  id,
  columns,
  isMuted,
  renderActions,
  initialSort,
  controls,
  loading,
  error,
  retry,
  downloading,
  download,
}: ConfigTableProps<T>) {
  const [sort, setSort] = useState(initialSort ? { label: initialSort, desc: true } : null);

  const value = columns.find((c) => c.label === sort?.label)?.value;
  const sorted =
    sort && value
      ? [...rows].sort((a, b) => {
          const x = value(a),
            y = value(b);
          return (
            (sort.desc ? -1 : 1) *
            (typeof x === "number" && typeof y === "number" ? x - y : collator.compare(String(x), String(y)))
          );
        })
      : rows;

  return (
    <Card className={cn("min-w-0 rounded-md shadow-none text-body-regular-sm", error && "border-feedback-danger")}>
      <div className="rounded-t-md bg-surface-base">
        <div className="app-toolbar flex flex-col gap-2 border-b border-base p-2.5 md:flex-row md:items-center md:px-4 md:py-3">
          {controls}
          <Button
            className={cn("gap-1 max-md:w-full md:ml-auto", items === "devices" && "md:min-w-64")}
            variant="outline"
            disabled={loading || !!error || downloading || !rows.length}
            onClick={() => download(sorted)}
          >
            <Download className="size-(--text-14) -translate-y-px" />
            {downloading ? "Preparing…" : `Download all (${rows.length})`}
          </Button>
        </div>
        {sort && (
          <div className="flex items-center gap-2 whitespace-nowrap border-b border-base px-3 py-1 md:hidden">
            Sort by
            <NativeSelect
              aria-label="Sort by"
              size="small"
              dismissible={false}
              value={sort.label + (sort.desc ? " ↓" : " ↑")}
              items={columns.filter((c) => c.value).flatMap((c) => [c.label + " ↑", c.label + " ↓"])}
              onValueChange={(next) => setSort({ label: next.slice(0, -2), desc: next.endsWith("↓") })}
            />
          </div>
        )}
      </div>
      {error ? (
        <StatusPanel
          error
          headingAs={items === "devices" ? "h2" : "h3"}
          title={items === "devices" ? "We couldn’t load devices" : "We couldn’t load this device’s files"}
          description={items === "files" ? "Try again in a moment." : "Refresh the page to try again."}
          action={retry && <RetryButton retry={retry} />}
        />
      ) : items === "files" && loading ? (
        <div className="p-6 text-center" role="status">
          Loading device configs...
        </div>
      ) : items === "files" && !rows.length ? (
        <StatusPanel
          title="No configuration files found for this device"
          description="Files appear here after a configuration is stored for this device."
        />
      ) : (
        <>
          <Table
            className={cn(configTableStyles.table, items === "devices" && "md:table-fixed")}
            aria-busy={loading}
            aria-label={items === "devices" ? "Devices" : "Configuration files"}
          >
            <TableHeader className="max-md:hidden">
              <TableRow>
                {columns.map(({ label, value, className }) => (
                  <TableHead
                    className={cn(configTableStyles.head, className)}
                    scope="col"
                    key={label}
                    aria-sort={label === sort?.label ? (sort.desc ? "descending" : "ascending") : undefined}
                  >
                    {sort && value ? (
                      <button
                        className="cursor-pointer whitespace-nowrap"
                        onClick={() => setSort({ label, desc: sort.label === label && !sort.desc })}
                      >
                        {label} <span aria-hidden>{label !== sort.label ? "↕" : sort.desc ? "↓" : "↑"}</span>
                      </button>
                    ) : (
                      label
                    )}
                  </TableHead>
                ))}
                {renderActions && (
                  <TableHead scope="col" className={cn(configTableStyles.head, "w-22")}>
                    <span className="sr-only">Actions</span>
                  </TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody className="max-md:block">
              {sorted.map((row) => {
                const actions = renderActions?.(row);
                return (
                  <TableRow
                    key={id(row)}
                    className={cn(
                      configTableStyles.row,
                      isMuted?.(row) && "text-secondary bg-accent-gray-subtle/60 hover:bg-accent-gray-subtle",
                    )}
                    onClick={openRow}
                  >
                    {columns.map((col) => (
                      <TableCell
                        key={col.label}
                        className={cn(
                          configTableStyles.cell,
                          col.className,
                          "max-md:nth-2:col-[1] max-md:nth-3:col-[2]",
                          actions && "max-md:first:row-start-1 max-md:first:pr-24",
                        )}
                        data-label={col.label}
                      >
                        {col.render ? col.render(row) : col.value!(row)}
                      </TableCell>
                    ))}
                    {renderActions && (
                      <TableCell
                        className={cn(
                          configTableStyles.cell,
                          "md:py-0 md:pr-4 max-md:col-[2] max-md:row-start-1 max-md:justify-self-end",
                        )}
                      >
                        {actions}
                      </TableCell>
                    )}
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <div role="status">
            {!loading && !rows.length && (
              <StatusPanel
                headingAs="h2"
                icon={SearchX}
                title="No matching devices"
                description="Try another search or device status."
              />
            )}
          </div>
        </>
      )}
    </Card>
  );
}
