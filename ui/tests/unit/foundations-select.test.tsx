// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import * as React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const originalScrollIntoView = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");

function options() {
  return <>
    <SelectItem value="alpha">Alpha</SelectItem>
    <SelectItem value="beta" disabled>Beta</SelectItem>
    <SelectItem value="gamma">Gamma</SelectItem>
  </>;
}

beforeEach(() => {
  // Radix observes its form proxy and scrolls focused options; jsdom has no layout.
  vi.stubGlobal("ResizeObserver", class {
    observe() {}
    unobserve() {}
    disconnect() {}
  });
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalScrollIntoView) Object.defineProperty(Element.prototype, "scrollIntoView", originalScrollIntoView);
  else Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});

describe("Foundations presentation with retained Select behavior", () => {
  it("keeps button refs, placeholder, native attributes and required form participation", () => {
    const ref = React.createRef<HTMLButtonElement>();
    const focus = vi.fn();
    const { container } = render(<form id="settings">
      <label htmlFor="membership">Membership</label>
      <Select name="membership" required>
        <SelectTrigger ref={ref} id="membership" aria-describedby="help" aria-invalid="true"
          className="w-48" data-probe="trigger" onFocus={(event) => focus(event.currentTarget)}>
          <SelectValue placeholder="Choose membership" />
        </SelectTrigger>
        <SelectContent>{options()}</SelectContent>
      </Select>
      <span id="help">Choose one membership.</span>
    </form>);
    const trigger = screen.getByRole("combobox", { name: "Membership" });
    expect(ref.current).toBe(trigger);
    expect(trigger).toBeInstanceOf(HTMLButtonElement);
    expect(trigger.getAttribute("type")).toBe("button");
    expect(trigger.textContent).toBe("Choose membership");
    expect(trigger.getAttribute("aria-describedby")).toBe("help");
    expect(trigger.getAttribute("aria-invalid")).toBe("true");
    expect(trigger.getAttribute("aria-required")).toBe("true");
    expect(trigger.getAttribute("data-probe")).toBe("trigger");
    expect(trigger.classList.contains("nv-input-shell")).toBe(true);
    expect(trigger.classList.contains("w-48")).toBe(true);
    expect(trigger.hasAttribute("data-placeholder")).toBe(true);
    expect(trigger.querySelector(".nv-animated-chevron")?.getAttribute("aria-hidden")).toBe("true");
    act(() => ref.current?.focus());
    expect(document.activeElement).toBe(trigger);
    expect(focus).toHaveBeenCalledExactlyOnceWith(trigger);
    const native = container.querySelector("select");
    expect(native?.name).toBe("membership");
    expect(native?.required).toBe(true);
    expect(native?.value).toBe("");
    expect(native?.checkValidity()).toBe(false);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("retains controlled values, one string callback, native form change events and focus restoration", async () => {
    const changed = vi.fn();
    const nativeChanged = vi.fn();
    function Harness() {
      const [value, setValue] = React.useState("alpha");
      return <form onChange={(event) => nativeChanged(event.target)}>
        <Select name="membership" value={value} onValueChange={(next) => { changed(next); setValue(next); }}>
          <SelectTrigger aria-label="Membership"><SelectValue /></SelectTrigger>
          <SelectContent>{options()}</SelectContent>
        </Select>
      </form>;
    }
    const { container } = render(<Harness />);
    const trigger = screen.getByRole("combobox", { name: "Membership" });
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    fireEvent.click(await screen.findByRole("option", { name: "Gamma" }));
    await waitFor(() => expect(trigger.textContent).toBe("Gamma"));
    expect(changed).toHaveBeenCalledExactlyOnceWith("gamma");
    const native = container.querySelector("select")!;
    await waitFor(() => expect(nativeChanged).toHaveBeenLastCalledWith(native));
    expect(native.value).toBe("gamma");
    expect(new FormData(container.querySelector("form")!).getAll("membership")).toEqual(["gamma"]);
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });

  it("keeps uncontrolled selection and changes from the native hidden select", async () => {
    const changed = vi.fn();
    const { container } = render(<form>
      <Select name="membership" defaultValue="alpha" onValueChange={changed}>
        <SelectTrigger aria-label="Membership"><SelectValue /></SelectTrigger>
        <SelectContent>{options()}</SelectContent>
      </Select>
    </form>);
    const native = container.querySelector("select")!;
    fireEvent.change(native, { target: { value: "gamma" } });
    await waitFor(() => expect(screen.getByRole("combobox").textContent).toBe("Gamma"));
    expect(changed).toHaveBeenCalledExactlyOnceWith("gamma");
    expect(new FormData(container.querySelector("form")!).get("membership")).toBe("gamma");
  });

  it("keeps closed-trigger typeahead, disabled options and cancellable keyboard opening", async () => {
    const changed = vi.fn();
    const { rerender } = render(<Select defaultValue="alpha" onValueChange={changed}>
      <SelectTrigger aria-label="Membership"><SelectValue /></SelectTrigger>
      <SelectContent>{options()}</SelectContent>
    </Select>);
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "g" });
    await waitFor(() => expect(changed).toHaveBeenCalledExactlyOnceWith("gamma"));
    expect(screen.queryByRole("listbox")).toBeNull();
    rerender(<Select defaultValue="alpha" onValueChange={changed}>
      <SelectTrigger aria-label="Membership" onKeyDown={(event) => event.preventDefault()}><SelectValue /></SelectTrigger>
      <SelectContent>{options()}</SelectContent>
    </Select>);
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("keeps portaled div content, grouped labels, item refs, ARIA and popper offset classes", async () => {
    const content = React.createRef<HTMLDivElement>();
    const group = React.createRef<HTMLDivElement>();
    const item = React.createRef<HTMLDivElement>();
    const label = React.createRef<HTMLDivElement>();
    const { container } = render(<Select defaultValue="alpha" defaultOpen>
      <SelectTrigger aria-label="Membership"><SelectValue /></SelectTrigger>
      <SelectContent ref={content} id="memberships" className="caller-menu" data-probe="content"
        align="end" sideOffset={9} collisionPadding={12} avoidCollisions={false}>
        <SelectGroup ref={group}>
          <SelectLabel ref={label}>Membership types</SelectLabel>
          <SelectItem ref={item} value="alpha" data-probe="item"><strong>Alpha</strong></SelectItem>
          <SelectSeparator data-testid="separator" />
          <SelectItem value="beta" disabled>Beta</SelectItem>
        </SelectGroup>
      </SelectContent>
    </Select>);
    const menu = await screen.findByRole("listbox");
    expect(content.current).toBe(menu);
    expect(menu.tagName).toBe("DIV");
    expect(container.contains(menu)).toBe(false);
    expect(menu.id).toBe("memberships");
    expect(menu.getAttribute("data-probe")).toBe("content");
    expect(menu.classList.contains("nv-menu-root")).toBe(true);
    expect(menu.classList.contains("caller-menu")).toBe(true);
    expect(menu.className).toContain("[transform:translateY(0.25rem)]");
    expect(menu.hasAttribute("popover")).toBe(false);
    expect(group.current).toBe(screen.getByRole("group", { name: "Membership types" }));
    expect(group.current?.getAttribute("aria-labelledby")).toBe(label.current?.id);
    expect(item.current).toBe(screen.getByRole("option", { name: "Alpha" }));
    expect(item.current?.tagName).toBe("DIV");
    expect(item.current?.getAttribute("data-probe")).toBe("item");
    expect(item.current?.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("option", { name: "Beta" }).getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByTestId("separator").getAttribute("aria-hidden")).toBe("true");
    expect(menu.querySelector("[data-radix-select-viewport]")?.className).toContain("var(--radix-select-trigger-width)");
  });

  it("retains item-aligned positioning without adding popper offsets or native anchors", async () => {
    render(<Select defaultValue="alpha" defaultOpen>
      <SelectTrigger aria-label="Membership"><SelectValue /></SelectTrigger>
      <SelectContent position="item-aligned">{options()}</SelectContent>
    </Select>);
    const menu = await screen.findByRole("listbox");
    expect(menu.className).not.toContain("[transform:translate");
    expect(menu.hasAttribute("popover")).toBe(false);
    expect(menu.querySelector("[data-radix-select-viewport]")?.className).not.toContain("var(--radix-select-trigger-width)");
  });

  it("keeps root disabled state and controlled open callbacks without forcing a close", async () => {
    const openChanged = vi.fn();
    const { rerender } = render(<Select disabled>
      <SelectTrigger aria-label="Membership"><SelectValue placeholder="Choose" /></SelectTrigger>
      <SelectContent>{options()}</SelectContent>
    </Select>);
    expect((screen.getByRole("combobox") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("combobox"));
    expect(screen.queryByRole("listbox")).toBeNull();
    rerender(<Select open onOpenChange={openChanged}>
      <SelectTrigger aria-label="Membership"><SelectValue placeholder="Choose" /></SelectTrigger>
      <SelectContent>{options()}</SelectContent>
    </Select>);
    fireEvent.keyDown(await screen.findByRole("listbox"), { key: "Escape" });
    await waitFor(() => expect(openChanged).toHaveBeenCalledWith(false));
    expect(screen.getByRole("listbox")).toBeTruthy();
  });
});
