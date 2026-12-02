/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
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
      "md:text-title-md w-full w-80 space-y-legacy-2 space-y-legacy-4"))
      .toBe("text-body-regular-md text-primary hover:text-secondary md:text-title-md w-80 space-y-legacy-4");
  });
});
