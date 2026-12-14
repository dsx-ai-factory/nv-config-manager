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
import { usePathname } from "next/navigation"
import { HorizontalNav } from "@nvidia/foundations-react-core/HorizontalNav"

import { NavItem } from "@/types/nav.types"
import { siteConfig } from "@/config/site"

interface MainNavProps {
  items?: NavItem[]
}

export function MainNav({ items }: Readonly<MainNavProps>) {
  const pathname = usePathname()
  const activeHref = items?.find(
    (item) =>
      item.href &&
      [item.href, ...(item.activePaths ?? [])].some(
        (path) => pathname === path || pathname.startsWith(`${path}/`)
      )
  )?.href ?? ""

  return (
    <div className="contents lg:flex lg:gap-10">
      <Link
        href="/"
        className="col-start-1 row-start-1 flex min-w-0 items-center text-body-bold-md sm:text-body-bold-lg sm:leading-[26px]"
        aria-label={siteConfig.name}
      >
        <span>{siteConfig.name}</span>
      </Link>
      {items?.length ? (
        <div className="col-span-2 row-start-2 min-w-0">
          <HorizontalNav
            value={activeHref}
            items={items.flatMap((item) => item.href ? [{
              value: item.href,
              href: item.href,
              children: item.title,
              disabled: item.disabled,
              className: "px-1.5 [--nav-padding-x:0.375rem] sm:px-4 sm:[--nav-padding-x:1rem]",
            }] : [])}
            renderLink={({ href, children }) => <Link href={href}>{children}</Link>}
          />
        </div>
      ) : null}
    </div>
  )
}
