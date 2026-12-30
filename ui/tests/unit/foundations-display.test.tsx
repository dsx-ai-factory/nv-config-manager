// @vitest-environment jsdom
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
import * as React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Badge, badgeVariants } from "@/components/ui/badge";
import {
  Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle,
} from "@/components/ui/card";
import {
  Table, TableBody, TableCaption, TableCell, TableFooter, TableHead,
  TableHeader, TableRow,
} from "@/components/ui/table";
import { handleBadgeClassName } from "@/lib/utils";

afterEach(cleanup);

describe("Foundations display badges", () => {
  it("uses gray instead of the default teal for the outline variant", () => {
    render(<Badge variant="outline">Inactive</Badge>);
    const badge = screen.getByText("Inactive");
    // Foundations renders the default outline without a kind modifier.
    expect(badge.classList.contains("nv-badge--kind-solid")).toBe(false);
    expect(badge.classList.contains("nv-badge--color-gray")).toBe(true);
    expect(badge.classList.contains("nv-badge--color-teal")).toBe(false);
  });

  it.each([
    ["NOT_STARTED", "gray"], ["IN_PROGRESS", "blue"],
    ["PENDING_APPROVAL", "yellow"], ["COMPLETE", "green"],
    ["UNREACHABLE", "purple"], ["FAILED", "red"],
    ["REJECTED", "red"], ["APPROVED", "green"],
  ] as const)("keeps %s status text and %s color through the stage helper", (variant, color) => {
    const recipe = handleBadgeClassName(variant);
    render(<>
      <Badge variant={variant} data-testid="direct">{variant}</Badge>
      <Badge className={recipe} data-testid="stage">{variant}</Badge>
      <span className={recipe} data-testid="plain">{variant}</span>
    </>);
    for (const id of ["direct", "stage", "plain"]) {
      const badge = screen.getByTestId(id);
      expect(badge.textContent).toBe(variant);
      expect(badge.classList.contains("nv-badge")).toBe(true);
      expect(badge.classList.contains("nv-badge--kind-solid")).toBe(true);
      if (color === "blue" && id === "direct") {
        // Foundations 1.22 uses blue as the base color with no color modifier.
        expect([...badge.classList].filter((token) => token.startsWith("nv-badge--color-"))).toEqual([]);
      } else {
        expect(badge.classList.contains("nv-badge--color-" + color)).toBe(true);
      }
      if (color !== "gray") expect(badge.classList.contains("nv-badge--color-gray")).toBe(false);
    }
  });

  it("keeps UNREACHABLE distinct from NOT_STARTED and default filled", () => {
    expect(badgeVariants({ variant: "UNREACHABLE" })).not.toBe(badgeVariants({ variant: "NOT_STARTED" }));
    expect(badgeVariants({ variant: "default" }))
      .toBe("nv-badge nv-badge--kind-solid nv-badge--color-teal");
    expect(badgeVariants({ variant: "outline" })).toContain("nv-badge--kind-outline");
    render(<Badge data-testid="d">x</Badge>);
    expect(screen.getByTestId("d").classList.contains("nv-badge--kind-solid")).toBe(true);
  });

  it("forwards native attributes, refs, caller overrides and events to the existing div", () => {
    const ref = React.createRef<HTMLDivElement>();
    const click = vi.fn();
    render(<Badge ref={ref} variant="outline" title="Site PDX01" role="status"
      className="w-32 text-secondary" onClick={click}>PDX01</Badge>);
    const badge = screen.getByRole("status");
    expect(ref.current).toBe(badge);
    expect(badge.tagName).toBe("DIV");
    expect(badge.title).toBe("Site PDX01");
    expect(badge.classList.contains("w-32")).toBe(true);
    expect(badge.classList.contains("text-secondary")).toBe(true);
    fireEvent.click(badge);
    expect(click).toHaveBeenCalledTimes(1);
    expect(badgeVariants({ variant: "outline", className: "truncate" })).toContain("truncate");
  });
});

describe("Foundations composed Card adapters", () => {
  it("retains native parts, heading semantics, caller layout and all refs without a new interaction role", () => {
    const root = React.createRef<HTMLDivElement>();
    const header = React.createRef<HTMLDivElement>();
    const title = React.createRef<HTMLHeadingElement>();
    const description = React.createRef<HTMLParagraphElement>();
    const content = React.createRef<HTMLDivElement>();
    const footer = React.createRef<HTMLDivElement>();
    render(<Card ref={root} aria-labelledby="card-title" className="w-80" data-testid="card">
      <CardHeader ref={header} className="flex-row">
        <CardTitle ref={title} id="card-title" className="text-title-sm">Device details</CardTitle>
        <CardDescription ref={description} id="card-description">Stored configuration</CardDescription>
      </CardHeader>
      <CardContent ref={content} aria-describedby="card-description" className="grid gap-3">
        <label htmlFor="device-name">Device name</label><input id="device-name" defaultValue="leaf-01" />
      </CardContent>
      <CardFooter ref={footer}><button type="button">Download</button></CardFooter>
    </Card>);
    expect(root.current).toBe(screen.getByTestId("card"));
    expect(root.current?.classList.contains("nv-card-root")).toBe(true);
    expect(root.current?.classList.contains("nv-card-root--interactive")).toBe(false);
    expect(root.current?.hasAttribute("role")).toBe(false);
    expect(root.current?.hasAttribute("tabindex")).toBe(false);
    expect(root.current?.classList.contains("w-80")).toBe(true);
    expect(title.current).toBe(screen.getByRole("heading", { level: 3, name: "Device details" }));
    expect(title.current?.classList.contains("nv-text")).toBe(true);
    expect(title.current?.classList.contains("text-title-sm")).toBe(true);
    expect(description.current?.tagName).toBe("P");
    expect(description.current?.id).toBe("card-description");
    expect(header.current?.tagName).toBe("DIV");
    expect(footer.current?.tagName).toBe("DIV");
    expect(content.current?.parentElement).toBe(root.current);
    expect(content.current?.classList.contains("nv-card-content")).toBe(true);
    expect(content.current?.classList.contains("grid")).toBe(true);
    expect(content.current?.classList.contains("block")).toBe(false);
    expect(screen.getByLabelText("Device name").getAttribute("value")).toBe("leaf-01");
  });

  it("renders an interactive card as a single link and keeps inline actions independent", () => {
    const navigate = vi.fn((event: React.MouseEvent) => event.preventDefault());
    const action = vi.fn((event: React.MouseEvent) => event.stopPropagation());
    const rootClick = vi.fn();
    render(<>
      <Card asChild interactive>
        <a href="/configs" onClick={navigate}>
          <CardContent>Browse configurations</CardContent>
        </a>
      </Card>
      <Card onClick={rootClick}><CardContent>
        <button type="button" onClick={action}>Copy configuration</button>
      </CardContent></Card>
    </>);
    const link = screen.getByRole("link", { name: "Browse configurations" });
    expect(link.classList.contains("nv-card-root--interactive")).toBe(true);
    expect(link.getAttribute("href")).toBe("/configs");
    fireEvent.click(screen.getByText("Browse configurations"));
    expect(navigate).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Copy configuration" }));
    expect(action).toHaveBeenCalledTimes(1);
    expect(rootClick).not.toHaveBeenCalled();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });
});

describe("Foundations composed Table adapters", () => {
  it("retains native table anatomy, refs, scope, spans and the overflow wrapper", () => {
    const table = React.createRef<HTMLTableElement>();
    const head = React.createRef<HTMLTableSectionElement>();
    const body = React.createRef<HTMLTableSectionElement>();
    const footer = React.createRef<HTMLTableSectionElement>();
    const row = React.createRef<HTMLTableRowElement>();
    const header = React.createRef<HTMLTableCellElement>();
    const cell = React.createRef<HTMLTableCellElement>();
    const caption = React.createRef<HTMLTableCaptionElement>();
    render(<Table ref={table} className="w-80" aria-label="Configuration versions">
      <TableCaption ref={caption}>Stored versions</TableCaption>
      <TableHeader ref={head}><TableRow><TableHead ref={header} scope="col">Version</TableHead></TableRow></TableHeader>
      <TableBody ref={body}><TableRow ref={row}><TableCell ref={cell} colSpan={2} rowSpan={2}>v3</TableCell></TableRow></TableBody>
      <TableFooter ref={footer}><TableRow><TableCell>Total: 1</TableCell></TableRow></TableFooter>
    </Table>);
    expect(table.current).toBe(screen.getByRole("table", { name: "Configuration versions" }));
    expect(table.current?.classList.contains("nv-table-root--layout-auto")).toBe(true);
    expect(table.current?.classList.contains("nv-table-root--full-width")).toBe(true);
    expect(table.current?.classList.contains("w-80")).toBe(true);
    expect(table.current?.parentElement?.classList.contains("overflow-auto")).toBe(true);
    expect([...table.current!.children].map((node) => node.tagName)).toEqual(["CAPTION", "THEAD", "TBODY", "TFOOT"]);
    expect(caption.current?.textContent).toBe("Stored versions");
    expect(head.current?.tagName).toBe("THEAD");
    expect(body.current?.tagName).toBe("TBODY");
    expect(footer.current?.tagName).toBe("TFOOT");
    expect(row.current?.tagName).toBe("TR");
    expect(header.current?.tagName).toBe("TH");
    expect(header.current?.scope).toBe("col");
    expect(cell.current?.tagName).toBe("TD");
    expect(cell.current?.colSpan).toBe(2);
    expect(cell.current?.rowSpan).toBe(2);
  });

  it("keeps native row/cell clicks, selectable text, nested actions and checkbox selectors", () => {
    const selectRow = vi.fn();
    const selectCell = vi.fn();
    const action = vi.fn((event: React.MouseEvent) => event.stopPropagation());
    render(<Table><TableBody><TableRow data-state="selected" onClick={selectRow}>
      <TableCell onClick={selectCell}>leaf-01</TableCell>
      <TableCell><input type="checkbox" aria-label="Select leaf-01" /></TableCell>
      <TableCell><button type="button" onClick={action}>Delete leaf-01</button></TableCell>
    </TableRow></TableBody></Table>);
    const row = screen.getByRole("row");
    const cell = screen.getByText("leaf-01");
    expect(row.getAttribute("data-state")).toBe("selected");
    expect(row.hasAttribute("tabindex")).toBe(false);
    fireEvent.click(cell);
    expect(selectCell).toHaveBeenCalledTimes(1);
    expect(selectRow).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Delete leaf-01" }));
    expect(action).toHaveBeenCalledTimes(1);
    expect(selectRow).toHaveBeenCalledTimes(1);
    const checkbox = screen.getByRole("checkbox", { name: "Select leaf-01" });
    expect(checkbox.closest("td")?.classList.contains("[&:has([role=checkbox])]:pr-0")).toBe(true);
    const range = document.createRange();
    range.selectNodeContents(cell);
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
    expect(selection.toString()).toBe("leaf-01");
    selection.removeAllRanges();
  });

  it("keeps arbitrary loading children and legacy native alignment attributes", () => {
    render(<Table aria-hidden="true">
      <TableHeader><TableRow><TableHead align="char">Metric</TableHead></TableRow></TableHeader>
      <TableBody><TableRow><TableCell align="justify" colSpan={8} className="truncate w-48">
        <div data-testid="loading"><span>Loading configuration</span><progress aria-label="Loading" /></div>
      </TableCell></TableRow></TableBody>
    </Table>);
    const loading = screen.getByTestId("loading");
    expect(loading.closest("table")?.getAttribute("aria-hidden")).toBe("true");
    expect(loading.closest("td")?.getAttribute("align")).toBe("justify");
    expect(loading.closest("td")?.getAttribute("colspan")).toBe("8");
    expect(loading.closest("td")?.classList.contains("truncate")).toBe(true);
    expect(loading.closest("td")?.classList.contains("whitespace-normal")).toBe(false);
    expect(loading.closest("td")?.classList.contains("overflow-visible")).toBe(false);
    expect(document.querySelector("th")?.getAttribute("align")).toBe("char");
    expect(loading.querySelector("progress")).not.toBeNull();
  });
});
