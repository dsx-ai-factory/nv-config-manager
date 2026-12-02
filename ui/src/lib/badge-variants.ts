/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import { cva, type VariantProps } from "class-variance-authority";

// Keep the class recipe usable by status labels that do not render this adapter.
export const badgeVariants = cva("nv-badge", {
  variants: {
    variant: {
      default: "nv-badge--kind-outline nv-badge--color-gray",
      secondary: "nv-badge--kind-outline nv-badge--color-gray",
      destructive: "nv-badge--kind-solid nv-badge--color-red",
      outline: "nv-badge--kind-outline nv-badge--color-gray",
      NOT_STARTED: "nv-badge--kind-solid nv-badge--color-gray",
      IN_PROGRESS: "nv-badge--kind-solid nv-badge--color-blue",
      PENDING_APPROVAL: "nv-badge--kind-solid nv-badge--color-yellow",
      COMPLETE: "nv-badge--kind-solid nv-badge--color-green",
      UNREACHABLE: "nv-badge--kind-solid nv-badge--color-gray",
      FAILED: "nv-badge--kind-solid nv-badge--color-red",
      REJECTED: "nv-badge--kind-solid nv-badge--color-red",
      APPROVED: "nv-badge--kind-solid nv-badge--color-green",
    },
  },
  defaultVariants: { variant: "default" },
});

export type BadgeVariantProps = VariantProps<typeof badgeVariants>;
export type BadgeVariant = BadgeVariantProps["variant"];
