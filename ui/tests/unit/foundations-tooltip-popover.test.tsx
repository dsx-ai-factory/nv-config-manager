// @vitest-environment jsdom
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
import * as React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  // Emulate only native popover visibility/toggle events. Kaizen's actual
  // composed components still own state, focus and dismissal.
  Object.defineProperties(HTMLElement.prototype, {
    showPopover: {
      configurable: true,
      value(this: HTMLElement) {
        if (this.hasAttribute("popover-open")) return;
        this.setAttribute("popover-open", "");
        const event = new Event("toggle");
        Object.defineProperty(event, "newState", { value: "open" });
        this.dispatchEvent(event);
      },
    },
    hidePopover: {
      configurable: true,
      value(this: HTMLElement) {
        if (!this.hasAttribute("popover-open")) return;
        this.removeAttribute("popover-open");
        const event = new Event("toggle");
        Object.defineProperty(event, "newState", { value: "closed" });
        this.dispatchEvent(event);
      },
    },
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("native Kaizen popovers", () => {
  it("keeps a custom side offset when CSS anchor positioning is available", () => {
    vi.stubGlobal("CSS", { supports: () => true });
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(100);
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(100);
    vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
      top: 100, bottom: 120, left: 100, right: 150, width: 50, height: 20, x: 100, y: 100, toJSON() {},
    });
    render(<Popover defaultOpen><PopoverTrigger>Options</PopoverTrigger><PopoverContent sideOffset={24}>Content</PopoverContent></Popover>);
    expect(screen.getByRole("dialog").style.top).toBe("144px");
  });
  it("composes native trigger/content refs, ARIA, portals and caller sizing", () => {
    const triggerRef = React.createRef<HTMLButtonElement>();
    const contentRef = React.createRef<HTMLDivElement>();
    const { container } = render(
      <Popover defaultOpen>
        <PopoverTrigger asChild ref={triggerRef}>
          <button>Pick a site</button>
        </PopoverTrigger>
        <PopoverContent
          ref={contentRef}
          aria-label="Site options"
          align="start"
          side="right"
          className="w-96 p-0"
        >
          <button>PDX01</button>
        </PopoverContent>
      </Popover>,
    );
    const trigger = screen.getByRole("button", { name: "Pick a site" });
    const content = screen.getByRole("dialog", { name: "Site options" });
    expect(triggerRef.current).toBe(trigger);
    expect(contentRef.current).toBe(content);
    expect(trigger.getAttribute("aria-controls")).toBe(content.id);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(content.getAttribute("popover")).toBe("manual");
    expect(content.classList.contains("nv-popover-content")).toBe(true);
    expect(content.classList.contains("w-96")).toBe(true);
    expect(content.classList.contains("p-4")).toBe(false);
    expect(content.getAttribute("data-side")).toBe("right");
    expect(content.getAttribute("data-align")).toBe("start");
    expect(container.contains(content)).toBe(false);
  });

  it("retains controlled trigger toggles, first input focus, inner actions and Escape dismissal", () => {
    const changed = vi.fn();
    const clicked = vi.fn();
    const action = vi.fn();
    function Harness() {
      const [open, setOpen] = React.useState(false);
      return (
        <Popover
          open={open}
          onOpenChange={(next) => {
            changed(next);
            setOpen(next);
          }}
        >
          <PopoverTrigger asChild>
            <button onClick={clicked}>Select device</button>
          </PopoverTrigger>
          <PopoverContent aria-label="Device options">
            <input aria-label="Search devices" />
            <button onClick={action}>Toggle device</button>
          </PopoverContent>
        </Popover>
      );
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Select device" }));
    expect(clicked).toHaveBeenCalledTimes(1);
    expect(changed).toHaveBeenCalledExactlyOnceWith(true);
    expect(document.activeElement).toBe(
      screen.getByRole("textbox", { name: "Search devices" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Toggle device" }));
    expect(action).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" });
    expect(changed.mock.calls).toEqual([[true], [false]]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("honors autofocus, Escape and outside cancellation with controlled refusal", () => {
    const changed = vi.fn();
    const opening = vi.fn((event: Event) => event.preventDefault());
    const escape = vi.fn((event: KeyboardEvent) => event.preventDefault());
    render(
      <Popover open onOpenChange={changed}>
        <PopoverTrigger>Menu</PopoverTrigger>
        <PopoverContent
          onOpenAutoFocus={opening}
          onEscapeKeyDown={escape}
          onPointerDownOutside={(event) => event.preventDefault()}
        >
          <input aria-label="Manual focus" />
        </PopoverContent>
      </Popover>,
    );
    expect(opening).toHaveBeenCalledTimes(1);
    expect(document.activeElement).not.toBe(screen.getByRole("textbox"));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.pointerDown(document.body);
    expect(escape).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog").getAttribute("data-state")).toBe("open");
  });
});

describe("native Kaizen tooltips", () => {
  it("retains the app delay override and provider skip-delay behavior", () => {
    vi.useFakeTimers();
    render(
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger>First hint</TooltipTrigger>
          <TooltipContent>First description</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger>Second hint</TooltipTrigger>
          <TooltipContent>Second description</TooltipContent>
        </Tooltip>
      </TooltipProvider>,
    );
    const first = screen.getByRole("button", { name: "First hint" });
    const second = screen.getByRole("button", { name: "Second hint" });
    fireEvent.pointerEnter(first);
    act(() => vi.advanceTimersByTime(699));
    expect(
      screen.getByText("First description").getAttribute("data-state"),
    ).toBe("closed");
    act(() => vi.advanceTimersByTime(1));
    expect(
      screen.getByText("First description").getAttribute("data-state"),
    ).toBe("open");
    fireEvent.pointerLeave(first);
    fireEvent.pointerEnter(second);
    expect(
      screen.getByText("Second description").getAttribute("data-state"),
    ).toBe("open");
  });

  it("composes slotted triggers, ARIA and native portalled content without stealing focus", () => {
    const triggerRef = React.createRef<HTMLButtonElement>();
    const contentRef = React.createRef<HTMLDivElement>();
    const { container } = render(
      <TooltipProvider>
        <Tooltip delayDuration={0}>
          <TooltipTrigger asChild ref={triggerRef}>
            <button aria-label="About synchronization">?</button>
          </TooltipTrigger>
          <TooltipContent
            ref={contentRef}
            side="left"
            align="start"
            className="caller-help"
          >
            Last successful synchronization
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>,
    );
    const trigger = screen.getByRole("button", {
      name: "About synchronization",
    });
    act(() => trigger.focus());
    const tooltip = screen.getByRole("tooltip");
    expect(triggerRef.current).toBe(trigger);
    expect(contentRef.current).toBe(tooltip);
    expect(trigger.getAttribute("aria-describedby")).toBe(tooltip.id);
    expect(tooltip.getAttribute("data-state")).toBe("open");
    expect(tooltip.classList.contains("nv-tooltip-content")).toBe(true);
    expect(tooltip.classList.contains("caller-help")).toBe(true);
    expect(tooltip.getAttribute("data-side")).toBe("left");
    expect(tooltip.hasAttribute("popover")).toBe(true);
    expect(container.contains(tooltip)).toBe(false);
    expect(document.activeElement).toBe(trigger);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(tooltip.getAttribute("data-state")).toBe("closed");
  });

  it("respects caller-controlled open state and root delay overrides", () => {
    const changed = vi.fn();
    render(
      <TooltipProvider delayDuration={250}>
        <Tooltip open={false} delayDuration={0} onOpenChange={changed}>
          <TooltipTrigger>Controlled hint</TooltipTrigger>
          <TooltipContent>Controlled description</TooltipContent>
        </Tooltip>
      </TooltipProvider>,
    );
    act(() => screen.getByRole("button", { name: "Controlled hint" }).focus());
    expect(changed).toHaveBeenCalledExactlyOnceWith(true);
    expect(screen.getByRole("tooltip").getAttribute("data-state")).toBe(
      "closed",
    );
  });
});
