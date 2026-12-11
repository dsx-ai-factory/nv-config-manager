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

import {
  Toast, ToastAction, ToastClose, ToastDescription, ToastProvider, ToastTitle, ToastViewport,
} from "@/components/ui/toast";
import { Toaster } from "@/components/ui/toaster";
import { reducer, toast, useToast } from "@/components/ui/use-toast";
import { useDialogStateRef } from "@/lib/dialog-state";

function TrackedDialog(props: React.ComponentPropsWithoutRef<"dialog">) {
  const ref = useDialogStateRef();
  return <dialog ref={ref} {...props} />;
}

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

  it.each([undefined, 0])("retains the five-second default for duration %s", (duration) => {
    const changed = vi.fn();
    render(toastSurface(undefined, { duration, onOpenChange: changed }));
    act(() => vi.advanceTimersByTime(4999));
    expect(changed).not.toHaveBeenCalled();
    expect(screen.queryByTestId("toast")).not.toBeNull();
    act(() => vi.advanceTimersByTime(1));
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByTestId("toast")).toBeNull();
  });

  it("focuses the viewport with F8 and dismisses once with Escape", () => {
    const changed = vi.fn();
    render(toastSurface(undefined, { duration: Infinity, onOpenChange: changed }));
    fireEvent.keyDown(document, { code: "F8" });
    const viewport = screen.getByTestId("viewport");
    expect(document.activeElement).toBe(viewport);
    fireEvent.keyDown(viewport, { key: "Escape" });
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByTestId("toast")).toBeNull();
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
    expect(first?.id).toMatch(/^\d+$/);
    expect(second?.id).toBe(String(Number(first?.id) + 1));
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

  it("replaces earlier messages permanently without resurrecting them after the latest closes", () => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    render(<><Observer /><Toaster /></>);
    let earlier: ReturnType<typeof toast> | undefined;
    let latest: ReturnType<typeof toast> | undefined;
    act(() => { earlier = toast({ title: "Earlier", duration: Infinity }); });
    act(() => { latest = toast({ title: "Latest", duration: Infinity }); });
    expect(state?.toasts.map((item) => item.id)).toEqual([latest?.id]);
    expect(screen.queryByText("Earlier")).toBeNull();
    expect(screen.queryByText("Latest")).not.toBeNull();
    act(() => latest?.dismiss());
    expect(state?.toasts.map((item) => ({ id: item.id, open: item.open }))).toEqual([
      { id: latest?.id, open: false },
    ]);
    act(() => vi.advanceTimersByTime(5000));
    expect(document.querySelectorAll("li.nv-notification-root")).toHaveLength(0);
    act(() => earlier?.update({ title: "Earlier updated" }));
    expect(screen.queryByText("Earlier updated")).toBeNull();
    expect(state?.toasts).toHaveLength(1);
    act(() => vi.advanceTimersByTime(995000));
    expect(state?.toasts).toHaveLength(0);
    expect(screen.queryByText("Earlier")).toBeNull();
    expect(screen.queryByText("Latest")).toBeNull();
  });

  it("does not restart an active timer when a partial update repeats the same duration", () => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    render(<><Observer /><Toaster /></>);
    let item: ReturnType<typeof toast> | undefined;
    act(() => { item = toast({ title: "Saving", description: "Original details", duration: 1000 }); });
    const root = document.querySelector("li.nv-notification-root");
    act(() => vi.advanceTimersByTime(400));
    act(() => item?.update({ description: "Updated details", duration: 1000 }));
    expect(document.querySelector("li.nv-notification-root")).toBe(root);
    expect(screen.queryByText("Saving")).not.toBeNull();
    expect(screen.queryByText("Updated details")).not.toBeNull();
    act(() => vi.advanceTimersByTime(599));
    expect(state?.toasts[0]?.open).toBe(true);
    act(() => vi.advanceTimersByTime(1));
    expect(state?.toasts[0]?.open).toBe(false);
    expect(screen.queryByText("Saving")).toBeNull();
  });

  it("retains store-owned dismissal without forwarding the caller's onOpenChange", () => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    const changed = vi.fn();
    render(<><Observer /><Toaster /></>);
    act(() => { toast({ title: "Saved config", duration: Infinity, onOpenChange: changed }); });
    fireEvent.click(screen.getByRole("button", { name: "Dismiss notification" }));
    expect(state?.toasts[0]?.open).toBe(false);
    expect(changed).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(999999));
    expect(state?.toasts).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(state?.toasts).toHaveLength(0);
    expect(changed).not.toHaveBeenCalled();
  });

  it("moves the same toast into and out of a native modal without restarting its timer", async () => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    render(<><Observer /><TrackedDialog data-testid="modal" aria-modal="true" /><Toaster /></>);
    act(() => { toast({ title: "Replaced feedback", duration: Infinity }); });
    act(() => { toast({ title: "Timed feedback", duration: 1000 }); });
    const root = document.querySelector("li.nv-notification-root");
    const host = document.querySelector("[data-toast-portal]");
    const dialog = screen.getByTestId("modal");
    expect(host?.parentElement).toBe(document.body);
    act(() => vi.advanceTimersByTime(400));
    await act(async () => { dialog.setAttribute("open", ""); });
    expect(host?.parentElement).toBe(dialog);
    expect(dialog.querySelector("li.nv-notification-root")).toBe(root);
    act(() => vi.advanceTimersByTime(200));
    await act(async () => { dialog.removeAttribute("open"); });
    expect(host?.parentElement).toBe(document.body);
    expect(document.querySelector("li.nv-notification-root")).toBe(root);
    act(() => vi.advanceTimersByTime(399));
    expect(state?.toasts[0]?.open).toBe(true);
    act(() => vi.advanceTimersByTime(1));
    expect(state?.toasts[0]?.open).toBe(false);
    expect(screen.queryByText("Timed feedback")).toBeNull();
    expect(screen.queryByText("Replaced feedback")).toBeNull();
    expect(state?.toasts.map((item) => item.title)).toEqual(["Timed feedback"]);
  });

  it("announces plain message text inside a native modal without duplicating controls", async () => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    render(<><Observer /><TrackedDialog data-testid="modal" aria-modal="true" /><Toaster /></>);
    act(() => { toast({
      title: "Deployment failed",
      description: <p>Check <strong>spine-01</strong>. <a href="/configs">Inspect configuration</a></p>,
      action: <ToastAction altText="Review the failure">Review</ToastAction>,
      duration: Infinity,
    }); });
    const host = document.querySelector("[data-toast-portal]");
    expect(host?.querySelector('span[role="status"]')).toBeNull();
    const dialog = screen.getByTestId("modal");
    await act(async () => { dialog.setAttribute("open", ""); });
    const announcer = dialog.querySelector('span[role="status"]');
    expect(announcer).not.toBeNull();
    expect(announcer?.getAttribute("aria-live")).toBe("assertive");
    expect(announcer?.getAttribute("aria-atomic")).toBe("true");
    expect(announcer?.textContent).toBe("");
    act(() => vi.advanceTimersByTime(49));
    expect(announcer?.textContent).toBe("");
    act(() => vi.advanceTimersByTime(1));
    expect(announcer?.textContent).toBe("Notification Deployment failed Check spine-01. Inspect configuration Review the failure");
    expect(announcer?.childElementCount).toBe(0);
    expect(within(dialog).getAllByRole("link", { name: "Inspect configuration" })).toHaveLength(1);
    expect(within(dialog).getAllByRole("button", { name: "Review" })).toHaveLength(1);
    expect(within(dialog).getAllByRole("button", { name: "Dismiss notification" })).toHaveLength(1);
    act(() => vi.advanceTimersByTime(950));
    expect(announcer?.textContent).toBe("");
    await act(async () => { dialog.removeAttribute("open"); });
    expect(host?.querySelector('span[role="status"]')).toBeNull();
  });

  it.each([false, true])("consumes real Toaster Escape inside a modal after caller cancellation=%s", (preventDismiss) => {
    let state: ReturnType<typeof useToast> | undefined;
    const Observer = () => { state = useToast(); dismissAll = state.dismiss; return null; };
    const escaped = vi.fn((event: KeyboardEvent) => {
      if (preventDismiss) event.preventDefault();
    });
    render(<><Observer /><TrackedDialog data-testid="modal" open aria-modal="true"><button>Modal action</button></TrackedDialog><Toaster /></>);
    act(() => { toast({ title: "Modal feedback", duration: Infinity, onEscapeKeyDown: escaped }); });
    const dialog = screen.getByTestId("modal");
    const ancestorKeyDown = vi.fn();
    dialog.addEventListener("keydown", ancestorKeyDown);
    const root = dialog.querySelector<HTMLElement>("li.nv-notification-root");
    if (!root) throw new Error("Expected notification inside the modal");
    act(() => root.focus());
    expect(fireEvent.keyDown(root, { key: "Escape" })).toBe(false);
    expect(escaped).toHaveBeenCalledWith(expect.any(KeyboardEvent));
    expect(ancestorKeyDown).not.toHaveBeenCalled();
    expect(state?.toasts[0]?.open).toBe(preventDismiss);
    expect(dialog.hasAttribute("open")).toBe(true);

    // The containment belongs to the toast portal, not the surrounding dialog.
    act(() => state?.dismiss());
    expect(fireEvent.keyDown(within(dialog).getByRole("button", { name: "Modal action" }), { key: "Escape" })).toBe(true);
    expect(ancestorKeyDown).toHaveBeenCalledTimes(1);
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
