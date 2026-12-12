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
import { TextArea as FoundationsTextArea } from "@nvidia/foundations-react-core/TextArea";

import { cn } from "@/lib/utils";

const Textarea = React.forwardRef<
  HTMLTextAreaElement,
  React.ComponentProps<"textarea">
>(({ className, rows = 2, ...props }, ref) => {
  const status =
    props["aria-invalid"] === true || props["aria-invalid"] === "true"
      ? "error"
      : undefined;

  return (
    <FoundationsTextArea
      className="w-full"
      ref={ref}
      resizeable="manual"
      status={status}
      attributes={{
        TextAreaElement: {
          ...props,
          rows,
          className: cn("min-h-[80px] w-full", className),
        },
      }}
    />
  );
});
Textarea.displayName = "Textarea";

export { Textarea };
