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
import * as React from "react"
import { BannerRoot, BannerLayout, BannerContent, BannerHeader, BannerHeading } from "@nvidia/foundations-react-core/Banner"

import { cn } from "@/lib/utils"

type AlertProps = React.HTMLAttributes<HTMLDivElement> & {
  variant?: "default" | "destructive" | null;
};

const Alert = React.forwardRef<HTMLDivElement, AlertProps>(
  ({ className, variant, children, ...props }, ref) => (
    <BannerRoot
      ref={ref}
      role="alert"
      kind="inline"
      status={variant === "destructive" ? "error" : "info"}
      className={cn("w-full", className)}
      {...props}
    >
      <BannerLayout>
        <BannerContent>
          <BannerHeader className="relative w-full [&>svg~*]:pl-7 [&>svg]:absolute [&>svg]:left-0 [&>svg]:top-1">
            {children}
          </BannerHeader>
        </BannerContent>
      </BannerLayout>
    </BannerRoot>
  )
)
Alert.displayName = "Alert"

const AlertTitle = React.forwardRef<
  HTMLHeadingElement,
  React.HTMLAttributes<HTMLHeadingElement>
>(({ className, children, ...props }, ref) => (
  <BannerHeading asChild>
    <h5
      ref={ref}
      className={cn("text-title-md", className)}
      {...props}
    >
      {children}
    </h5>
  </BannerHeading>
))
AlertTitle.displayName = "AlertTitle"

const AlertDescription = React.forwardRef<
  HTMLParagraphElement,
  React.HTMLAttributes<HTMLParagraphElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn("text-body-regular-md", className)}
    {...props}
  />
))
AlertDescription.displayName = "AlertDescription"

export { Alert, AlertTitle, AlertDescription }
