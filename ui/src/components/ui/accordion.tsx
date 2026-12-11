"use client"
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

import * as React from "react"
import {
  AccordionRoot as FoundationsAccordionRoot,
  AccordionItem as FoundationsAccordionItem,
  AccordionTrigger as FoundationsAccordionTrigger,
  AccordionContent as FoundationsAccordionContent,
  useAccordionItemContext,
  type AccordionRootProps,
} from "@nvidia/foundations-react-core/Accordion"

import { cn } from "@/lib/utils"

type AccordionProps = Omit<AccordionRootProps, "multiple" | "value" | "defaultValue" | "onValueChange" | "collapsible"> & (
  | { type: "single"; value?: string; defaultValue?: string; collapsible?: boolean; onValueChange?: (value: string) => void }
  | { type: "multiple"; value?: string[]; defaultValue?: string[]; onValueChange?: (value: string[]) => void }
)

const Accordion = React.forwardRef<
  HTMLDivElement,
  AccordionProps
>((props, ref) => {
  if (props.type === "multiple") {
    const { type: _type, ...nativeProps } = props
    return <FoundationsAccordionRoot {...nativeProps} multiple ref={ref} />
  }
  const { type: _type, collapsible = false, ...nativeProps } = props
  return <FoundationsAccordionRoot {...nativeProps} collapsible={collapsible} ref={ref} />
})
Accordion.displayName = "Accordion"

const ItemIdsContext = React.createContext({ trigger: "", content: "" })

const AccordionItem = React.forwardRef<
  HTMLDetailsElement,
  React.ComponentPropsWithoutRef<typeof FoundationsAccordionItem>
>(({ children, id: suppliedId, ...props }, ref) => {
  const generatedId = React.useId()
  const id = suppliedId ?? generatedId
  return <ItemIdsContext.Provider value={{ trigger: `${id}-trigger`, content: `${id}-content` }}>
    <FoundationsAccordionItem {...props} id={suppliedId} ref={ref}>{children}</FoundationsAccordionItem>
  </ItemIdsContext.Provider>
})
AccordionItem.displayName = "AccordionItem"

const AccordionTrigger = React.forwardRef<
  HTMLElement,
  React.ComponentPropsWithoutRef<typeof FoundationsAccordionTrigger>
>(({ className, ...props }, ref) => {
  const { open } = useAccordionItemContext()
  const ids = React.useContext(ItemIdsContext)
  return <FoundationsAccordionTrigger
      ref={ref}
      role="button"
      id={ids.trigger}
      aria-expanded={open}
      aria-controls={open ? ids.content : undefined}
      className={cn(
        "px-0 py-4 text-body-semibold-lg",
        className
      )}
      {...props}
    />
})
AccordionTrigger.displayName = "AccordionTrigger"

const AccordionContent = React.forwardRef<
  HTMLDivElement,
  React.ComponentPropsWithoutRef<typeof FoundationsAccordionContent> & { forceMount?: true }
>(({ className, forceMount, ...props }, ref) => {
  const { open } = useAccordionItemContext()
  const ids = React.useContext(ItemIdsContext)
  if (!open && !forceMount) return null
  return <FoundationsAccordionContent
    ref={ref}
    id={ids.content}
    role="region"
    aria-labelledby={ids.trigger}
    className={cn("px-0 pt-0 pb-4 text-body-regular-md leading-5", className)}
    {...props}
  />
})

AccordionContent.displayName = "AccordionContent"

export { Accordion, AccordionItem, AccordionTrigger, AccordionContent }
