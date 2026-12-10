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
import { describe, expect, it } from "vitest";
import { cn } from "@/lib/utils";

describe("Foundations class merging", () => {
  it.each([
    ["text-body-regular-md", "text-primary"],
    ["text-label-semibold-sm", "text-feedback-danger"],
    ["text-display-lg", "text-secondary"],
    ["text-mono-md", "text-brand"],
  ])("keeps %s independently of %s", (typography, color) => {
    expect(cn(typography, color)).toBe(`${typography} ${color}`);
    expect(cn(color, typography)).toBe(`${color} ${typography}`);
  });

  it("lets callers replace a whole typography recipe without removing color", () => {
    expect(cn("text-title-lg text-primary", "text-title-md text-secondary"))
      .toBe("text-title-md text-secondary");
    expect(cn("text-body-regular-md", "text-label-semibold-sm"))
      .toBe("text-label-semibold-sm");
  });

  it("removes earlier individual typography properties when a recipe replaces them", () => {
    expect(cn("font-mono text-[18px] font-bold leading-none", "text-body-regular-md"))
      .toBe("text-body-regular-md");
  });

  it("keeps responsive/state scopes and functional layout overrides independent", () => {
    expect(cn("text-body-regular-md md:text-title-lg text-primary hover:text-secondary",
      "md:text-title-md w-full w-80 gap-2 gap-4"))
      .toBe("text-body-regular-md text-primary hover:text-secondary md:text-title-md w-80 gap-4");
  });
});
