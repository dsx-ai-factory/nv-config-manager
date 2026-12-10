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

import * as React from "react";
import {
  TableBody as FoundationsTableBody,
  TableDataCell as FoundationsTableDataCell,
  TableHead as FoundationsTableHead,
  TableHeaderCell as FoundationsTableHeaderCell,
  TableRoot as FoundationsTableRoot,
  TableRow as FoundationsTableRow,
} from "@nvidia/foundations-react-core/Table";

import { cn } from "@/lib/utils";

export type TableContainerProps = Omit<React.ComponentPropsWithRef<"div">, "children"> & {
  "data-testid"?: string;
};

export interface TableProps extends React.HTMLAttributes<HTMLTableElement> {
  containerProps?: TableContainerProps;
  density?: React.ComponentProps<typeof FoundationsTableRoot>["density"];
  cellHeight?: React.ComponentProps<typeof FoundationsTableRoot>["cellHeight"];
}

const Table = React.forwardRef<
  HTMLTableElement,
  TableProps
>(({ className, children, containerProps, ...props }, ref) => (
  <div
    {...containerProps}
    className={cn("relative w-full overflow-auto", containerProps?.className)}
  >
    <FoundationsTableRoot
      background="none"
      fullWidth
      layout="auto"
      ref={ref}
      className={cn("caption-bottom", className)}
      {...props}
    >
      {children}
    </FoundationsTableRoot>
  </div>
));
Table.displayName = "Table";

const TableHeader = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <FoundationsTableHead ref={ref} className={cn(className)} {...props} />
));
TableHeader.displayName = "TableHeader";

const TableBody = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <FoundationsTableBody
    ref={ref}
    className={cn("[&>tr:last-child>*]:border-b-0", className)}
    {...props}
  />
));
TableBody.displayName = "TableBody";

const TableFooter = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <tfoot
    ref={ref}
    className={cn(
      "bg-background-subtle text-label-regular-sm [&>tr>*]:border-t [&>tr>*]:border-base [&>tr:last-child>*]:border-b-0",
      className
    )}
    {...props}
  />
));
TableFooter.displayName = "TableFooter";

const TableRow = React.forwardRef<
  HTMLTableRowElement,
  React.HTMLAttributes<HTMLTableRowElement>
>(({ className, ...props }, ref) => (
  <FoundationsTableRow
    ref={ref}
    className={cn(
      "transition-colors hover:bg-background-subtle data-[state=selected]:bg-background-subtle",
      className
    )}
    {...props}
  />
));
TableRow.displayName = "TableRow";

const TableHead = React.forwardRef<
  HTMLTableCellElement,
  React.ThHTMLAttributes<HTMLTableCellElement>
>(({ align, className, ...props }, ref) => {
  const classes = cn(
    "align-middle text-label-semibold-sm text-secondary [&:has([role=checkbox])]:pr-0",
    !className?.split(/\s+/).includes("truncate") && "whitespace-normal overflow-visible",
    className
  );
  // KUI excludes these native align values.
  if (align === "char" || align === "justify") {
    return <th ref={ref} align={align} className={cn("nv-table-header-cell", classes)} {...props} />;
  }
  return <FoundationsTableHeaderCell ref={ref} align={align} className={classes} {...props} />;
});
TableHead.displayName = "TableHead";

const TableCell = React.forwardRef<
  HTMLTableCellElement,
  React.TdHTMLAttributes<HTMLTableCellElement>
>(({ align, className, ...props }, ref) => {
  const classes = cn(
    "align-middle [&:has([role=checkbox])]:pr-0",
    !className?.split(/\s+/).includes("truncate") && "whitespace-normal overflow-visible",
    className
  );
  if (align === "char" || align === "justify") {
    return <td ref={ref} align={align} className={cn("nv-table-data-cell", classes)} {...props} />;
  }
  return <FoundationsTableDataCell ref={ref} align={align} className={classes} {...props} />;
});
TableCell.displayName = "TableCell";

const TableCaption = React.forwardRef<
  HTMLTableCaptionElement,
  React.HTMLAttributes<HTMLTableCaptionElement>
>(({ className, ...props }, ref) => (
  <caption
    ref={ref}
    className={cn("mt-4 text-body-regular-md text-secondary", className)}
    {...props}
  />
));
TableCaption.displayName = "TableCaption";

export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableCaption,
};
