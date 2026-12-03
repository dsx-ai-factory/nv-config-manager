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
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ImperativePanelHandle } from "react-resizable-panels";

import {
  Toast, ToastAction, ToastClose, ToastDescription, ToastProvider, ToastTitle, ToastViewport,
} from "@/components/ui/toast";
import { Toaster } from "@/components/ui/toaster";
import { reducer, toast, useToast } from "@/components/ui/use-toast";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";

// Vitest's Node condition selects the package's SSR implementation, whose layout
// effects are removed. Exercise the actual browser implementation in jsdom.
vi.mock("react-resizable-panels", () =>
  vi.importActual<typeof import("react-resizable-panels")>(
    "../../node_modules/react-resizable-panels/dist/react-resizable-panels.browser.development.esm.js"
  )
);

class TestPointerEvent extends MouseEvent {
  readonly pointerId: number;
  readonly pointerType: string;
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init);
    this.pointerId = init.pointerId ?? 1;
    this.pointerType = init.pointerType ?? "mouse";
  }
}

let dismissAll: (() => void) | undefined;
beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("PointerEvent", TestPointerEvent);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  if (dismissAll) act(() => dismissAll?.());
  cleanup();
  act(() => vi.runAllTimers());
  dismissAll = undefined;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function toastSurface(children?: React.ReactNode, props: React.ComponentProps<typeof Toast> = {}) {
  return <ToastProvider><Toast data-testid="toast" {...props}>
    <ToastTitle>Deployment feedback</ToastTitle>
    <ToastDescription>Existing message details remain fully available.</ToastDescription>
    {children}
  </Toast><ToastViewport data-testid="viewport" /></ToastProvider>;
}

describe("Foundations notification presentation with retained Toast behavior", () => {
  it("retains native li/div/button refs, attributes, events and viewport placement", () => {
    const rootRef = React.createRef<HTMLLIElement>();
    const titleRef = React.createRef<HTMLDivElement>();
    const descriptionRef = React.createRef<HTMLDivElement>();
    const closeRef = React.createRef<HTMLButtonElement>();
    const viewportRef = React.createRef<HTMLOListElement>();
    const onClick = vi.fn();
    render(<ToastProvider><Toast ref={rootRef} data-testid="toast" className="caller-toast" duration={Infinity}>
      <ToastTitle ref={titleRef} className="caller-title" onClick={(event) => onClick(event.currentTarget)}>Saved config</ToastTitle>
      <ToastDescription ref={descriptionRef} className="caller-description">Saved <strong>spine-01</strong> configuration.</ToastDescription>
      <ToastClose ref={closeRef} aria-label="Dismiss feedback" className="caller-close" />
    </Toast><ToastViewport ref={viewportRef} className="caller-viewport" /></ToastProvider>);
    const root = screen.getByTestId("toast");
    expect(rootRef.current).toBe(root);
    expect(root).toBeInstanceOf(HTMLLIElement);
    expect(root.parentElement).toBe(viewportRef.current);
    expect(viewportRef.current).toBeInstanceOf(HTMLOListElement);
    expect(viewportRef.current?.classList.contains("caller-viewport")).toBe(true);
    expect(root.classList.contains("nv-notification-root")).toBe(true);
    expect(root.classList.contains("caller-toast")).toBe(true);
    expect(root.getAttribute("role")).toBe("status");
    expect(root.getAttribute("aria-live")).toBe("off");
    expect(root.getAttribute("aria-atomic")).toBe("true");
    expect(root.classList.contains("nv-toast-root")).toBe(false);
    expect(titleRef.current?.tagName).toBe("DIV");
    expect(titleRef.current?.classList.contains("nv-notification-heading")).toBe(true);
    expect(descriptionRef.current?.tagName).toBe("DIV");
    expect(descriptionRef.current?.classList.contains("nv-notification-subheading")).toBe(true);
    expect(descriptionRef.current?.querySelector("strong")?.textContent).toBe("spine-01");
    const close = within(root).getByRole("button", { name: "Dismiss feedback" });
    expect(closeRef.current).toBe(close);
    expect(close.getAttribute("type")).toBe("button");
    expect(close.classList.contains("nv-button")).toBe(true);
    expect(close.classList.contains("caller-close")).toBe(true);
    if (!titleRef.current) throw new Error("Expected title ref");
    fireEvent.click(titleRef.current);
    expect(onClick).toHaveBeenCalledExactlyOnceWith(titleRef.current);
  });

  it.each([["default", false], ["destructive", true]] as const)("maps %s to notification styling without changing content", (variant, error) => {
    render(toastSurface(undefined, { variant, duration: Infinity }));
    const root = screen.getByTestId("toast");
    expect(root.classList.contains("nv-notification-root--status-error")).toBe(error);
    expect(root.textContent).toContain("Existing message details remain fully available.");
    expect(root.querySelector(".nv-toast-text")).toBeNull();
  });

  it("preserves action altText, native event/ref behavior and one close request", () => {
    const onClick = vi.fn();
    const changed = vi.fn();
    const ref = React.createRef<HTMLButtonElement>();
    render(toastSurface(<ToastAction ref={ref} altText="Undo the configuration update" onClick={onClick}>Undo</ToastAction>, { onOpenChange: changed, duration: Infinity }));
    const root = screen.getByTestId("toast");
    const action = within(root).getByRole("button", { name: "Undo" });
    expect(ref.current).toBe(action);
    expect(action.getAttribute("data-radix-toast-announce-alt")).toBe("Undo the configuration update");
    expect(action.classList.contains("nv-button")).toBe(true);
    expect(action.getAttribute("type")).toBe("button");
    fireEvent.click(action);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByTestId("toast")).toBeNull();
  });

  it("preserves prevented/disabled actions and asChild native composition", () => {
    const changed = vi.fn();
    const ref = React.createRef<HTMLButtonElement>();
    const { rerender } = render(toastSurface(<ToastAction altText="Keep this notification" onClick={(event) => event.preventDefault()}>Keep</ToastAction>, { onOpenChange: changed, duration: Infinity }));
    fireEvent.click(within(screen.getByTestId("toast")).getByRole("button", { name: "Keep" }));
    expect(changed).not.toHaveBeenCalled();
    rerender(toastSurface(<ToastAction altText="Unavailable action" disabled>Unavailable</ToastAction>, { onOpenChange: changed, duration: Infinity }));
    fireEvent.click(within(screen.getByTestId("toast")).getByRole("button", { name: "Unavailable" }));
    expect(changed).not.toHaveBeenCalled();
    rerender(toastSurface(<ToastAction asChild ref={ref} altText="Open the configuration"><a href="/configs" onClick={(event) => event.preventDefault()}>View</a></ToastAction>, { onOpenChange: changed, duration: Infinity }));
    const link = within(screen.getByTestId("toast")).getByRole("link", { name: "View" });
    expect(ref.current).toBe(link);
    expect(link.getAttribute("href")).toBe("/configs");
    fireEvent.click(link);
    expect(changed).not.toHaveBeenCalled();
  });

  it("preserves provider duration, pause/resume and remaining-time dismissal", () => {
    const changed = vi.fn();
    const paused = vi.fn();
    const resumed = vi.fn();
    render(<ToastProvider duration={1000}><Toast data-testid="toast" onOpenChange={changed} onPause={paused} onResume={resumed}><ToastTitle>Saved</ToastTitle></Toast><ToastViewport data-testid="viewport" /></ToastProvider>);
    act(() => vi.advanceTimersByTime(400));
    fireEvent.pointerMove(screen.getByTestId("viewport"), { pointerType: "mouse" });
    expect(paused).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(5000));
    expect(changed).not.toHaveBeenCalled();
    const wrapper = screen.getByTestId("viewport").parentElement;
    if (!wrapper) throw new Error("Expected viewport wrapper");
    fireEvent.pointerLeave(wrapper);
    expect(resumed).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(599));
    expect(changed).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
  });

  it("preserves controlled refusal, cancellable Escape and forceMount", () => {
    const changed = vi.fn();
    const escaped = vi.fn((event: KeyboardEvent) => event.preventDefault());
    const { rerender } = render(toastSurface(undefined, { open: true, forceMount: true, duration: Infinity, onOpenChange: changed, onEscapeKeyDown: escaped }));
    const root = screen.getByTestId("toast");
    fireEvent.keyDown(root, { key: "Escape" });
    expect(escaped).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    rerender(toastSurface(<ToastClose aria-label="Close" />, { open: true, forceMount: true, duration: Infinity, onOpenChange: changed }));
    fireEvent.click(within(root).getByRole("button", { name: "Close" }));
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
    expect(root.getAttribute("data-state")).toBe("open");
    rerender(toastSurface(undefined, { open: false, forceMount: true, duration: Infinity, onOpenChange: changed }));
    expect(screen.getByTestId("toast")).toBe(root);
    expect(root.getAttribute("data-state")).toBe("closed");
  });

  it("retains viewport hotkey focus and swipe deltas/cancellation/end callbacks", () => {
    const changed = vi.fn();
    const start = vi.fn();
    const move = vi.fn();
    const cancel = vi.fn();
    const end = vi.fn();
    render(<ToastProvider swipeDirection="right" swipeThreshold={50}>
      <Toast data-testid="toast" duration={Infinity} onOpenChange={changed} onSwipeStart={start} onSwipeMove={move} onSwipeCancel={cancel} onSwipeEnd={end}><ToastTitle>Swipe feedback</ToastTitle></Toast>
      <ToastViewport data-testid="viewport" />
    </ToastProvider>);
    fireEvent.keyDown(document, { code: "F8" });
    expect(document.activeElement).toBe(screen.getByTestId("viewport"));
    const root = screen.getByTestId("toast");
    Object.assign(root, { setPointerCapture: vi.fn(), hasPointerCapture: () => true, releasePointerCapture: vi.fn() });
    fireEvent.pointerDown(root, { button: 0, clientX: 0, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(root, { clientX: 10, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(root, { clientX: 20, clientY: 0, pointerId: 1 });
    expect(root.getAttribute("data-swipe")).toBe("move");
    expect(root.style.getPropertyValue("--radix-toast-swipe-move-x")).toBe("20px");
    fireEvent.pointerUp(root, { clientX: 20, clientY: 0, pointerId: 1 });
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(root.getAttribute("data-swipe")).toBe("cancel");
    expect(changed).not.toHaveBeenCalled();
    fireEvent.pointerDown(root, { button: 0, clientX: 0, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(root, { clientX: 10, clientY: 0, pointerId: 1 });
    fireEvent.pointerMove(root, { clientX: 80, clientY: 0, pointerId: 1 });
    fireEvent.pointerUp(root, { clientX: 80, clientY: 0, pointerId: 1 });
    expect(start).toHaveBeenCalledTimes(2);
    expect(move).toHaveBeenCalledTimes(2);
    expect(end).toHaveBeenCalledTimes(1);
    expect(end.mock.calls[0][0].detail.delta).toEqual({ x: 80, y: 0 });
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
  });
});

describe("unchanged toast store and Toaster composition", () => {
  it("retains one newest toast, update/dismiss return API and delayed removal", () => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    render(<><Observer /><Toaster /></>);
    let first: ReturnType<typeof toast> | undefined;
    let second: ReturnType<typeof toast> | undefined;
    act(() => { first = toast({ title: "First", description: "Earlier message", duration: Infinity }); });
    act(() => { second = toast({ title: "Second", description: "Current message", duration: Infinity }); });
    expect(first?.id).not.toBe(second?.id);
    expect(typeof second?.update).toBe("function");
    expect(typeof second?.dismiss).toBe("function");
    expect(state?.toasts.map((item) => item.id)).toEqual([second?.id]);
    expect(document.querySelectorAll("li.nv-notification-root")).toHaveLength(1);
    expect(document.querySelector("li.nv-notification-root")?.textContent).toContain("Current message");
    if (!second) throw new Error("Expected toast return API");
    const current = second;
    act(() => current.update({ id: current.id, title: "Updated", description: <strong>Rich update</strong> }));
    expect(document.querySelector("li.nv-notification-root strong")?.textContent).toBe("Rich update");
    expect(document.querySelector(".nv-notification-header")).not.toBeNull();
    act(() => current.dismiss());
    expect(state?.toasts[0]?.open).toBe(false);
    expect(state?.toasts).toHaveLength(1);
    act(() => vi.advanceTimersByTime(999999));
    expect(state?.toasts).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(state?.toasts).toHaveLength(0);
  });

  it("retains reducer insertion order, update identity and explicit removal", () => {
    const first = { id: "first", title: "One", open: true };
    const second = { id: "second", title: "Two", open: true };
    const added = reducer({ toasts: [first] }, { type: "ADD_TOAST", toast: second });
    expect(added.toasts).toEqual([second]);
    const updated = reducer(added, { type: "UPDATE_TOAST", toast: { id: "second", description: "Updated details" } });
    expect(updated.toasts).toEqual([{ ...second, description: "Updated details" }]);
    expect(reducer(updated, { type: "REMOVE_TOAST", toastId: "first" }).toasts).toEqual(updated.toasts);
    expect(reducer(updated, { type: "REMOVE_TOAST", toastId: "second" }).toasts).toEqual([]);
  });
});

function panelFixture(props: { direction?: "horizontal" | "vertical"; disabled?: boolean; withHandle?: boolean; onLayout?: (layout: number[]) => void; panelRef?: React.Ref<ImperativePanelHandle>; onCollapse?: () => void; onExpand?: () => void; onResize?: (size: number, previous: number | undefined) => void } = {}) {
  return <ResizablePanelGroup id="panels" direction={props.direction ?? "horizontal"} keyboardResizeBy={5} onLayout={props.onLayout} data-testid="panels" className="caller-group">
    <ResizablePanel id="first" defaultSize={30} minSize={20} maxSize={70} collapsible collapsedSize={5} ref={props.panelRef} onCollapse={props.onCollapse} onExpand={props.onExpand} onResize={props.onResize} aria-label="Navigation panel" className="caller-panel"><button>Panel action</button></ResizablePanel>
    <ResizableHandle id="separator" disabled={props.disabled} withHandle={props.withHandle} aria-label="Resize navigation" data-testid="handle" className="caller-handle" />
    <ResizablePanel id="second" defaultSize={70} minSize={20}>Details</ResizablePanel>
  </ResizablePanelGroup>;
}

describe("Foundations separator presentation with retained panel model", () => {
  it("retains percentage initialization, IDs, native attributes and optional grip", () => {
    const onLayout = vi.fn();
    render(panelFixture({ onLayout, withHandle: true }));
    expect(onLayout).toHaveBeenLastCalledWith([30, 70]);
    const root = screen.getByTestId("panels");
    expect(root.classList.contains("caller-group")).toBe(true);
    expect(root.getAttribute("data-panel-group-direction")).toBe("horizontal");
    expect(root.querySelector('[data-panel-id="first"]')?.classList.contains("caller-panel")).toBe(true);
    const handle = screen.getByRole("separator", { name: "Resize navigation" });
    expect(handle).toBe(screen.getByTestId("handle"));
    expect(handle.classList.contains("caller-handle")).toBe(true);
    expect(handle.getAttribute("data-panel-group-id")).toBe("panels");
    expect(handle.getAttribute("data-resize-handle-state")).toBe("inactive");
    expect(handle.getAttribute("aria-valuenow")).toBe("30");
    expect(handle.querySelector("svg")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Panel action" }));
    expect(screen.getByText("Details")).not.toBeNull();
  });

  it("retains imperative panel refs, percentage limits and collapse/expand callbacks", () => {
    const ref = React.createRef<ImperativePanelHandle>();
    const onCollapse = vi.fn();
    const onExpand = vi.fn();
    const onResize = vi.fn();
    render(panelFixture({ panelRef: ref, onCollapse, onExpand, onResize }));
    expect(ref.current?.getId()).toBe("first");
    expect(ref.current?.getSize()).toBe(30);
    expect(onExpand).toHaveBeenCalledTimes(1);
    act(() => ref.current?.resize(90));
    expect(ref.current?.getSize()).toBe(70);
    act(() => ref.current?.collapse());
    expect(ref.current?.getSize()).toBe(5);
    expect(ref.current?.isCollapsed()).toBe(true);
    expect(onCollapse).toHaveBeenCalledTimes(1);
    act(() => ref.current?.expand());
    expect(ref.current?.getSize()).toBe(70);
    expect(ref.current?.isExpanded()).toBe(true);
    expect(onExpand).toHaveBeenCalledTimes(2);
    expect(onResize).toHaveBeenLastCalledWith(70, 5);
  });

  it.each([["horizontal", "ArrowRight"], ["vertical", "ArrowDown"]] as const)("retains %s keyboard resizing and Home/End constraints", (direction, key) => {
    const onLayout = vi.fn();
    const ref = React.createRef<ImperativePanelHandle>();
    render(panelFixture({ direction, onLayout, panelRef: ref }));
    const handle = screen.getByRole("separator");
    act(() => handle.focus());
    expect(document.activeElement).toBe(handle);
    fireEvent.keyDown(handle, { key });
    expect(ref.current?.getSize()).toBe(35);
    expect(onLayout).toHaveBeenLastCalledWith([35, 65]);
    fireEvent.keyDown(handle, { key: "End" });
    expect(ref.current?.getSize()).toBe(70);
    fireEvent.keyDown(handle, { key: "Home" });
    expect(ref.current?.getSize()).toBe(5);
    expect(handle.getAttribute("data-panel-group-direction")).toBe(direction);
  });

  it("retains disabled handles, grip omission and clean remount lifecycle", () => {
    const ref = React.createRef<ImperativePanelHandle>();
    const view = render(panelFixture({ disabled: true, panelRef: ref }));
    const handle = screen.getByRole("separator");
    expect(handle.getAttribute("data-panel-resize-handle-enabled")).toBe("false");
    expect(handle.querySelector("svg")).toBeNull();
    fireEvent.keyDown(handle, { key: "ArrowRight" });
    expect(ref.current?.getSize()).toBe(30);
    view.unmount();
    expect(ref.current).toBeNull();
    render(panelFixture({ panelRef: ref }));
    expect(ref.current?.getSize()).toBe(30);
    expect(screen.getAllByRole("separator")).toHaveLength(1);
  });
});
