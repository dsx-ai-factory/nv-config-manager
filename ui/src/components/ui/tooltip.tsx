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
  TooltipProvider as NativeTooltipProvider,
  TooltipRoot,
  TooltipTrigger as NativeTooltipTrigger,
  TooltipContent as NativeTooltipContent,
  useTooltipContext,
} from "@nvidia/foundations-react-core/Tooltip";

import { cn } from "@/lib/utils";
import { usePopoverPosition } from "@/hooks/usePopoverPosition";

function TooltipProvider({
  delayDuration = 700,
  ...props
}: React.ComponentProps<typeof NativeTooltipProvider> & {
  delayDuration?: number;
}) {
  return <NativeTooltipProvider openDelayDuration={delayDuration} {...props} />;
}
const TriggerRefContext =
  React.createContext<React.MutableRefObject<HTMLButtonElement | null> | null>(
    null,
  );
function Tooltip({
  delayDuration,
  ...props
}: React.ComponentProps<typeof TooltipRoot> & { delayDuration?: number }) {
  const triggerRef = React.useRef<HTMLButtonElement | null>(null);
  return (
    <TriggerRefContext.Provider value={triggerRef}>
      <TooltipRoot openDelayDuration={delayDuration} {...props} />
    </TriggerRefContext.Provider>
  );
}
// The native tooltip context exposes its content ref; keep the trigger ref for
// the CSS anchor positioning fallback used by browsers without anchor support.
const TooltipTrigger = React.forwardRef<
  HTMLButtonElement,
  React.ComponentPropsWithoutRef<typeof NativeTooltipTrigger>
>((props, ref) => {
  const triggerRef = React.useContext(TriggerRefContext);
  return (
    <NativeTooltipTrigger
      {...props}
      ref={(element) => {
        if (triggerRef) triggerRef.current = element;
        if (typeof ref === "function") ref(element);
        else if (ref) ref.current = element;
      }}
    />
  );
});
TooltipTrigger.displayName = "TooltipTrigger";

const TooltipContent = React.forwardRef<
  HTMLDivElement,
  React.ComponentPropsWithoutRef<typeof NativeTooltipContent> & {
    sideOffset?: number;
  }
>(
  (
    {
      className,
      sideOffset = 4,
      side = "top",
      align = "center",
      style,
      ...props
    },
    ref,
  ) => {
    const { open, contentRef, onClose } = useTooltipContext();
    React.useEffect(() => {
      if (!open) return;
      const stopEscape = (event: KeyboardEvent) => {
        // Handle the top tooltip before Kaizen's document capture listener can
        // unmount it and expose this Escape to a containing popover.
        if (event.key === "Escape") {
          onClose();
          event.preventDefault();
          event.stopPropagation();
        }
      };
      window.addEventListener("keydown", stopEscape, true);
      return () => window.removeEventListener("keydown", stopEscape, true);
    }, [open, onClose]);
    const localRef = React.useRef<HTMLButtonElement>(null);
    const triggerRef = React.useContext(TriggerRefContext) ?? localRef;
    const position = usePopoverPosition({
      open,
      triggerRef,
      contentRef,
      align,
      side,
      sideOffset,
    });
    return (
      <NativeTooltipContent
        portal
        ref={ref}
        side={side}
        align={align}
        style={{ ...position, ...style }}
        className={cn("z-50 max-w-sm", className)}
        {...props}
      />
    );
  },
);
TooltipContent.displayName = "TooltipContent";

export { Tooltip, TooltipTrigger, TooltipContent, TooltipProvider };
