"use client";

/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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

import type { Column } from "@tanstack/react-table";

import { TableSelect } from "@/components/data-table/table-select";
import { DebouncedInput } from "@/components/ui/debounced-input";
import type { Workflow } from "@/types/data-table.types";

export function ColumnFilter({ column }: { column: Column<Workflow, unknown> }) {
  const columnFilterValue = (column.getFilterValue() ?? "") as string;
  const { columnLabel, filterOptions, filterVariant, placeholder } =
    column.columnDef.meta ?? {};
  const selectValues = filterOptions?.map((option) => option.value) ?? [];

  const handleSelect = (value: string) => {
    if (value == "all") {
      column.setFilterValue("");
    } else if (selectValues.includes(value)) {
      column.setFilterValue(value);
    }
  };

  return filterVariant == "select" ? (
    <TableSelect
      aria-label={`Filter by ${columnLabel ?? placeholder ?? column.id}`}
      className="w-full"
      dismissible={false}
      items={[
        { value: "all", children: "All" },
        ...(filterOptions?.map((option) => ({
          value: option.value,
          children: option.label,
        })) ?? []),
      ]}
      onValueChange={handleSelect}
      placeholder={placeholder ?? "Select"}
      value={selectValues.includes(columnFilterValue) ? columnFilterValue : ""}
    />
  ) : (
    <DebouncedInput
      type="text"
      value={columnFilterValue}
      onChange={(value) => column.setFilterValue(value)}
      placeholder="Search..."
      className="w-full min-w-0"
    />
  );
}
