"use client";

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

import { useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Badge } from "@nvidia/foundations-react-core/Badge";
import { Button } from "@nvidia/foundations-react-core/Button";
import { ListItem, ListRoot } from "@nvidia/foundations-react-core/List";
import {
  PopoverContent,
  PopoverRoot,
  PopoverTrigger,
} from "@nvidia/foundations-react-core/Popover";

import { usePopoverPosition } from "@/hooks/usePopoverPosition";

export interface WorkflowFilterSummaryItem {
  id: string;
  label: string;
  value: string;
  hidden?: boolean;
  applied?: boolean;
  onRemove: () => void;
}

export interface WorkflowFilterSummaryProps {
  filters: readonly WorkflowFilterSummaryItem[];
  fallbackFocusRef?: RefObject<HTMLElement | null>;
}

export function WorkflowFilterSummary({ filters, fallbackFocusRef }: WorkflowFilterSummaryProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const removedIndexRef = useRef<number | null>(null);
  const popoverStyle = usePopoverPosition({ open, triggerRef, contentRef, align: "start", constrainToViewport: true });
  const count = filters.filter((filter) => filter.applied !== false).length;
  const countLabel = `${count} ${count === 1 ? "filter" : "filters"} active`;

  useLayoutEffect(() => {
    if (!open) return;

    if (filters.length === 0) {
      setOpen(false);
      removedIndexRef.current = null;
      fallbackFocusRef?.current?.focus({ preventScroll: true });
      return;
    }
    if (removedIndexRef.current === null) return;

    const buttons = contentRef.current?.querySelectorAll<HTMLButtonElement>(
      "[data-remove-filter]"
    );
    const nextButton = buttons?.[Math.min(removedIndexRef.current, buttons.length - 1)];
    removedIndexRef.current = null;
    (nextButton ?? contentRef.current)?.focus({ preventScroll: true });
  }, [filters, open, fallbackFocusRef]);

  if (filters.length === 0) return null;

  return (
    <PopoverRoot open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button ref={triggerRef} kind="tertiary" size="medium" className="gap-2" aria-label={countLabel}>
          <Badge color="gray" size="small" aria-hidden="true">{count}</Badge>
          <span>{count === 1 ? "filter" : "filters"} active</span>
        </Button>
      </PopoverTrigger>
      {open && (
        <PopoverContent
          ref={contentRef}
          align="start"
          aria-label="Workflow filters"
          className="w-96 max-w-[calc(100vw-2rem)] max-h-[min(70vh,28rem)] overflow-y-auto"
          style={popoverStyle}
          tabIndex={-1}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            contentRef.current?.focus({ preventScroll: true });
          }}
        >
          <div className="space-y-3">
            <h2 className="text-body-semibold-md">Workflow filters</h2>
            <ListRoot kind="unordered" className="gap-3 text-body-regular-md">
              {filters.map((filter, index) => (
                <ListItem key={filter.id} className="items-center justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <p className="text-body-semibold-md">{filter.label}</p>
                    <p className="break-words text-secondary">{filter.value}</p>
                    {filter.hidden && <Badge color="gray" size="small">Hidden column</Badge>}
                  </div>
                  <Button
                    kind="tertiary"
                    size="small"
                    aria-label={`Remove ${filter.label} filter`}
                    data-remove-filter=""
                    onClick={() => {
                      removedIndexRef.current = index;
                      filter.onRemove();
                    }}
                  >
                    Remove
                  </Button>
                </ListItem>
              ))}
            </ListRoot>
          </div>
        </PopoverContent>
      )}
    </PopoverRoot>
  );
}
