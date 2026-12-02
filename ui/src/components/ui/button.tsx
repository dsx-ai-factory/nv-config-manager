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
  Button as FoundationsButton,
  type ButtonProps as FoundationsButtonProps,
} from "@nvidia/foundations-react-core/Button";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "nv-button",
  {
    variants: {
      variant: {
        default: "nv-button--kind-primary nv-button--color-brand",
        destructive: "nv-button--kind-primary nv-button--color-danger",
        approval: "nv-button--kind-primary nv-button--color-brand",
        outline: "nv-button--kind-secondary nv-button--color-neutral",
        secondary: "nv-button--kind-secondary nv-button--color-neutral",
        ghost: "nv-button--kind-tertiary nv-button--color-neutral",
        link: "nv-button--kind-tertiary nv-button--color-brand",
      },
      size: {
        default: "nv-button--size-medium",
        sm: "nv-button--size-small",
        lg: "nv-button--size-large",
        icon: "nv-button--size-medium aspect-square px-0",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

const foundationsVariants = {
  default: { kind: "primary", color: "brand" },
  destructive: { kind: "primary", color: "danger" },
  approval: { kind: "primary", color: "brand" },
  outline: { kind: "secondary", color: "neutral" },
  secondary: { kind: "secondary", color: "neutral" },
  ghost: { kind: "tertiary", color: "neutral" },
  link: { kind: "tertiary", color: "brand" },
} satisfies Record<
  NonNullable<ButtonProps["variant"]>,
  Pick<FoundationsButtonProps, "kind" | "color">
>;

const foundationsSizes = {
  default: "medium",
  sm: "small",
  lg: "large",
  icon: "medium",
} satisfies Record<
  NonNullable<ButtonProps["size"]>,
  FoundationsButtonProps["size"]
>;

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, type, children, ...props }, ref) => {
    const isNativeButton =
      !asChild || (React.isValidElement(children) && children.type === "button");

    return (
      <FoundationsButton
        {...props}
        {...foundationsVariants[variant ?? "default"]}
        size={foundationsSizes[size ?? "default"]}
        asChild={asChild}
        className={cn(size === "icon" && "aspect-square px-0", className)}
        ref={ref}
        // Preserve native implicit submission; links must not receive a button type.
        type={type ?? (isNativeButton ? "submit" : undefined)}
      >
        {/* Retain Radix's child/parent event composition, including prevented events. */}
        {asChild ? <Slot>{children}</Slot> : children}
      </FoundationsButton>
    );
  }
);
Button.displayName = "Button";

export { Button, buttonVariants };
