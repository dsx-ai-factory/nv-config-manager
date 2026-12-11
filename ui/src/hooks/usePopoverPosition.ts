"use client";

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
import {
  useLayoutEffect,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";

interface PopoverPositionOptions {
  open: boolean;
  triggerRef: RefObject<HTMLElement | null>;
  contentRef: RefObject<HTMLElement | null>;
  align?: "start" | "end" | "center";
  side?: "top" | "bottom" | "left" | "right";
  sideOffset?: number;
  constrainToViewport?: boolean;
}

interface Position {
  top: number;
  left: number;
}

interface PopoverPositionStyle extends CSSProperties {
  positionAnchor: "auto";
  positionArea: "none";
  positionTryFallbacks: "none";
}

export function usePopoverPosition({
  open,
  triggerRef,
  contentRef,
  align = "start",
  side = "bottom",
  sideOffset = 4,
  constrainToViewport = false,
}: PopoverPositionOptions): CSSProperties | undefined {
  const [position, setPosition] = useState<Position>();
  const nativePositioning = !constrainToViewport && sideOffset === 4 &&
    typeof CSS !== "undefined" &&
    CSS.supports("position-anchor", "--anchor") &&
    CSS.supports("position-area", "bottom");

  useLayoutEffect(() => {
    if (!open || nativePositioning) return;

    const trigger = triggerRef.current;
    const content = contentRef.current;
    if (!trigger || !content) return;

    const updatePosition = () => {
      const width = content.offsetWidth;
      const height = content.offsetHeight;
      if (!width || !height) return;

      const bounds = trigger.getBoundingClientRect();
      const viewportWidth = document.documentElement.clientWidth;
      const viewportHeight = window.innerHeight;
      const edge = 8;
      const gap = sideOffset;
      const below = viewportHeight - bounds.bottom - gap - edge;
      const above = bounds.top - gap - edge;
      let preferredTop =
        height <= below || below >= above
          ? bounds.bottom + gap
          : bounds.top - height - gap;
      let preferredLeft =
        align === "end"
          ? bounds.right - width
          : align === "center"
            ? bounds.left + (bounds.width - width) / 2
            : bounds.left;
      if (side === "top") {
        preferredTop =
          height <= above || above >= below
            ? bounds.top - height - gap
            : bounds.bottom + gap;
      } else if (side === "left" || side === "right") {
        const right = viewportWidth - bounds.right - gap - edge;
        const left = bounds.left - gap - edge;
        const useRight =
          side === "right"
            ? width <= right || right >= left
            : !(width <= left || left >= right);
        preferredLeft = useRight
          ? bounds.right + gap
          : bounds.left - width - gap;
        preferredTop =
          align === "start"
            ? bounds.top
            : align === "end"
              ? bounds.bottom - height
              : bounds.top + (bounds.height - height) / 2;
      }
      const next = {
        top: Math.max(
          edge,
          Math.min(preferredTop, viewportHeight - height - edge),
        ),
        left: Math.max(
          edge,
          Math.min(preferredLeft, viewportWidth - width - edge),
        ),
      };

      setPosition((current) =>
        current?.top === next.top && current.left === next.left
          ? current
          : next,
      );
    };

    updatePosition();
    const observer = new ResizeObserver(updatePosition);
    observer.observe(trigger);
    observer.observe(content);
    content.addEventListener("toggle", updatePosition);
    window.addEventListener("resize", updatePosition, { passive: true });
    window.addEventListener("scroll", updatePosition, {
      capture: true,
      passive: true,
    });

    return () => {
      observer.disconnect();
      content.removeEventListener("toggle", updatePosition);
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [
    open,
    triggerRef,
    contentRef,
    align,
    side,
    sideOffset,
    nativePositioning,
  ]);

  if (!open || nativePositioning || !position) return undefined;

  const style: PopoverPositionStyle = {
    position: "fixed",
    inset: "auto",
    top: position.top,
    left: position.left,
    margin: 0,
    positionAnchor: "auto",
    positionArea: "none",
    positionTryFallbacks: "none",
  };
  return style;
}
