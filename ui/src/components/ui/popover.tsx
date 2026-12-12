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

import * as React from "react";
import {
  PopoverRoot,
  PopoverTrigger,
  PopoverContent as NativePopoverContent,
  usePopoverContext,
} from "@nvidia/foundations-react-core/Popover";

import { cn } from "@/lib/utils";
import { usePopoverPosition } from "@/hooks/usePopoverPosition";

function Popover({
  open: controlledOpen,
  defaultOpen = false,
  onOpenChange,
  ...props
}: React.ComponentProps<typeof PopoverRoot>) {
  const [open, setOpen] = React.useState(defaultOpen);
  return (
    <PopoverRoot
      {...props}
      open={controlledOpen ?? open}
      onOpenChange={(next) => {
        if (controlledOpen === undefined) setOpen(next);
        onOpenChange?.(next);
      }}
    />
  );
}

const PopoverContent = React.forwardRef<
  HTMLDivElement,
  React.ComponentPropsWithoutRef<typeof NativePopoverContent> & {
    sideOffset?: number;
  }
>(
  (
    {
      className,
      align = "center",
      side = "bottom",
      sideOffset = 4,
      style,
      onOpenAutoFocus,
      onCloseAutoFocus,
      ...props
    },
    ref,
  ) => {
    const { open, triggerRef, anchorRef, contentRef } = usePopoverContext();
    const [element, setElement] = React.useState<HTMLDivElement | null>(null);
    const focusHooks = React.useRef({ onOpenAutoFocus, onCloseAutoFocus });
    focusHooks.current = { onOpenAutoFocus, onCloseAutoFocus };
    const setContentRef = React.useCallback(
      (node: HTMLDivElement | null) => {
        setElement(node);
        if (typeof ref === "function") ref(node);
        else if (ref) ref.current = node;
      },
      [ref],
    );
    React.useLayoutEffect(() => {
      if (!open || !element) return;
      const trigger = triggerRef.current;
      const event = new Event("openautofocus", { cancelable: true });
      focusHooks.current.onOpenAutoFocus?.(event);
      if (!event.defaultPrevented) {
        element
          .querySelector<HTMLElement>(
            'input:not(:disabled),button:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],[tabindex]:not([tabindex="-1"]),[role="listbox"]',
          )
          ?.focus();
      }
      return () => {
        const event = new Event("closeautofocus", { cancelable: true });
        focusHooks.current.onCloseAutoFocus?.(event);
        queueMicrotask(() => {
          const active = element.ownerDocument.activeElement;
          if (
            !event.defaultPrevented &&
            trigger?.isConnected &&
            (active === document.body || (active && element.contains(active)))
          )
            trigger.focus();
        });
      };
    }, [open, element, triggerRef]);
    const [triggerWidth, setTriggerWidth] = React.useState<number>();
    React.useLayoutEffect(() => {
      if (!open) return;
      const trigger = anchorRef.current ?? triggerRef.current;
      if (!trigger) return;
      const update = () =>
        setTriggerWidth(trigger.getBoundingClientRect().width);
      update();
      const observer = new ResizeObserver(update);
      observer.observe(trigger);
      return () => observer.disconnect();
    }, [open, anchorRef, triggerRef]);
    const position = usePopoverPosition({
      open,
      triggerRef: anchorRef.current ? anchorRef : triggerRef,
      contentRef,
      align,
      side,
      sideOffset,
    });
    // Searchable controls depend on their panel unmounting between openings.
    // Kaizen owns dismissal and focus while the native panel is mounted.
    if (!open) return null;
    return (
      <NativePopoverContent
        portal
        ref={setContentRef}
        align={align}
        side={side}
        style={
          {
            "--nvcm-popover-trigger-width":
              triggerWidth === undefined ? undefined : `${triggerWidth}px`,
            ...position,
            ...style,
          } as React.CSSProperties
        }
        // Focus follows the lazy panel lifecycle, including programmatic close.
        onOpenAutoFocus={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => event.preventDefault()}
        className={cn("z-50 w-72 p-4 outline-hidden", className)}
        {...props}
      />
    );
  },
);
PopoverContent.displayName = "PopoverContent";

export { Popover, PopoverTrigger, PopoverContent };
