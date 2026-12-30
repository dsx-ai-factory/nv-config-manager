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

import { useSearchParams } from "next/navigation";
import type { ReactNode, MouseEvent } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { ConfigFile } from "@/types/config-store.types";

export type FileType = ConfigFile["file_type"];

export function useFileType(): FileType {
  return useSearchParams()?.get("file_type") === "backup" ? "backup" : "intended";
}

export function fileUrl(uuid: string, type: FileType, filename?: string, history = false) {
  const path = filename ? "/" + encodeURIComponent(filename) : "";
  return `/device/${encodeURIComponent(uuid)}${path}${history ? "/history" : ""}?file_type=${type}`;
}

/** Primary tabs whose selected line sits on the border below the list. */
export const primaryTabStyles = {
  list: "[--border-color-interaction-selected:var(--color-brand)]",
  trigger: "h-10 px-4 before:-bottom-px after:-bottom-px",
};

export function ConfigTabs({ type, children }: { type: FileType; children: ReactNode }) {
  return (
    <Tabs
      value={type}
      onValueChange={(value) => {
        const url = new URL(window.location.href);
        url.searchParams.set("file_type", value);
        window.history.replaceState(null, "", url);
      }}
    >
      <div className="border-b border-base">
        <TabsList
          kind="primary"
          aria-label="Configuration type"
          className={primaryTabStyles.list}
        >
          <TabsTrigger className={primaryTabStyles.trigger} value="intended">
            Intended
          </TabsTrigger>
          <TabsTrigger className={primaryTabStyles.trigger} value="backup">
            Backup
          </TabsTrigger>
        </TabsList>
      </div>
      <TabsContent className="mt-4" value={type}>
        {children}
      </TabsContent>
    </Tabs>
  );
}

// Leave native link gestures and text selection alone.
export function openRow(event: MouseEvent<HTMLTableRowElement>) {
  const target = event.target as Element;
  if (target.closest("a, button, label, input") || window.getSelection()?.toString()) return;
  const cell = target.closest("td");
  const checkbox = cell?.cellIndex === 0 ? cell.querySelector("input") : null;
  if (checkbox) checkbox.click();
  else event.currentTarget.querySelector("a")?.click();
}

export function Timestamp({ value }: { value: string }) {
  const date = new Date(value);
  return (
    <time dateTime={value} title={date.toLocaleString()}>
      {date.toLocaleDateString()} {date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
    </time>
  );
}
