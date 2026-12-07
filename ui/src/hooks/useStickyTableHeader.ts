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

import { useEffect, type RefObject } from "react";

export interface StickyTableHeaderRefs {
  cardRef: RefObject<HTMLElement>;
  toolbarRef: RefObject<HTMLElement>;
  tableRef: RefObject<HTMLTableElement>;
  headRef: RefObject<HTMLTableSectionElement>;
}

/** Keeps one semantic table header visible during page scrolling and native horizontal scrolling. */
export function useStickyTableHeader({
  cardRef,
  toolbarRef,
  tableRef,
  headRef,
}: StickyTableHeaderRefs) {
  useEffect(() => {
    const card = cardRef.current;
    const toolbar = toolbarRef.current;
    const table = tableRef.current;
    const head = headRef.current;
    if (!card || !toolbar || !table || !head) return;

    const siteHeader = document.querySelector<HTMLElement>("header");
    const siteOffsetProperty = "--workflow-table-site-offset";
    const toolbarHeightProperty = "--workflow-table-toolbar-height";
    const originalSiteOffset = card.style.getPropertyValue(siteOffsetProperty);
    const originalToolbarHeight = card.style.getPropertyValue(toolbarHeightProperty);
    const originalCellTops = new Map<HTMLTableCellElement, string>();
    let frame: number | null = null;
    let measuredSiteOffset = -1;
    let measuredToolbarHeight = -1;
    let naturalHeadOffset = head.getBoundingClientRect().top - table.getBoundingClientRect().top;

    const update = () => {
      frame = null;
      const siteOffset = siteHeader?.getBoundingClientRect().height ?? 0;
      const toolbarHeight = toolbar.getBoundingClientRect().height;
      const tableBounds = table.getBoundingClientRect();
      const headBounds = head.getBoundingClientRect();
      // Scrolling uses the table origin, not the moving header's position.
      const naturalHeadTop = tableBounds.top + naturalHeadOffset;
      const maximumOffset = Math.max(0, tableBounds.bottom - naturalHeadTop - headBounds.height);
      const nextOffset = Math.min(
        Math.max(0, siteOffset + toolbarHeight - naturalHeadTop),
        maximumOffset
      );

      if (siteOffset !== measuredSiteOffset) {
        card.style.setProperty(siteOffsetProperty, `${siteOffset}px`);
        measuredSiteOffset = siteOffset;
      }
      if (toolbarHeight !== measuredToolbarHeight) {
        card.style.setProperty(toolbarHeightProperty, `${toolbarHeight}px`);
        measuredToolbarHeight = toolbarHeight;
      }
      // Offset individual cells: WebKit ignores relative offsets on table sections.
      for (const cell of head.querySelectorAll<HTMLTableCellElement>("th")) {
        if (!originalCellTops.has(cell)) originalCellTops.set(cell, cell.style.top);
        const top = `${nextOffset}px`;
        if (cell.style.top !== top) cell.style.top = top;
      }
    };

    const scheduleUpdate = () => {
      if (frame === null) frame = requestAnimationFrame(update);
    };

    const measureLayout = () => {
      naturalHeadOffset = head.getBoundingClientRect().top - table.getBoundingClientRect().top;
      scheduleUpdate();
    };

    const observer = typeof ResizeObserver === "undefined"
      ? undefined
      : new ResizeObserver(measureLayout);
    for (const element of [card, toolbar, table, head, siteHeader]) {
      if (element) observer?.observe(element);
    }
    const columnObserver = new MutationObserver(scheduleUpdate);
    columnObserver.observe(head, { childList: true, subtree: true });
    window.addEventListener("scroll", scheduleUpdate, { passive: true });
    window.addEventListener("resize", scheduleUpdate, { passive: true });
    update();

    return () => {
      window.removeEventListener("scroll", scheduleUpdate);
      window.removeEventListener("resize", scheduleUpdate);
      observer?.disconnect();
      columnObserver.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
      for (const [cell, top] of originalCellTops) cell.style.top = top;
      if (originalSiteOffset) card.style.setProperty(siteOffsetProperty, originalSiteOffset);
      else card.style.removeProperty(siteOffsetProperty);
      if (originalToolbarHeight) card.style.setProperty(toolbarHeightProperty, originalToolbarHeight);
      else card.style.removeProperty(toolbarHeightProperty);
    };
  }, [cardRef, toolbarRef, tableRef, headRef]);
}
