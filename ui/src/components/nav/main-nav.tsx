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
import Link from "next/link"

import { NavItem } from "@/types/nav.types"
import { siteConfig } from "@/config/site"
import { cn } from "@/lib/utils"

interface MainNavProps {
  items?: NavItem[]
}

export function MainNav({ items }: Readonly<MainNavProps>) {
  return (
    <div className="contents sm:flex sm:items-center sm:gap-density-2xl md:gap-density-3xl">
      <Link
        href="/"
        className="col-start-1 row-start-1 flex min-w-0 items-center text-body-bold-md"
        aria-label={siteConfig.name}
      >
        <span>{siteConfig.name}</span>
      </Link>
      {items?.length ? (
        <nav className="col-span-2 row-start-2 flex min-w-0 flex-wrap gap-x-density-2xl gap-y-density-md">
          {items?.map(
            (item) =>
              item.href && (
                <Link
                  key={item.href}
                  href={item.href}
                  className={cn(
                    "flex items-center text-body-regular-md text-secondary",
                    item.disabled && "cursor-not-allowed opacity-80"
                  )}
                >
                  {item.title}
                </Link>
              )
          )}
        </nav>
      ) : null}
    </div>
  )
}
