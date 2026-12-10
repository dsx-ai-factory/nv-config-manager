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
  TabsRoot as FoundationsTabsRoot,
  TabsList as FoundationsTabsList,
  TabsTrigger as FoundationsTabsTrigger,
  TabsContent as FoundationsTabsContent,
} from "@nvidia/foundations-react-core/Tabs";

import { cn } from "@/lib/utils";

// Panels may live inside collection components, as they do on the DHCP page.
// Register their values so native triggers can link to their mounted content.
const PanelRegistryContext = React.createContext<(value: string) => () => void>(() => () => {});
const usePanelRegistrationEffect = typeof window === "undefined" ? React.useEffect : React.useLayoutEffect;

const Tabs = React.forwardRef<
  React.ElementRef<typeof FoundationsTabsRoot>,
  React.ComponentPropsWithoutRef<typeof FoundationsTabsRoot>
>(({ className, children, activationMode = "automatic", value, defaultValue, onValueChange, ...props }, ref) => {
  const [panelValues, setPanelValues] = React.useState<Set<string>>(() => new Set());
  const registerPanel = React.useCallback((panelValue: string) => {
    setPanelValues((current) => new Set(current).add(panelValue));
    return () => setPanelValues((current) => {
      const next = new Set(current);
      next.delete(panelValue);
      return next;
    });
  }, []);
  const selected = React.useRef(value ?? defaultValue ?? "");
  if (value !== undefined) selected.current = value;
  return <PanelRegistryContext.Provider value={registerPanel}><FoundationsTabsRoot
    ref={ref}
    className={cn("block overflow-visible", className)}
    activationMode={activationMode}
    value={value}
    defaultValue={defaultValue}
    panelValues={panelValues}
    onValueChange={(next) => {
      if (selected.current === next) return;
      if (value === undefined) selected.current = next;
      onValueChange?.(next);
    }}
    {...props}
  >{children}</FoundationsTabsRoot></PanelRegistryContext.Provider>;
});
Tabs.displayName = "Tabs";

const TabsList = React.forwardRef<
  React.ElementRef<typeof FoundationsTabsList>,
  React.ComponentPropsWithoutRef<typeof FoundationsTabsList>
>(({ className, ...props }, ref) => (
  <FoundationsTabsList
    ref={ref}
    kind="secondary"
    className={cn(
      "inline-flex min-h-8 w-fit [&>.nv-tabs-scroll-container]:col-span-full [&>.nv-tabs-scroll-container]:w-full [&>.nv-tabs-scroll-container]:justify-between",
      className
    )}
    {...props}
  />
));
TabsList.displayName = "TabsList";

const TabsTrigger = React.forwardRef<
  React.ElementRef<typeof FoundationsTabsTrigger>,
  React.ComponentPropsWithoutRef<typeof FoundationsTabsTrigger>
>(({ className, ...props }, ref) => (
  <FoundationsTabsTrigger
    ref={ref}
    className={cn(
      "h-8 flex-1 whitespace-nowrap",
      className
    )}
    {...props}
  />
));
TabsTrigger.displayName = "TabsTrigger";

const TabsContent = React.forwardRef<
  React.ElementRef<typeof FoundationsTabsContent>,
  React.ComponentPropsWithoutRef<typeof FoundationsTabsContent>
>(({ className, value, ...props }, ref) => {
  const registerPanel = React.useContext(PanelRegistryContext);
  usePanelRegistrationEffect(() => registerPanel(value), [registerPanel, value]);
  return <FoundationsTabsContent
    ref={ref}
    value={value}
    unstyled
    className={cn(
      "block gap-0 p-0 mt-2 [&[hidden]]:hidden",
      className
    )}
    {...props}
  />;
});
TabsContent.displayName = "TabsContent";

const segmentedTabsListClassName = "h-10 items-center rounded-md bg-background-subtle p-1";
const segmentedTabTriggerClassName =
  "h-auto rounded-sm px-3 py-1.5 text-sm font-medium shadow-none transition-all aria-selected:bg-surface-base aria-selected:shadow-sm";

export {
  Tabs,
  TabsList,
  TabsTrigger,
  TabsContent,
  segmentedTabsListClassName,
  segmentedTabTriggerClassName,
};

