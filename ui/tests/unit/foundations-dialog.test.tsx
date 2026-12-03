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
import { Modal as FoundationsModal } from "@nvidia/foundations-react-core/Modal";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogOverlay,
  DialogPortal,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

function body(children?: React.ReactNode, props: React.ComponentProps<typeof DialogContent> = {}) {
  return <DialogContent {...props}>
    <DialogHeader><DialogTitle>Confirm action</DialogTitle><DialogDescription>Review the requested change.</DialogDescription></DialogHeader>
    {children}
  </DialogContent>;
}

async function installOutsideListeners() {
  // Radix defers document pointer listeners so the opening click cannot dismiss.
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}

beforeEach(() => {
  // jsdom provides MouseEvent but no PointerEvent implementation.
  vi.stubGlobal("PointerEvent", MouseEvent);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Foundations Dialog compatibility adapter", () => {
  it("retains div/h2/p semantics, portal placement, refs and generated ARIA associations", () => {
    const contentRef = React.createRef<HTMLDivElement>();
    const titleRef = React.createRef<HTMLHeadingElement>();
    const descriptionRef = React.createRef<HTMLParagraphElement>();
    const onClick = vi.fn();
    const { container } = render(<Dialog defaultOpen>
      <DialogContent ref={contentRef} data-probe="content" className="caller-content sm:max-w-[425px]" onClick={(event) => onClick(event.currentTarget)}>
        <DialogHeader className="caller-header" data-probe="header">
          <DialogTitle ref={titleRef} className="caller-title">Delete config?</DialogTitle>
          <DialogDescription ref={descriptionRef} className="caller-description">Remove <strong>spine-01</strong> from storage.</DialogDescription>
        </DialogHeader>
        <DialogFooter className="caller-footer" data-probe="footer"><button type="button">Cancel</button><button type="button">Delete</button></DialogFooter>
      </DialogContent>
    </Dialog>);
    const dialog = screen.getByRole("dialog", { name: "Delete config?" });
    const heading = screen.getByRole("heading", { name: "Delete config?", level: 2 });
    const description = screen.getByText((_, node) => node?.tagName === "P" && node.textContent === "Remove spine-01 from storage.");
    expect(dialog).toBeInstanceOf(HTMLDivElement);
    expect(contentRef.current).toBe(dialog);
    expect(titleRef.current).toBe(heading);
    expect(descriptionRef.current).toBe(description);
    expect(description.tagName).toBe("P");
    expect(dialog.getAttribute("aria-labelledby")).toBe(heading.id);
    expect(dialog.getAttribute("aria-describedby")).toBe(description.id);
    expect(dialog.getAttribute("data-probe")).toBe("content");
    expect(dialog.classList.contains("caller-content")).toBe(true);
    expect(dialog.classList.contains("nv-modal-content")).toBe(true);
    expect(dialog.classList.contains("z-50")).toBe(true);
    expect(dialog.classList.contains("[transform:translate(-50%,-50%)]")).toBe(true);
    expect(heading.classList.contains("caller-title")).toBe(true);
    expect(heading.classList.contains("nv-text--title-xs")).toBe(true);
    expect(description.classList.contains("caller-description")).toBe(true);
    expect(description.classList.contains("nv-text--body-regular-md")).toBe(true);
    expect(dialog.querySelector('[data-probe="footer"]')?.classList.contains("nv-modal-footer")).toBe(true);
    expect(dialog.querySelector('[data-probe="footer"]')?.classList.contains("caller-footer")).toBe(true);
    expect(container.contains(dialog)).toBe(false);
    expect(dialog.parentElement).toBe(document.body);
    const close = screen.getByRole("button", { name: "Close" });
    expect(close.parentElement).toBe(dialog);
    expect(close.classList.contains("nv-button")).toBe(true);
    expect(close.getAttribute("type")).toBe("button");
    expect(dialog.querySelector("form")).toBeNull();
    fireEvent.click(dialog);
    expect(onClick).toHaveBeenCalledExactlyOnceWith(dialog);
  });

  it("preserves trigger/close asChild handlers, refs, open requests and focus restoration", async () => {
    const triggerRef = React.createRef<HTMLButtonElement>();
    const closeRef = React.createRef<HTMLButtonElement>();
    const onTrigger = vi.fn();
    const onClose = vi.fn();
    const onOpenChange = vi.fn();
    render(<Dialog onOpenChange={onOpenChange}>
      <DialogTrigger asChild ref={triggerRef} onClick={onTrigger}><button className="custom-trigger">Open dialog</button></DialogTrigger>
      {body(<DialogClose asChild ref={closeRef} onClick={onClose}><button>Cancel change</button></DialogClose>)}
    </Dialog>);
    const trigger = screen.getByRole("button", { name: "Open dialog" });
    expect(triggerRef.current).toBe(trigger);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(trigger);
    expect(onTrigger).toHaveBeenCalledTimes(1);
    expect(onOpenChange.mock.calls).toEqual([[true]]);
    expect(screen.getByRole("dialog")).not.toBeNull();
    const cancel = screen.getByRole("button", { name: "Cancel change" });
    expect(closeRef.current).toBe(cancel);
    fireEvent.click(cancel);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onOpenChange.mock.calls).toEqual([[true], [false]]);
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("preserves the built-in close action without submitting a surrounding form", () => {
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const onOpenChange = vi.fn();
    render(<Dialog defaultOpen onOpenChange={onOpenChange}>
      {body(<form onSubmit={onSubmit}><button type="submit">Submit request</button></form>)}
    </Dialog>);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps controlled dialogs open when the caller refuses a busy close request", () => {
    const onOpenChange = vi.fn();
    const onAction = vi.fn();
    const Harness = ({ busy }: { busy: boolean }) => {
      const [open, setOpen] = React.useState(true);
      return <Dialog open={open} onOpenChange={(next) => { onOpenChange(next); if (!busy) setOpen(next); }}>
        {body(<button disabled={busy} onClick={onAction}>Clear lease</button>)}
      </Dialog>;
    };
    const { rerender } = render(<Harness busy />);
    fireEvent.click(screen.getByRole("button", { name: "Clear lease" }));
    expect(onAction).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onOpenChange.mock.calls).toEqual([[false]]);
    expect(screen.getByRole("dialog")).not.toBeNull();
    rerender(<Harness busy={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onOpenChange.mock.calls).toEqual([[false], [false]]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("preserves controlled prop changes without echoing open callbacks", () => {
    const onOpenChange = vi.fn();
    const { rerender } = render(<Dialog open={false} onOpenChange={onOpenChange}>{body()}</Dialog>);
    expect(screen.queryByRole("dialog")).toBeNull();
    rerender(<Dialog open onOpenChange={onOpenChange}>{body()}</Dialog>);
    expect(screen.getByRole("dialog")).not.toBeNull();
    rerender(<Dialog open={false} onOpenChange={onOpenChange}>{body()}</Dialog>);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it("preserves default first focus, modal trapping and Tab boundary looping", () => {
    render(<>
      <button>Outside</button>
      <Dialog defaultOpen>{body(<input aria-label="Name" />)}</Dialog>
    </>);
    const input = screen.getByRole("textbox", { name: "Name" });
    const close = screen.getByRole("button", { name: "Close" });
    expect(document.activeElement).toBe(input);
    const outside = screen.getByRole("button", { name: "Outside", hidden: true });
    act(() => outside.focus());
    expect(document.activeElement).toBe(input);
    act(() => close.focus());
    expect(fireEvent.keyDown(close, { key: "Tab" })).toBe(false);
    expect(document.activeElement).toBe(input);
    expect(fireEvent.keyDown(input, { key: "Tab", shiftKey: true })).toBe(false);
    expect(document.activeElement).toBe(close);
    expect(document.body.style.pointerEvents).toBe("none");
  });

  it("preserves cancellable custom initial and return focus hooks", async () => {
    const inputRef = React.createRef<HTMLInputElement>();
    const targetRef = React.createRef<HTMLButtonElement>();
    const onOpenAutoFocus = vi.fn((event: Event) => { event.preventDefault(); inputRef.current?.focus(); });
    const onCloseAutoFocus = vi.fn((event: Event) => { event.preventDefault(); targetRef.current?.focus(); });
    render(<>
      <button ref={targetRef}>Return target</button>
      <Dialog>
        <DialogTrigger>Open</DialogTrigger>
        {body(<><button>First action</button><input aria-label="Custom focus" ref={inputRef} /></>, { onOpenAutoFocus, onCloseAutoFocus })}
      </Dialog>
    </>);
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(onOpenAutoFocus).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(inputRef.current);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(document.activeElement).toBe(targetRef.current));
    expect(onCloseAutoFocus).toHaveBeenCalledTimes(1);
  });

  it("preserves Escape cancellation and exactly one permitted dismissal", () => {
    const onOpenChange = vi.fn();
    const onEscapeKeyDown = vi.fn((event: KeyboardEvent) => event.preventDefault());
    const { rerender } = render(<Dialog defaultOpen onOpenChange={onOpenChange}>{body(null, { onEscapeKeyDown })}</Dialog>);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onEscapeKeyDown).toHaveBeenCalledTimes(1);
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).not.toBeNull();
    rerender(<Dialog defaultOpen onOpenChange={onOpenChange}>{body()}</Dialog>);
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("preserves pointer-outside cancellation and original custom event details", async () => {
    const onOpenChange = vi.fn();
    const onPointerDownOutside = vi.fn((event: Event) => event.preventDefault());
    const onInteractOutside = vi.fn();
    const { rerender } = render(<Dialog defaultOpen onOpenChange={onOpenChange}>
      {body(null, { onPointerDownOutside, onInteractOutside })}
    </Dialog>);
    await installOutsideListeners();
    fireEvent.pointerDown(document.body, { button: 0 });
    expect(onPointerDownOutside).toHaveBeenCalledTimes(1);
    expect(onInteractOutside).toHaveBeenCalledTimes(1);
    expect(onPointerDownOutside.mock.calls[0][0]).toBe(onInteractOutside.mock.calls[0][0]);
    const event = onPointerDownOutside.mock.calls[0][0];
    expect(event).toBeInstanceOf(CustomEvent);
    expect(event.defaultPrevented).toBe(true);
    expect(onOpenChange).not.toHaveBeenCalled();
    rerender(<Dialog defaultOpen onOpenChange={onOpenChange}>{body()}</Dialog>);
    fireEvent.pointerDown(document.body, { button: 0 });
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("preserves token-expiry outside refusal and right-click dismissal exceptions", async () => {
    const onOpenChange = vi.fn();
    const onInteractOutside = vi.fn((event: Event) => event.preventDefault());
    const { rerender } = render(<Dialog defaultOpen onOpenChange={onOpenChange}>{body(null, { onInteractOutside })}</Dialog>);
    await installOutsideListeners();
    fireEvent.pointerDown(document.body, { button: 0 });
    expect(onInteractOutside).toHaveBeenCalledTimes(1);
    expect(onOpenChange).not.toHaveBeenCalled();
    rerender(<Dialog defaultOpen onOpenChange={onOpenChange}>{body()}</Dialog>);
    fireEvent.pointerDown(document.body, { button: 2 });
    fireEvent.pointerDown(document.body, { button: 0, ctrlKey: true });
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).not.toBeNull();
  });

  it("retains nonmodal focus/outside behavior without overlay or document lock", async () => {
    const onOpenChange = vi.fn();
    const onInteractOutside = vi.fn();
    const onFocusOutside = vi.fn();
    render(<><button>Outside</button><Dialog modal={false} defaultOpen onOpenChange={onOpenChange}>
      {body(<input aria-label="Name" />, { onInteractOutside, onFocusOutside })}
    </Dialog></>);
    await installOutsideListeners();
    expect(document.body.style.pointerEvents).toBe("");
    expect(document.querySelector(".bg-surface-blanket")).toBeNull();
    act(() => screen.getByRole("button", { name: "Outside" }).focus());
    expect(onFocusOutside).toHaveBeenCalledTimes(1);
    expect(onInteractOutside).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("preserves default content mounting and removes modal effects on close", async () => {
    const mounted = vi.fn();
    const unmounted = vi.fn();
    const Content = () => {
      React.useEffect(() => { mounted(); return () => { unmounted(); }; }, []);
      return <input aria-label="Editor" defaultValue="initial" />;
    };
    render(<Dialog><DialogTrigger>Open</DialogTrigger>{body(<Content />)}</Dialog>);
    expect(mounted).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(mounted).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(unmounted).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(document.body.style.pointerEvents).toBe(""));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("preserves force-mounted exported portals, custom containers and overlay refs/events", () => {
    const portalContainer = document.createElement("aside");
    document.body.appendChild(portalContainer);
    const overlayRef = React.createRef<HTMLDivElement>();
    const onPointerDown = vi.fn();
    const view = render(<Dialog open={false}>
      <DialogPortal container={portalContainer} forceMount>
        <DialogOverlay forceMount ref={overlayRef} className="caller-overlay" data-probe="overlay" onPointerDown={onPointerDown} />
        <div>Persistent portal child</div>
      </DialogPortal>
    </Dialog>);
    const overlay = portalContainer.querySelector('[data-probe="overlay"]');
    expect(overlayRef.current).toBe(overlay);
    expect(overlay).toBeInstanceOf(HTMLDivElement);
    expect(overlayRef.current?.classList.contains("caller-overlay")).toBe(true);
    expect(overlayRef.current?.getAttribute("data-state")).toBe("closed");
    expect(screen.getByText("Persistent portal child").parentElement).toBe(portalContainer);
    if (!(overlay instanceof HTMLElement)) throw new Error("Expected overlay");
    fireEvent.pointerDown(overlay, { button: 0 });
    expect(onPointerDown).toHaveBeenCalledTimes(1);
    view.unmount();
    portalContainer.remove();
  });

  it("retains title/description asChild native elements and IDs", () => {
    const titleRef = React.createRef<HTMLHeadingElement>();
    const descriptionRef = React.createRef<HTMLParagraphElement>();
    render(<Dialog defaultOpen><DialogContent>
      <DialogTitle asChild ref={titleRef}><h3>Custom heading</h3></DialogTitle>
      <DialogDescription asChild ref={descriptionRef}><div>Custom description</div></DialogDescription>
    </DialogContent></Dialog>);
    const dialog = screen.getByRole("dialog");
    expect(titleRef.current).toBe(screen.getByRole("heading", { name: "Custom heading", level: 3 }));
    expect(descriptionRef.current?.tagName).toBe("DIV");
    expect(dialog.getAttribute("aria-labelledby")).toBe(titleRef.current?.id);
    expect(dialog.getAttribute("aria-describedby")).toBe(descriptionRef.current?.id);
  });

  it("records native KUI dialog topology that prevents a direct behavioral replacement", () => {
    const { container } = render(<FoundationsModal forceMount slotHeading="Native heading" hideCloseButton>Native body</FoundationsModal>);
    const nativeDialog = container.querySelector("dialog");
    expect(nativeDialog).toBeInstanceOf(HTMLDialogElement);
    expect(nativeDialog?.open).toBe(false);
    expect(nativeDialog?.querySelector('form[method="dialog"]')).not.toBeNull();
    expect(nativeDialog?.querySelector(".nv-modal-portal")).not.toBeNull();
  });
});
