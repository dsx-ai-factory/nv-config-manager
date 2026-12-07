"use client";

/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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

import type { HTMLAttributes, ReactNode } from "react";
import { PageHeader as FoundationsPageHeader } from "@nvidia/foundations-react-core/PageHeader";

import { cn } from "@/lib/utils";

type PageHeaderProps = Omit<HTMLAttributes<HTMLDivElement>, "title" | "children"> & {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  headingAs?: "h1" | "h3";
  headingClassName?: string;
  descriptionClassName?: string;
};

export function PageHeader({
  title,
  description,
  actions,
  headingAs: Heading = "h1",
  headingClassName,
  descriptionClassName,
  ...props
}: PageHeaderProps) {
  return (
    <FoundationsPageHeader
      {...props}
      kind="flat"
      slotHeading={
        <Heading className={cn("text-title-2xl leading-10 tracking-[-0.025em]", headingClassName)}>{title}</Heading>
      }
      slotDescription={description ? (
        <p className={cn("text-body-regular-md text-secondary", descriptionClassName)}>
          {description}
        </p>
      ) : undefined}
      slotActions={actions}
    />
  );
}
