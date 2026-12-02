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
  Badge as FoundationsBadge,
  type BadgeProps as FoundationsBadgeProps,
} from "@nvidia/foundations-react-core/Badge";
import type { BadgeVariantProps } from "@/lib/badge-variants";

import { cn } from "@/lib/utils";

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    BadgeVariantProps {}

const foundationsVariants = {
  default: { kind: "outline", color: "gray" },
  secondary: { kind: "outline", color: "gray" },
  destructive: { kind: "solid", color: "red" },
  outline: { kind: "outline", color: "gray" },
  NOT_STARTED: { kind: "solid", color: "gray" },
  IN_PROGRESS: { kind: "solid", color: "blue" },
  PENDING_APPROVAL: { kind: "solid", color: "yellow" },
  COMPLETE: { kind: "solid", color: "green" },
  UNREACHABLE: { kind: "solid", color: "gray" },
  FAILED: { kind: "solid", color: "red" },
  REJECTED: { kind: "solid", color: "red" },
  APPROVED: { kind: "solid", color: "green" },
} satisfies Record<
  NonNullable<BadgeProps["variant"]>,
  Pick<FoundationsBadgeProps, "kind" | "color">
>;

type FoundationsVariants = Pick<FoundationsBadgeProps, "kind" | "color" | "size">;

const classVariants = new Map<string, FoundationsVariants>([
  ["nv-badge--kind-outline", { kind: "outline" }],
  ["nv-badge--kind-solid", { kind: "solid" }],
  ["nv-badge--color-blue", { color: "blue" }],
  ["nv-badge--color-green", { color: "green" }],
  ["nv-badge--color-red", { color: "red" }],
  ["nv-badge--color-yellow", { color: "yellow" }],
  ["nv-badge--color-purple", { color: "purple" }],
  ["nv-badge--color-teal", { color: "teal" }],
  ["nv-badge--color-gray", { color: "gray" }],
  ["nv-badge--size-small", { size: "small" }],
  ["nv-badge--size-medium", { size: "medium" }],
  ["nv-badge--size-large", { size: "large" }],
]);

const Badge = React.forwardRef<HTMLDivElement, BadgeProps>(
  ({ className, variant, ...props }, ref) => {
    let treatment: FoundationsVariants = variant === null
      ? {}
      : foundationsVariants[variant ?? "default"];
    // Stage consumers pass badgeVariants through className rather than variant.
    // Select matching component props so default modifiers cannot compete with it.
    for (const token of className?.split(/\s+/) ?? []) {
      const overrides = classVariants.get(token);
      if (overrides) treatment = { ...treatment, ...overrides };
    }
    return (
      <FoundationsBadge {...treatment} asChild>
        <div ref={ref} className={cn(className)} {...props} />
      </FoundationsBadge>
    );
  }
);
Badge.displayName = "Badge";

export { Badge };
export { badgeVariants } from "@/lib/badge-variants";
