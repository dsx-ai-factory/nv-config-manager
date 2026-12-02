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

import * as React from "react";
import { Label as FoundationsLabel } from "@nvidia/foundations-react-core/Label";

import { cn } from "@/lib/utils";

type LabelProps = React.ComponentPropsWithoutRef<"label"> & {
  asChild?: boolean;
};

const Label = React.forwardRef<HTMLLabelElement, LabelProps>(
  ({ className, onMouseDown, ...props }, ref) => (
    <FoundationsLabel
      {...props}
      ref={ref}
      required={false}
      className={cn("peer-disabled:cursor-not-allowed peer-disabled:opacity-70", className)}
      onMouseDown={(event) => {
        // Keep Radix's double-click selection guard without blocking nested controls.
        if ((event.target as HTMLElement).closest("button, input, select, textarea")) return;
        onMouseDown?.(event);
        if (!event.defaultPrevented && event.detail > 1) event.preventDefault();
      }}
    />
  )
);
Label.displayName = "Label";

export { Label };
