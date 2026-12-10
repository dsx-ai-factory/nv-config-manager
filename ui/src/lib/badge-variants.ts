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
import { cva, type VariantProps } from "class-variance-authority";

export const badgeVariants = cva("nv-badge", {
  variants: {
    variant: {
      default: "nv-badge--kind-solid nv-badge--color-teal",
      secondary: "nv-badge--kind-outline nv-badge--color-gray",
      destructive: "nv-badge--kind-solid nv-badge--color-red",
      outline: "nv-badge--kind-outline nv-badge--color-gray",
      NOT_STARTED: "nv-badge--kind-solid nv-badge--color-gray",
      IN_PROGRESS: "nv-badge--kind-solid nv-badge--color-blue",
      PENDING_APPROVAL: "nv-badge--kind-solid nv-badge--color-yellow",
      COMPLETE: "nv-badge--kind-solid nv-badge--color-green",
      UNREACHABLE: "nv-badge--kind-solid nv-badge--color-purple",
      FAILED: "nv-badge--kind-solid nv-badge--color-red",
      REJECTED: "nv-badge--kind-solid nv-badge--color-red",
      APPROVED: "nv-badge--kind-solid nv-badge--color-green",
    },
  },
  defaultVariants: { variant: "default" },
});

export type BadgeVariantProps = VariantProps<typeof badgeVariants>;
export type BadgeVariant = BadgeVariantProps["variant"];
