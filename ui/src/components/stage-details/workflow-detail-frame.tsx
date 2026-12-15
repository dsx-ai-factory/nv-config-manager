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

import { useLayoutEffect, useState, type ReactNode } from "react";

import { PageContainer } from "@/components/layout/page-container";

export const workflowStagesDefaultSize = "360px";

export function WorkflowDetailFrame({ children }: { children: ReactNode }) {
  const [chromeHeight, setChromeHeight] = useState(0);

  useLayoutEffect(() => {
    const header = document.querySelector<HTMLElement>("header");
    const footer = header?.parentElement?.querySelector<HTMLElement>(":scope > footer");
    const measure = () => setChromeHeight(
      (header?.getBoundingClientRect().height ?? 0) +
      (footer?.getBoundingClientRect().height ?? 0),
    );
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    if (header) observer?.observe(header);
    if (footer) observer?.observe(footer);
    window.addEventListener("resize", measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, []);

  return (
    <PageContainer
      as="main"
      className="flex min-h-64 flex-col gap-8"
      style={{ height: `calc(100dvh - ${chromeHeight}px)` }}
    >
      {children}
    </PageContainer>
  );
}
