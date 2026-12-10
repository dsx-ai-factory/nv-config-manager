"use client";

/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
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
