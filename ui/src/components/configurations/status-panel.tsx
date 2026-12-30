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

import { CircleAlert, FileX2, type LucideIcon } from "lucide-react";
import { StatusMessage } from "@nvidia/foundations-react-core/StatusMessage";

type StatusPanelProps = {
  title: string;
  description?: string;
  error?: boolean;
  icon?: LucideIcon;
  headingAs?: "h2" | "h3";
};

/** Takes the place of content that is empty or failed to load. */
export function StatusPanel({
  title,
  description,
  error,
  icon: Icon = error ? CircleAlert : FileX2,
  headingAs: Heading = "h3",
}: StatusPanelProps) {
  return (
    <StatusMessage
      role={error ? "alert" : undefined}
      size="small"
      className="max-w-full px-4 py-8 [overflow-wrap:anywhere]"
      slotMedia={<Icon aria-hidden className={error ? "size-8 text-feedback-danger" : "size-8 text-secondary"} />}
      slotHeading={<Heading>{title}</Heading>}
      slotSubheading={description}
    />
  );
}
