/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import { expect, it, vi } from "vitest";

// Shared helpers must be usable without evaluating the client component module.
vi.mock("@/components/ui/badge", () => {
  throw new Error("Server utilities must not import the client Badge module");
});

import { badgeVariants } from "@/lib/badge-variants";
import { cn, handleBadgeClassName } from "@/lib/utils";

it("evaluates badge recipes and shared utilities without loading client Badge", () => {
  expect(handleBadgeClassName("IN_PROGRESS")).toContain("nv-badge--color-blue");
  expect(badgeVariants({ variant: "FAILED", className: "truncate" }))
    .toBe("nv-badge nv-badge--kind-solid nv-badge--color-red truncate");
  expect(cn("w-24", "w-32")).toBe("w-32");
});
