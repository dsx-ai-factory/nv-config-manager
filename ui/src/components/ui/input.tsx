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
import { InputShell } from "@nvidia/foundations-react-core/InputShell";
import { TextInput } from "@nvidia/foundations-react-core/TextInput";

import { cn } from "@/lib/utils";

export type InputProps = React.InputHTMLAttributes<HTMLInputElement>;

const textInputTypes = new Set([
  "text", "search", "email", "url", "tel", "password", "number",
]);

const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ className, type = "text", ...props }, ref) => {
    const status =
      props["aria-invalid"] === true || props["aria-invalid"] === "true"
        ? "error"
        : undefined;

    if (type === "hidden") {
      return <input {...props} type={type} className={className} ref={ref} />;
    }

    if (textInputTypes.has(type)) {
      return (
        <TextInput
          type={type}
          ref={ref}
          className={cn("w-full", className)}
          dismissible={false}
          status={status}
          // Native attributes retain numeric values, input size, and event targets.
          attributes={{ Input: props }}
        />
      );
    }

    // Date/time inputs keep their native picker instead of adding a new action.
    return (
      <InputShell className={cn("w-full", className)} disableFocusRedirect={type === "file"}>
        <input {...props} type={type} data-status={status} ref={ref} />
      </InputShell>
    );
  }
);
Input.displayName = "Input";

export { Input };
