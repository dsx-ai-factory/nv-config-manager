// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import * as React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Foundations popover presentation with retained Radix behavior", () => {
  it("retains body portals, native refs/ARIA, caller sizing and Floating UI variables", () => {
    const triggerRef = React.createRef<HTMLButtonElement>();
    const contentRef = React.createRef<HTMLDivElement>();
    const { container } = render(
      <Popover defaultOpen>
        <PopoverTrigger asChild ref={triggerRef}><button>Pick a site</button></PopoverTrigger>
        <PopoverContent ref={contentRef} id="site-options" aria-label="Site options" side="right"
          align="start" sideOffset={8} avoidCollisions={false} collisionPadding={12}
          className="w-[var(--radix-popover-trigger-width)] p-0 max-h-[70vh] overflow-y-auto"
          data-options="sites">
          <button>PDX01</button>
        </PopoverContent>
      </Popover>
    );
    const trigger = screen.getByRole("button", { name: "Pick a site" });
    const content = screen.getByRole("dialog", { name: "Site options" });
    expect(triggerRef.current).toBe(trigger);
    expect(contentRef.current).toBe(content);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(trigger.getAttribute("aria-controls")).not.toBeNull();
    expect(content.id).toBe("site-options");
    expect(container.contains(content)).toBe(false);
    expect(content.parentElement?.parentElement).toBe(document.body);
    expect(content.getAttribute("data-options")).toBe("sites");
    expect(content.getAttribute("data-side")).toBe("right");
    expect(content.getAttribute("data-align")).toBe("start");
    expect(content.classList.contains("w-[var(--radix-popover-trigger-width)]")).toBe(true);
    expect(content.classList.contains("p-0")).toBe(true);
    expect(content.classList.contains("p-4")).toBe(false);
    expect(content.classList.contains("max-h-[70vh]")).toBe(true);
    expect(content.classList.contains("bg-surface-overlay")).toBe(true);
    expect(content.classList.contains("rounded-md")).toBe(true);
    expect(contentRef.current?.style.getPropertyValue("--radix-popover-trigger-width"))
      .toBe("var(--radix-popper-anchor-width)");
    expect(content.hasAttribute("popover")).toBe(false);
    expect(trigger.hasAttribute("popovertarget")).toBe(false);
  });

  it("keeps controlled opening, trigger composition and one callback per toggle", () => {
    const changed = vi.fn();
    const childClick = vi.fn();
    function Harness() {
      const [open, setOpen] = React.useState(false);
      return (
        <Popover open={open} onOpenChange={(next) => { changed(next); setOpen(next); }}>
          <PopoverTrigger asChild><button onClick={childClick}>Account</button></PopoverTrigger>
          <PopoverContent aria-label="Account options">Role information</PopoverContent>
        </Popover>
      );
    }
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: "Account" });
    fireEvent.click(trigger);
    expect(childClick).toHaveBeenCalledTimes(1);
    expect(changed).toHaveBeenCalledExactlyOnceWith(true);
    expect(screen.getByRole("dialog", { name: "Account options" }).textContent).toBe("Role information");
    fireEvent.click(trigger);
    expect(childClick).toHaveBeenCalledTimes(2);
    expect(changed.mock.calls).toEqual([[true], [false]]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("preserves search autofocus, inner actions, Escape dismissal and trigger focus restoration", async () => {
    const triggerRef = React.createRef<HTMLButtonElement>();
    const action = vi.fn();
    const changed = vi.fn();
    render(
      <Popover onOpenChange={changed}>
        <PopoverTrigger ref={triggerRef}>Select device</PopoverTrigger>
        <PopoverContent aria-label="Device options">
          <input aria-label="Search devices" />
          <button onClick={action}>Toggle device</button>
        </PopoverContent>
      </Popover>
    );
    fireEvent.click(screen.getByRole("button", { name: "Select device" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Search devices" })));
    fireEvent.click(screen.getByRole("button", { name: "Toggle device" }));
    expect(action).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("dialog", { name: "Device options" })).not.toBeNull();
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await waitFor(() => expect(document.activeElement).toBe(triggerRef.current));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(changed.mock.calls).toEqual([[true], [false]]);
  });

  it("honors trigger and autofocus cancellation without adding native focus behavior", async () => {
    const changed = vi.fn();
    const opened = vi.fn((event: Event) => event.preventDefault());
    const closed = vi.fn((event: Event) => event.preventDefault());
    const { rerender } = render(
      <Popover onOpenChange={changed}>
        <PopoverTrigger onClick={(event) => event.preventDefault()}>Cancelled popover</PopoverTrigger>
        <PopoverContent>Cancelled content</PopoverContent>
      </Popover>
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancelled popover" }));
    expect(changed).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    rerender(
      <Popover onOpenChange={changed}>
        <PopoverTrigger>Manual focus</PopoverTrigger>
        <PopoverContent onOpenAutoFocus={opened} onCloseAutoFocus={closed}>
          <input aria-label="Unfocused field" />
        </PopoverContent>
      </Popover>
    );
    const trigger = screen.getByRole("button", { name: "Manual focus" });
    act(() => trigger.focus());
    fireEvent.click(trigger);
    expect(opened).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(trigger);
    fireEvent.keyDown(trigger, { key: "Escape" });
    await waitFor(() => expect(closed).toHaveBeenCalledTimes(1));
    expect(changed.mock.calls).toEqual([[true], [false]]);
  });

  it("keeps cancellable Escape, pointer-outside and focus-outside notifications", async () => {
    const changed = vi.fn();
    const escaped = vi.fn((event: KeyboardEvent) => event.preventDefault());
    const pointerOutside = vi.fn((event: Event) => event.preventDefault());
    const focusOutside = vi.fn((event: Event) => event.preventDefault());
    const interactOutside = vi.fn();
    render(
      <>
        <button>Outside</button>
        <Popover defaultOpen onOpenChange={changed}>
          <PopoverTrigger>Menu</PopoverTrigger>
          <PopoverContent aria-label="Cancellable menu" onEscapeKeyDown={escaped}
            onPointerDownOutside={pointerOutside} onFocusOutside={focusOutside}
            onInteractOutside={interactOutside}>
            <button>Inside</button>
          </PopoverContent>
        </Popover>
      </>
    );
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(escaped).toHaveBeenCalledTimes(1);
    fireEvent.pointerDown(screen.getByRole("button", { name: "Outside" }), { pointerType: "mouse" });
    expect(pointerOutside).toHaveBeenCalledTimes(1);
    act(() => screen.getByRole("button", { name: "Outside" }).focus());
    expect(focusOutside).toHaveBeenCalledTimes(1);
    expect(interactOutside).toHaveBeenCalledTimes(2);
    expect(changed).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Cancellable menu" })).not.toBeNull();
  });

  it("retains modal focus trapping and hides outside content from assistive technology", async () => {
    render(
      <>
        <button>Outside</button>
        <Popover defaultOpen modal>
          <PopoverTrigger>Modal menu</PopoverTrigger>
          <PopoverContent aria-label="Modal options">
            <input aria-label="Inside field" />
          </PopoverContent>
        </Popover>
      </>
    );
    const input = screen.getByRole("textbox", { name: "Inside field" });
    expect(document.activeElement).toBe(input);
    expect(screen.queryByRole("button", { name: "Outside" })).toBeNull();
    const outside = screen.getByRole("button", { name: "Outside", hidden: true });
    act(() => outside.focus());
    await waitFor(() => expect(document.activeElement).toBe(input));
  });
});

describe("Foundations tooltip presentation with retained Radix behavior", () => {
  it("keeps the 700ms default delay and provider skip-delay window", () => {
    vi.useFakeTimers();
    render(
      <TooltipProvider disableHoverableContent>
        <Tooltip>
          <TooltipTrigger>First hint</TooltipTrigger>
          <TooltipContent>First description</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger>Second hint</TooltipTrigger>
          <TooltipContent>Second description</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
    const first = screen.getByRole("button", { name: "First hint" });
    const second = screen.getByRole("button", { name: "Second hint" });
    fireEvent.pointerMove(first, { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(699));
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => vi.advanceTimersByTime(1));
    expect(screen.getByRole("tooltip").textContent).toBe("First description");
    fireEvent.pointerLeave(first);
    expect(screen.queryByRole("tooltip")).toBeNull();
    fireEvent.pointerMove(second, { pointerType: "mouse" });
    expect(screen.getByRole("tooltip").textContent).toBe("Second description");
    fireEvent.pointerLeave(second);
    act(() => vi.advanceTimersByTime(300));
    fireEvent.pointerMove(first, { pointerType: "mouse" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => vi.advanceTimersByTime(700));
    expect(screen.getByRole("tooltip").textContent).toBe("First description");
  });

  it("preserves provider and per-root delay overrides", () => {
    vi.useFakeTimers();
    render(
      <TooltipProvider delayDuration={250}>
        <Tooltip delayDuration={0}>
          <TooltipTrigger>Immediate hint</TooltipTrigger>
          <TooltipContent>Immediate description</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
    fireEvent.pointerMove(screen.getByRole("button", { name: "Immediate hint" }), { pointerType: "mouse" });
    act(() => vi.advanceTimersByTime(0));
    expect(screen.getByRole("tooltip").textContent).toBe("Immediate description");
  });

  it("keeps focus/blur, slotted native triggers, refs, ARIA and non-portal content anatomy", () => {
    const triggerRef = React.createRef<HTMLButtonElement>();
    const contentRef = React.createRef<HTMLDivElement>();
    const focused = vi.fn();
    const { container } = render(
      <div data-testid="tooltip-host">
        <TooltipProvider delayDuration={0}>
          <Tooltip>
            <TooltipTrigger asChild ref={triggerRef} onFocus={focused}>
              <button type="button" aria-label="About synchronization">?</button>
            </TooltipTrigger>
            <TooltipContent ref={contentRef} side="left" align="start" avoidCollisions={false}
              className="max-w-sm" data-help="synchronization">
              Time since the last successful synchronization.
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      </div>
    );
    const trigger = screen.getByRole("button", { name: "About synchronization" });
    expect(triggerRef.current).toBe(trigger);
    act(() => triggerRef.current?.focus());
    expect(focused).toHaveBeenCalledTimes(1);
    const tooltip = screen.getByRole("tooltip");
    expect(trigger.getAttribute("aria-describedby")).toBe(tooltip.id);
    expect(container.contains(contentRef.current)).toBe(true);
    expect(contentRef.current?.closest('[data-testid="tooltip-host"]')).not.toBeNull();
    expect(contentRef.current?.getAttribute("data-help")).toBe("synchronization");
    expect(contentRef.current?.getAttribute("data-side")).toBe("left");
    expect(contentRef.current?.getAttribute("data-align")).toBe("start");
    expect(contentRef.current?.classList.contains("bg-component-tooltip")).toBe(true);
    expect(contentRef.current?.classList.contains("text-accent-white")).toBe(true);
    expect(contentRef.current?.classList.contains("max-w-sm")).toBe(true);
    expect(contentRef.current?.hasAttribute("popover")).toBe(false);
    expect(trigger.hasAttribute("popovertarget")).toBe(false);
    fireEvent.blur(trigger);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("honors focus cancellation and caller-controlled open state", () => {
    const changed = vi.fn();
    const { rerender } = render(
      <TooltipProvider>
        <Tooltip onOpenChange={changed}>
          <TooltipTrigger onFocus={(event) => event.preventDefault()}>Cancelled hint</TooltipTrigger>
          <TooltipContent>Cancelled description</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
    act(() => screen.getByRole("button", { name: "Cancelled hint" }).focus());
    expect(changed).not.toHaveBeenCalled();
    expect(screen.queryByRole("tooltip")).toBeNull();
    rerender(
      <TooltipProvider>
        <Tooltip open={false} onOpenChange={changed}>
          <TooltipTrigger>Controlled hint</TooltipTrigger>
          <TooltipContent>Controlled description</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
    fireEvent.focus(screen.getByRole("button", { name: "Controlled hint" }));
    expect(changed).toHaveBeenCalledExactlyOnceWith(true);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("preserves cancellable Escape dismissal, forceMount and content event handlers", () => {
    const changed = vi.fn();
    const escaped = vi.fn((event: KeyboardEvent) => event.preventDefault());
    const contentClick = vi.fn();
    const contentRef = React.createRef<HTMLDivElement>();
    const { rerender } = render(
      <TooltipProvider>
        <Tooltip defaultOpen onOpenChange={changed}>
          <TooltipTrigger>Dismissible hint</TooltipTrigger>
          <TooltipContent ref={contentRef} forceMount onEscapeKeyDown={escaped} onClick={contentClick}>
            Dismissible description
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(escaped).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    expect(screen.getByRole("tooltip").textContent).toBe("Dismissible description");
    fireEvent.click(contentRef.current!);
    expect(contentClick).toHaveBeenCalledTimes(1);
    rerender(
      <TooltipProvider>
        <Tooltip defaultOpen onOpenChange={changed}>
          <TooltipTrigger>Dismissible hint</TooltipTrigger>
          <TooltipContent ref={contentRef} forceMount>Dismissible description</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );
    fireEvent.keyDown(document, { key: "Escape" });
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
    expect(contentRef.current?.getAttribute("data-state")).toBe("closed");
  });
});
