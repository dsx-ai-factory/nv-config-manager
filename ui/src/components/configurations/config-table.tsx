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
import { Download, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { NativeSelect } from "@/components/ui/native-select";
import { Table, TableHeader, TableHead, TableRow, TableBody, TableCell } from "@/components/ui/table";
import { useToast } from "@/components/ui/use-toast";
import { cn } from "@/lib/utils";
import { openRow } from "./navigation";

export const configTableStyles = {
  table: cn(
    "max-md:block [&_input]:align-middle",
    "[&_a]:border-b [&_a]:border-[var(--app-focus)] [&_a:hover]:text-[var(--app-link)]",
  ),
  head: "h-auto px-3 py-2.5 wrap-anywhere first:pr-0 first:pl-4 md:first:w-[34px]",
  row: cn(
    "cursor-pointer aria-selected:bg-[var(--app-accent-subtle)]",
    "max-md:grid max-md:grid-cols-[18px_repeat(2,minmax(0,1fr))] max-md:items-start max-md:gap-2",
    "max-md:border-b max-md:border-base max-md:p-3.5",
  ),
  cell: cn(
    "h-auto text-[13px] leading-[19px] wrap-anywhere last:max-w-lg",
    "md:px-3 md:py-1.5 md:first:w-[34px] md:first:pr-0 md:first:pl-4",
    "max-md:block max-md:col-[2/-1] max-md:first:col-[1] max-md:border-0 max-md:p-0",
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
  renderActions?: (row: T, deselect: () => void) => ReactNode;
  initialSort?: string;
  controls?: ReactNode;

  loading: boolean;
  showLoading?: boolean;
  error?: Error;
  refresh: () => void;
  download: (rows: T[]) => Promise<void>;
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
  showLoading = loading,
  error,
  refresh,
  download,
}: ConfigTableProps<T>) {
  const [sort, setSort] = useState(initialSort ? { label: initialSort, desc: true } : null);
  const [selected, setSelected] = useState(new Map<string, T>());
  const [busy, setBusy] = useState(false);
  const { toast } = useToast();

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
  const length = rows.length;
  const selectedRows = rows.filter((row) => selected.has(id(row)));
  // Keep filtered devices selected. For refreshed files use only current contents.
  const chosen = items === "devices" ? Array.from(selected.values()) : selectedRows;
  const count = chosen.length;
  const filtered = count - selectedRows.length;
  const allVisibleSelected = length > 0 && selectedRows.length === length;
  const selectAllLabel = items === "files" ? "Select all files" : "Select all displayed devices";
  const unavailable = loading || !!error;

  function select(targets: T[], checked: boolean) {
    setSelected((current) => {
      const next = new Map(current);
      for (const row of targets) {
        if (checked) next.set(id(row), row);
        else next.delete(id(row));
      }
      return next;
    });
  }
  async function save() {
    setBusy(true);
    try {
      await download(count ? chosen : sorted);
    } catch (err) {
      toast({
        title: "Download failed",
        description: err instanceof Error ? err.message : "Could not download files.",
        variant: "destructive",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="min-w-0 rounded-md shadow-none text-body-regular-sm">
      <div className="sticky top-[52px] z-10 rounded-t-md bg-surface-base">
        <div className="app-toolbar flex flex-col gap-2 border-b border-base p-2.5 md:flex-row md:items-center md:px-4 md:py-3">
          {controls}
          <div className="flex gap-2 md:ml-auto">
            <Button
              variant="outline"
              className="aspect-square px-0"
              aria-label={`Refresh ${items}`}
              title={`Refresh ${items}`}
              disabled={loading}
              onClick={refresh}
            >
              <RefreshCw className={cn("size-(--text-16)", showLoading && "animate-spin")} />
            </Button>
            {items === "devices" && showLoading && (
              <span className="sr-only" role="status">Loading devices...</span>
            )}
            <Button
              className="flex-1 gap-1 max-[350px]:px-2 md:min-w-64"
              variant={count ? "default" : "outline"}
              title={!unavailable && filtered > 0 ? `${filtered} hidden by filters` : undefined}
              disabled={unavailable || busy || (!count && !rows.length)}
              onClick={save}
            >
              <Download className={cn("size-(--text-14) -translate-y-px", count > 0 && "max-[350px]:hidden")} />
              {busy ? "Preparing…" : count ? `Download selected (${count})` : `Download all (${length})`}
            </Button>
          </div>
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
      {error || (items === "files" && loading) ? (
        <div className="p-6 text-center" role={error ? "alert" : "status"}>
          {error ? (
            <>
              <strong>{items === "files" ? "Error Loading Configs" : "Error loading devices"}</strong>{" "}
              {error.message}
            </>
          ) : (
            "Loading device configs..."
          )}
        </div>
      ) : (
        <>
          <Table
            className={cn(configTableStyles.table, items === "devices" && "md:table-fixed")}
            aria-busy={loading}
            aria-label={items === "devices" ? "Devices" : "Configuration files"}
          >
            <TableHeader className="max-md:block">
              <TableRow>
                <TableHead className={cn(configTableStyles.head, "max-md:block max-md:w-full")}>
                  <label className="flex items-center gap-2">
                    <Checkbox
                      aria-label={selectAllLabel}
                      checked={allVisibleSelected ? true : selectedRows.length ? "indeterminate" : false}
                      disabled={!length}
                      onCheckedChange={(v) => select(sorted, v === true)}
                    />
                    <span className="md:hidden">{selectAllLabel}</span>
                  </label>
                </TableHead>
                {columns.map(({ label, value, className }) => (
                  <TableHead
                    className={cn(configTableStyles.head, className, "max-md:hidden")}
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
                  <TableHead scope="col" className={cn(configTableStyles.head, "w-22 max-md:hidden")}>
                    <span className="sr-only">Actions</span>
                  </TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody className="max-md:block">
              {sorted.map((row) => {
                const actions = renderActions?.(row, () => select([row], false));
                return (
                  <TableRow
                    key={id(row)}
                    className={cn(
                      configTableStyles.row,
                      isMuted?.(row) && "opacity-60 hover:opacity-100 focus-within:opacity-100 aria-selected:opacity-100",
                    )}
                    aria-selected={selected.has(id(row))}
                    onClick={openRow}
                  >
                    <TableCell className={configTableStyles.cell}>
                      <Checkbox
                        aria-label={`Select ${columns[0].value!(row)}`}
                        checked={selected.has(id(row))}
                        onCheckedChange={(v) => select([row], v === true)}
                      />
                    </TableCell>
                    {columns.map((col) => (
                      <TableCell
                        key={col.label}
                        className={cn(
                          configTableStyles.cell,
                          col.className,
                          "max-md:nth-3:col-[2] max-md:nth-4:col-[3]",
                          actions && "max-md:nth-2:row-start-1 max-md:nth-2:pr-24",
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
                          "md:py-0 md:pr-4 max-md:col-[3] max-md:row-start-1 max-md:justify-self-end",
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
          {!loading && !rows.length && (
            <p className="p-6 text-center text-secondary">
              {items === "devices"
                ? "No matching devices. Try another search."
                : "No configuration files found for this device"}
            </p>
          )}
        </>
      )}
    </Card>
  );
}
