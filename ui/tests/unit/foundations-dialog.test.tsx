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
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Toaster } from "@/components/ui/toaster";

beforeEach(() => {
  // jsdom lacks the native dialog lifecycle. Browser tests cover top-layer
  // focus trapping; these stubs exercise Kaizen's real state and event handlers.
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.open = true;
      },
    },
    show: {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.open = true;
      },
    },
    close: {
      configurable: true,
      value(this: HTMLDialogElement) {
        this.open = false;
        this.dispatchEvent(new Event("close"));
      },
    },
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function content(
  children?: React.ReactNode,
  props: React.ComponentProps<typeof DialogContent> = {},
) {
  return (
    <DialogContent {...props}>
      <DialogHeader>
        <DialogTitle>Confirm action</DialogTitle>
        <DialogDescription>Review the requested change.</DialogDescription>
      </DialogHeader>
      {children}
    </DialogContent>
  );
}

describe("native Kaizen dialogs", () => {
  it("relocates the toast host for dialog mounts, stacked dialogs and unmounts", async () => {
    function Harness({ second = false, first = true }) {
      return (
        <>
          {first && <Dialog defaultOpen>{content()}</Dialog>}
          {second && (
            <Dialog defaultOpen>
              <DialogContent>
                <DialogTitle>Second dialog</DialogTitle>
              </DialogContent>
            </Dialog>
          )}
          <Toaster />
        </>
      );
    }
    const { rerender } = render(<Harness />);
    const host = document.querySelector("[data-toast-portal]");
    const first = screen.getByRole("dialog", { name: "Confirm action" });
    await waitFor(() => expect(host?.parentElement).toBe(first));
    rerender(<Harness second />);
    const second = screen.getByRole("dialog", { name: "Second dialog" });
    await waitFor(() => expect(host?.parentElement).toBe(second));
    rerender(<Harness />);
    await waitFor(() => expect(host?.parentElement).toBe(first));
    rerender(<Harness first={false} />);
    await waitFor(() => expect(host?.parentElement).toBe(document.body));
  });

  it("tracks force-mounted dialog attributes without scanning for unrelated DOM changes", async () => {
    function Harness({ open }: { open: boolean }) {
      return (
        <>
          <Dialog open={open}>{content(null, { forceMount: true })}</Dialog>
          <Toaster />
        </>
      );
    }
    const { rerender } = render(<Harness open={false} />);
    const host = document.querySelector("[data-toast-portal]");
    const dialog = document.querySelector("dialog")!;
    await act(async () => {});
    expect(host?.parentElement).toBe(document.body);
    rerender(<Harness open />);
    await waitFor(() => expect(host?.parentElement).toBe(dialog));
    await act(async () => {
      dialog.setAttribute("aria-modal", "false");
    });
    expect(host?.parentElement).toBe(document.body);
    await act(async () => {
      dialog.setAttribute("aria-modal", "true");
    });
    expect(host?.parentElement).toBe(dialog);

    const scan = vi.spyOn(document, "querySelectorAll");
    const row = document.createElement("div");
    await act(async () => {
      document.body.appendChild(row);
      row.appendChild(document.createElement("span"));
      row.setAttribute("open", "");
      dialog.appendChild(document.createElement("span"));
      row.remove();
    });
    expect(
      scan.mock.calls.filter(
        ([selector]) => selector === 'dialog[open][aria-modal="true"]',
      ),
    ).toHaveLength(0);
    scan.mockRestore();
    rerender(<Harness open={false} />);
    await waitFor(() => expect(host?.parentElement).toBe(document.body));
  });

  it("renders a native dialog with labelled content, rich description, forwarded refs and footer", () => {
    const ref = React.createRef<HTMLDivElement>();
    const titleRef = React.createRef<HTMLHeadingElement>();
    const descriptionRef = React.createRef<HTMLParagraphElement>();
    const { container } = render(
      <Dialog defaultOpen>
        <DialogContent ref={ref} className="caller-content sm:max-w-[425px]">
          <DialogTitle ref={titleRef}>Delete config?</DialogTitle>
          <DialogDescription ref={descriptionRef}>
            Remove <strong>spine-01</strong> from storage.
          </DialogDescription>
          <DialogFooter>
            <button>Cancel</button>
          </DialogFooter>
        </DialogContent>
      </Dialog>,
    );
    const dialog = screen.getByRole("dialog", { name: "Delete config?" });
    expect(dialog).toBeInstanceOf(HTMLDialogElement);
    expect((dialog as HTMLDialogElement).open).toBe(true);
    expect(dialog.classList.contains("nv-modal-overlay")).toBe(true);
    expect(dialog.getAttribute("aria-labelledby")).toBe(titleRef.current?.id);
    expect(dialog.getAttribute("aria-describedby")).toBe(
      descriptionRef.current?.id,
    );
    expect(ref.current?.classList.contains("nv-modal-content")).toBe(true);
    expect(ref.current?.classList.contains("caller-content")).toBe(true);
    expect(ref.current?.querySelector(".nv-modal-footer")).not.toBeNull();
    expect(descriptionRef.current?.querySelector("strong")?.textContent).toBe(
      "spine-01",
    );
    expect(container.contains(dialog)).toBe(false);
    expect(
      screen.getByRole("button", { name: "Close" }).getAttribute("type"),
    ).toBe("button");
  });

  it("opens through a composed trigger, closes through a composed action and restores focus", async () => {
    const changed = vi.fn();
    const clicked = vi.fn();
    const triggerRef = React.createRef<HTMLButtonElement>();
    render(
      <Dialog onOpenChange={changed}>
        <DialogTrigger asChild ref={triggerRef}>
          <button onClick={clicked}>Open dialog</button>
        </DialogTrigger>
        {content(
          <DialogClose asChild>
            <button>Cancel change</button>
          </DialogClose>,
        )}
      </Dialog>,
    );
    act(() => triggerRef.current?.focus());
    fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    expect(clicked).toHaveBeenCalledTimes(1);
    expect(
      screen.getByRole("dialog", { name: "Confirm action" }),
    ).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel change" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(changed.mock.calls).toEqual([[true], [false]]);
    expect(document.activeElement).toBe(triggerRef.current);
  });

  it("keeps controlled busy dialogs open for close, Escape and backdrop requests", async () => {
    const changed = vi.fn();
    function Harness({ busy }: { busy: boolean }) {
      const [open, setOpen] = React.useState(true);
      return (
        <Dialog
          open={open}
          onOpenChange={(next) => {
            changed(next);
            if (!busy) setOpen(next);
          }}
        >
          {content(<button disabled={busy}>Clear lease</button>)}
        </Dialog>
      );
    }
    const { rerender } = render(<Harness busy />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await act(async () => {});
    expect(screen.getByRole("dialog")).not.toBeNull();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await act(async () => {});
    expect(screen.getByRole("dialog")).not.toBeNull();
    fireEvent.click(screen.getByRole("dialog"), { clientX: -1, clientY: -1 });
    await act(async () => {});
    expect(screen.getByRole("dialog")).not.toBeNull();
    expect(changed.mock.calls.every(([value]) => value === false)).toBe(true);
    expect(changed).toHaveBeenCalledTimes(3);
    rerender(<Harness busy={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await act(async () => {});
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("honors cancellable Escape and outside interaction hooks", () => {
    const changed = vi.fn();
    const escape = vi.fn((event: KeyboardEvent) => event.preventDefault());
    const outside = vi.fn((event: MouseEvent) => event.preventDefault());
    const { rerender } = render(
      <Dialog defaultOpen onOpenChange={changed}>
        {content(null, { onEscapeKeyDown: escape, onInteractOutside: outside })}
      </Dialog>,
    );
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    fireEvent.click(screen.getByRole("dialog"), { clientX: -1, clientY: -1 });
    expect(escape).toHaveBeenCalledTimes(1);
    expect(outside).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    rerender(
      <Dialog defaultOpen onOpenChange={changed}>
        {content()}
      </Dialog>,
    );
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(changed).toHaveBeenCalledExactlyOnceWith(false);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("does not submit application forms from the built-in close button", () => {
    const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(
      <Dialog defaultOpen>
        {content(
          <form onSubmit={submitted}>
            <button type="submit">Save</button>
          </form>,
        )}
      </Dialog>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(submitted).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("accepts controlled prop changes without echoing change callbacks", () => {
    const changed = vi.fn();
    const { rerender } = render(
      <Dialog open={false} onOpenChange={changed}>
        {content()}
      </Dialog>,
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    rerender(
      <Dialog open onOpenChange={changed}>
        {content()}
      </Dialog>,
    );
    expect(screen.getByRole("dialog")).not.toBeNull();
    rerender(
      <Dialog open={false} onOpenChange={changed}>
        {content()}
      </Dialog>,
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(changed).not.toHaveBeenCalled();
  });
});
