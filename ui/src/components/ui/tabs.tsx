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
import { Slot } from "@radix-ui/react-slot";
import * as TabsPrimitive from "@radix-ui/react-tabs";

import { cn } from "@/lib/utils";

// KUI Tabs changes activation, event cancellation, directional focus and panel mounting.
const Tabs = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Root>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Root
    ref={ref}
    className={cn("nv-tabs-root block overflow-visible", className)}
    {...props}
  />
));
Tabs.displayName = TabsPrimitive.Root.displayName;

const TabsList = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.List>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.List
    ref={ref}
    className={cn(
      "nv-tabs-list nv-tabs-list--kind-secondary inline-flex min-h-8 w-fit",
      className
    )}
    {...props}
  />
));
TabsList.displayName = TabsPrimitive.List.displayName;

type TriggerSurfaceProps = React.ComponentPropsWithoutRef<"button"> & {
  asChild?: boolean;
  "data-state"?: "active" | "inactive";
};

// Radix injects data-state through asChild before this adapter reads it.
const TriggerSurface = React.forwardRef<HTMLButtonElement, TriggerSurfaceProps>(
  ({ asChild, "data-state": state, ...props }, ref) => {
    const Component = asChild ? Slot : "button";
    return <Component ref={ref} data-state={state} data-active={state === "active" ? "" : undefined} {...props} />;
  }
);
TriggerSurface.displayName = "TabsTriggerSurface";

const TabsTrigger = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger>
>(({ asChild, className, children, ...props }, ref) => (
  <TabsPrimitive.Trigger
    asChild
    ref={ref}
    className={cn(
      "nv-tabs-trigger h-8 whitespace-nowrap",
      className
    )}
    {...props}
  >
    <TriggerSurface asChild={asChild}>{children}</TriggerSurface>
  </TabsPrimitive.Trigger>
));
TabsTrigger.displayName = TabsPrimitive.Trigger.displayName;

const TabsContent = React.forwardRef<
  React.ElementRef<typeof TabsPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Content>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Content
    ref={ref}
    // Disable KUI's inactive-panel hiding so Radix's hidden attribute owns visibility.
    data-active=""
    className={cn(
      "nv-tabs-content block gap-0 p-0 mt-2 [&[hidden]]:hidden",
      className
    )}
    {...props}
  />
));
TabsContent.displayName = TabsPrimitive.Content.displayName;

export { Tabs, TabsList, TabsTrigger, TabsContent };

