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

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import {
  Select,
  type SelectProps,
} from "@nvidia/foundations-react-core/Select";

import { usePopoverPosition } from "@/hooks/usePopoverPosition";

export type NativeSelectProps = Extract<SelectProps, { multiple?: false }> & {
  sideOffset?: number;
};

/** Keeps native Select rendering, with fallback positioning and closed typeahead. */
export const NativeSelect = forwardRef<HTMLButtonElement, NativeSelectProps>(
  (
    {
      attributes,
      open: controlledOpen,
      defaultOpen = false,
      onOpenChange,
      disabled,
      readOnly,
      items,
      value,
      defaultValue = "",
      onValueChange,
      onKeyDown,
      hideOnEscape,
      sideOffset,
      ...props
    },
    ref,
  ) => {
    const [internalOpen, setInternalOpen] = useState(defaultOpen);
    const [internalValue, setInternalValue] = useState(defaultValue);
    const selectedValue = value ?? internalValue;
    const search = useRef({ text: "", lastKeyAt: 0 });
    const interactive = !disabled && !readOnly;
    const open = interactive && (controlledOpen ?? internalOpen);
    useEffect(() => {
      if (!interactive) setInternalOpen(false);
    }, [interactive]);
    const triggerRef = useRef<HTMLButtonElement>(null);
    const contentRef = useRef<HTMLDivElement | null>(null);
    const contentStyle = usePopoverPosition({
      open,
      triggerRef,
      contentRef,
      align: "start",
      sideOffset,
      constrainToViewport: true,
    });
    const suppliedTriggerRef = attributes?.SelectTrigger?.ref;
    const suppliedContentRef = attributes?.SelectContent?.ref;
    const setContentRef = useCallback(
      (node: HTMLDivElement | null) => {
        contentRef.current = node;
        if (typeof suppliedContentRef === "function") suppliedContentRef(node);
        else if (suppliedContentRef && typeof suppliedContentRef !== "string")
          (suppliedContentRef as MutableRefObject<HTMLDivElement | null>).current = node;
      },
      [suppliedContentRef],
    );

    const changeValue = (next: string) => {
      if (!interactive) return;
      if (value === undefined) setInternalValue(next);
      onValueChange?.(next);
    };

    const handleOpenChange = (nextOpen: boolean) => {
      if (!interactive && nextOpen) return;
      search.current = { text: "", lastKeyAt: 0 };
      if (controlledOpen === undefined) setInternalOpen(nextOpen);
      onOpenChange?.(nextOpen);
    };

    const handleKeyDown: NonNullable<NativeSelectProps["onKeyDown"]> = (
      event,
    ) => {
      (attributes?.SelectTrigger?.onKeyDown ?? onKeyDown)?.(event);
      // Focus stays on the trigger after keyboard open, so Escape never
      // reaches the content's dismiss handler; apply its Escape policy here.
      if (!event.defaultPrevented && open && event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (hideOnEscape !== false) handleOpenChange(false);
        return;
      }
      if (
        event.defaultPrevented ||
        !interactive ||
        open ||
        event.key.length !== 1 ||
        event.key === " " ||
        event.ctrlKey ||
        event.altKey ||
        event.metaKey ||
        event.nativeEvent.isComposing ||
        event.nativeEvent.keyCode === 229
      )
        return;

      const now = Date.now();
      const text =
        (now - search.current.lastKeyAt > 1000 ? "" : search.current.text) +
        event.key.toLowerCase();
      search.current = { text, lastKeyAt: now };
      const query = [...text].every((character) => character === text[0])
        ? text[0]
        : text;
      const options = items
        .flatMap((entry) =>
          typeof entry !== "string" && "items" in entry ? entry.items : [entry],
        )
        .flatMap((entry) => {
          if (typeof entry === "string")
            return [{ value: entry, label: entry }];
          if (entry.disabled) return [];
          const label =
            entry.filterValue ??
            (typeof entry.children === "string" ||
            typeof entry.children === "number"
              ? String(entry.children)
              : "");
          return [{ value: entry.value, label }];
        });
      const current = options.findIndex(
        (option) => option.value === selectedValue,
      );
      const start = query.length === 1 ? current + 1 : Math.max(current, 0);
      const match = [...options.slice(start), ...options.slice(0, start)].find(
        (option) => option.label.trim().toLowerCase().startsWith(query),
      );
      if (match) {
        event.preventDefault();
        if (match.value !== selectedValue) changeValue(match.value);
      }
    };

    useImperativeHandle(ref, () => triggerRef.current!, []);
    useImperativeHandle(
      typeof suppliedTriggerRef === "string" ? undefined : suppliedTriggerRef,
      () => triggerRef.current!,
      [],
    );

    return (
      <Select
        {...props}
        hideOnEscape={hideOnEscape}
        items={items}
        value={selectedValue}
        onValueChange={changeValue}
        disabled={disabled}
        readOnly={readOnly}
        ref={triggerRef}
        open={open}
        onOpenChange={handleOpenChange}
        attributes={{
          ...attributes,
          SelectTrigger: {
            ...attributes?.SelectTrigger,
            ref: triggerRef,
            onKeyDown: handleKeyDown,
          },
          SelectContent: {
            ...attributes?.SelectContent,
            ref: setContentRef,
            style: contentStyle
              ? { ...attributes?.SelectContent?.style, ...contentStyle }
              : attributes?.SelectContent?.style,
          },
        }}
      />
    );
  },
);
NativeSelect.displayName = "NativeSelect";
