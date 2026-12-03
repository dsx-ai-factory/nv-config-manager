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
import * as RadioGroupPrimitive from "@radix-ui/react-radio-group";
import { Circle } from "lucide-react";
import { RadioGroupRoot as FoundationsRadioGroupRoot } from "@nvidia/foundations-react-core/RadioGroup";

import { cn } from "@/lib/utils";

const RadioGroup = React.forwardRef<
  React.ElementRef<typeof RadioGroupPrimitive.Root>,
  React.ComponentPropsWithoutRef<typeof RadioGroupPrimitive.Root>
>(({ className, ...props }, ref) => {
  return (
    <FoundationsRadioGroupRoot
      asChild
      required={props.required ?? false}
      orientation={props.orientation}
    >
      <RadioGroupPrimitive.Root
        className={cn("grid gap-2", className)}
        {...props}
        ref={ref}
      />
    </FoundationsRadioGroupRoot>
  );
});
RadioGroup.displayName = RadioGroupPrimitive.Root.displayName;

const RadioGroupItem = React.forwardRef<
  React.ElementRef<typeof RadioGroupPrimitive.Item>,
  React.ComponentPropsWithoutRef<typeof RadioGroupPrimitive.Item>
>(({ className, ...props }, ref) => {
  return (
    <RadioGroupPrimitive.Item
      ref={ref}
      className={cn(
        // Bridge native :checked styling to Radix's data-state markers.
        "nv-radio-group-input group/radio cursor-pointer hover:border-interaction-hover hover:bg-interaction-hover data-[state=checked]:border-[5px] data-[state=checked]:border-interaction-primary-base data-[state=checked]:bg-[var(--text-color-accent-black)] data-[state=checked]:hover:border-interaction-primary-hover disabled:cursor-not-allowed disabled:border-disabled disabled:bg-interaction-disabled disabled:text-disabled disabled:data-[state=checked]:border-transparent disabled:data-[state=checked]:bg-[var(--border-color-interaction-disabled)] aria-invalid:border-feedback-danger",
        className,
      )}
      {...props}
    >
      <RadioGroupPrimitive.Indicator className="flex items-center justify-center">
        <Circle className="h-[6px] w-[6px] fill-current text-[var(--text-color-accent-black)] group-disabled/radio:text-[var(--border-color-interaction-disabled)]" />
      </RadioGroupPrimitive.Indicator>
    </RadioGroupPrimitive.Item>
  );
});
RadioGroupItem.displayName = RadioGroupPrimitive.Item.displayName;

export { RadioGroup, RadioGroupItem };
