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
import { SwitchInput, SwitchRoot } from "@nvidia/foundations-react-core/Switch"

import { cn } from "@/lib/utils"

const Switch = React.forwardRef<
  HTMLInputElement,
  Omit<React.ComponentPropsWithoutRef<typeof SwitchInput>, "type">
>(({ className, onKeyDown, ...props }, ref) => (
  <SwitchRoot className="shrink-0">
    <SwitchInput
      ref={ref}
      className={cn("peer shrink-0", className)}
      {...props}
      onKeyDown={(event) => {
        onKeyDown?.(event)
        if (event.key === "Enter" && !event.defaultPrevented) {
          // Preserve switch activation without implicitly submitting the form.
          event.preventDefault()
          if (!event.currentTarget.disabled && !event.currentTarget.readOnly) {
            event.currentTarget.click()
          }
        }
      }}
    />
  </SwitchRoot>
))
Switch.displayName = "Switch"

export { Switch }
