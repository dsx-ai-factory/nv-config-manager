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

import { forwardRef, useImperativeHandle, useRef, useState } from "react";
import { Select, type SelectProps } from "@nvidia/foundations-react-core/Select";

import { usePopoverPosition } from "@/hooks/usePopoverPosition";

export type TableSelectProps = Extract<SelectProps, { multiple?: false }>;

/** Adds positioning only where the browser cannot position the native Select popup. */
export const TableSelect = forwardRef<HTMLButtonElement, TableSelectProps>(
  ({ attributes, open: controlledOpen, defaultOpen = false, onOpenChange, ...props }, ref) => {
    const [internalOpen, setInternalOpen] = useState(defaultOpen);
    const open = controlledOpen ?? internalOpen;
    const triggerRef = useRef<HTMLButtonElement>(null);
    const contentRef = useRef<HTMLDivElement>(null);
    const contentStyle = usePopoverPosition({ open, triggerRef, contentRef, align: "start" });
    const suppliedTriggerRef = attributes?.SelectTrigger?.ref;
    const suppliedContentRef = attributes?.SelectContent?.ref;

    useImperativeHandle(ref, () => triggerRef.current!, []);
    useImperativeHandle(
      typeof suppliedTriggerRef === "string" ? undefined : suppliedTriggerRef,
      () => triggerRef.current!,
      []
    );
    useImperativeHandle(
      typeof suppliedContentRef === "string" ? undefined : suppliedContentRef,
      () => contentRef.current!,
      []
    );

    return (
      <Select
        {...props}
        ref={triggerRef}
        open={open}
        onOpenChange={(nextOpen) => {
          if (controlledOpen === undefined) setInternalOpen(nextOpen);
          onOpenChange?.(nextOpen);
        }}
        attributes={{
          ...attributes,
          SelectTrigger: { ...attributes?.SelectTrigger, ref: triggerRef },
          SelectContent: {
            ...attributes?.SelectContent,
            ref: contentRef,
            style: contentStyle
              ? { ...attributes?.SelectContent?.style, ...contentStyle }
              : attributes?.SelectContent?.style,
          },
        }}
      />
    );
  }
);
TableSelect.displayName = "TableSelect";
