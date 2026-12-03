// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import * as React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { SelectBox } from "@/components/ui/selectbox";

const originalScrollIntoView = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
const options = [
  { value: "alpha", key: "Alpha", description: "Primary site" },
  { value: "beta", key: "Beta", description: "Secondary site" },
  { value: "gamma", key: "Gamma", description: "Third site" },
];

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalScrollIntoView) Object.defineProperty(Element.prototype, "scrollIntoView", originalScrollIntoView);
  else Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});

async function open() {
  fireEvent.click(screen.getByRole("combobox", { name: /^Site:/ }));
  return screen.findByPlaceholderText("Search...");
}

describe("SelectBox retained search and selection contracts", () => {
  it.each(["value", "key", "description"] as const)("ranks exact, prefix and substring matches in %s with trimmed case-insensitive search", async (field) => {
    const entries = ["substring", "prefix", "exact"].map((match) => ({
      value: `${match}-id`, key: `${match}-label`, description: `${match}-detail`,
      [field]: match === "exact" ? "Needle" : match === "prefix" ? "Needle suffix" : "a Needle inside",
    }));
    const changed = vi.fn();
    render(<SelectBox accessibleLabel="Site" options={entries} onChange={changed} emptyPlaceholder="No matching sites" />);
    const search = await open();
    fireEvent.change(search, { target: { value: "  nEeDlE  " } });
    await waitFor(() => expect(screen.getAllByRole("option").map((item) => item.getAttribute("data-value")))
      .toEqual([entries[2].value, entries[1].value, entries[0].value]));
    expect(changed).not.toHaveBeenCalled();
    fireEvent.change(search, { target: { value: "absent" } });
    expect(await screen.findByText("No matching sites")).toBeTruthy();
    expect(screen.queryAllByRole("option")).toHaveLength(0);
  });

  it("keeps single selection as one string callback, closes, restores focus and preserves the search when reopened", async () => {
    const changed = vi.fn();
    function Harness() {
      const [value, setValue] = React.useState("");
      return <SelectBox accessibleLabel="Site" options={options} value={value} onChange={(next) => { changed(next); setValue(next as string); }} />;
    }
    render(<Harness />);
    const trigger = screen.getByRole("combobox", { name: /^Site:/ });
    const search = await open();
    fireEvent.change(search, { target: { value: "Secondary" } });
    fireEvent.click(await screen.findByRole("option", { name: /Beta/ }));
    expect(changed).toHaveBeenCalledExactlyOnceWith("beta");
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    expect(trigger.getAttribute("aria-label")).toBe("Site: Beta. Open options");
    expect((await open() as HTMLInputElement).value).toBe("Secondary");
  });

  it("toggles multi values in value order while keeping options open and search intact", async () => {
    const changed = vi.fn();
    function Harness() {
      const [value, setValue] = React.useState<string[]>(["gamma"]);
      return <SelectBox accessibleLabel="Site" multiple options={options} value={value} onChange={(next) => { changed(next); setValue(next as string[]); }} />;
    }
    render(<Harness />);
    const search = await open();
    fireEvent.change(search, { target: { value: "site" } });
    fireEvent.click(await screen.findByRole("option", { name: /Alpha/ }));
    expect(changed).toHaveBeenLastCalledWith(["gamma", "alpha"]);
    expect(screen.getByRole("combobox", { name: "Site: Alpha, Gamma. Open options" })).toBeTruthy();
    expect((search as HTMLInputElement).value).toBe("site");
    expect(screen.getByRole("listbox")).toBeTruthy();
    fireEvent.click(screen.getByRole("option", { name: /Gamma/ }));
    expect(changed).toHaveBeenLastCalledWith(["alpha"]);
    expect(changed).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("listbox")).toBeTruthy();
  });

  it.each([false, true])("clears selection with the existing %s multiple payload and leaves the search separate", async (multiple) => {
    const changed = vi.fn();
    render(<SelectBox accessibleLabel="Site" multiple={multiple} options={options} value={multiple ? ["alpha"] : "alpha"} onChange={changed} />);
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(changed).toHaveBeenCalledExactlyOnceWith(multiple ? [] : "");
    expect(screen.queryByRole("listbox")).toBeNull();
    const search = await open();
    fireEvent.change(search, { target: { value: "Primary" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect((search as HTMLInputElement).value).toBe("");
    expect(screen.getAllByRole("option")).toHaveLength(3);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("listbox")).toBeTruthy();
  });

  it("preserves chip removal as a separate native button without opening or submitting the form", () => {
    const changed = vi.fn();
    const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(<form onSubmit={submitted}><SelectBox accessibleLabel="Site" multiple options={options} value={["gamma", "alpha"]} onChange={changed} /></form>);
    const remove = screen.getByRole("button", { name: "Remove Alpha" });
    expect(remove.tagName).toBe("BUTTON");
    expect(remove.getAttribute("type")).toBe("button");
    expect(remove.parentElement?.tagName).toBe("SPAN");
    expect(remove.parentElement?.classList.contains("nv-tag")).toBe(true);
    expect(remove.parentElement?.classList.contains("nv-tag--color-gray")).toBe(true);
    expect(remove.parentElement?.classList.contains("nv-tag--kind-outline")).toBe(true);
    fireEvent.click(remove);
    expect(changed).toHaveBeenCalledExactlyOnceWith(["gamma"]);
    expect(submitted).not.toHaveBeenCalled();
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("preserves disabled controls, ids, descriptions and ARIA-only required/invalid state", () => {
    const changed = vi.fn();
    const { container } = render(<SelectBox id="site" accessibleLabel="Site" multiple options={options} value={["alpha"]}
      disabled required invalid describedBy="site-help" className="w-48" onChange={changed} />);
    const trigger = screen.getByRole("combobox", { name: /^Site:/ }) as HTMLButtonElement;
    expect(trigger.id).toBe("site");
    expect(trigger.getAttribute("aria-controls")).toBe("site__options");
    expect(trigger.getAttribute("aria-describedby")).toBe("site-help");
    expect(trigger.getAttribute("aria-required")).toBe("true");
    expect(trigger.getAttribute("aria-invalid")).toBe("true");
    expect(trigger.hasAttribute("required")).toBe(false);
    expect(trigger.parentElement?.classList.contains("w-48")).toBe(true);
    expect(trigger.parentElement?.classList.contains("nv-input-shell")).toBe(true);
    for (const button of container.querySelectorAll("button")) {
      expect(button.disabled).toBe(true);
      fireEvent.click(button);
    }
    expect(changed).not.toHaveBeenCalled();
    expect(container.querySelector("input, select")).toBeNull();
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("forwards the ref to the separate search input and keeps nonsearchable selections input-free", async () => {
    const ref = React.createRef<HTMLInputElement>();
    const changed = vi.fn();
    const { rerender } = render(<SelectBox ref={ref} id="site" accessibleLabel="Site" options={options} onChange={changed} />);
    expect(ref.current).toBeNull();
    const search = await open();
    expect(ref.current).toBe(search);
    expect(ref.current).toBeInstanceOf(HTMLInputElement);
    expect(document.activeElement).toBe(search);
    fireEvent.keyDown(search, { key: "Escape" });
    await waitFor(() => expect(ref.current).toBeNull());
    rerender(<SelectBox ref={ref} id="site" accessibleLabel="Site" options={options} searchable={false} onChange={changed} />);
    fireEvent.click(screen.getByRole("combobox", { name: /^Site:/ }));
    const alpha = await screen.findByRole("option", { name: /Alpha/ });
    expect(ref.current).toBeNull();
    expect(screen.queryByPlaceholderText("Search...")).toBeNull();
    fireEvent.click(alpha);
    expect(changed).toHaveBeenCalledExactlyOnceWith("alpha");
  });
});

describe("retained cmdk input and keyboard contracts", () => {
  it("forwards native props, refs and events and skips disabled items during keyboard selection", async () => {
    const inputRef = React.createRef<HTMLInputElement>();
    const itemRef = React.createRef<HTMLDivElement>();
    const focus = vi.fn();
    const blur = vi.fn();
    const paste = vi.fn();
    const keys = vi.fn();
    const selected = vi.fn();
    render(<Command label="Choose a site">
      <CommandInput ref={inputRef} id="command-search" name="query" aria-describedby="query-help" placeholder="Find site"
        className="probe-input" onFocus={focus} onBlur={blur} onPaste={paste} onKeyDown={keys} />
      <CommandList><CommandEmpty>No site</CommandEmpty><CommandGroup heading="Sites">
        <CommandItem value="alpha" onSelect={selected}>Alpha</CommandItem>
        <CommandItem value="beta" disabled onSelect={selected}>Beta</CommandItem>
        <CommandItem ref={itemRef} value="gamma" onSelect={selected}>Gamma</CommandItem>
      </CommandGroup></CommandList>
    </Command>);
    const input = screen.getByPlaceholderText("Find site") as HTMLInputElement;
    expect(inputRef.current).toBe(input);
    expect(input.name).toBe("query");
    // cmdk owns the input id so its generated label remains associated.
    expect(input.id).toBeTruthy();
    expect(document.querySelector(`label[for="${input.id}"]`)?.textContent).toBe("Choose a site");
    expect(input.getAttribute("aria-describedby")).toBe("query-help");
    expect(input.classList.contains("probe-input")).toBe(true);
    expect(input.parentElement?.classList.contains("nv-input-shell")).toBe(true);
    expect(itemRef.current).toBe(screen.getByRole("option", { name: "Gamma" }));
    expect(itemRef.current?.classList.contains("nv-command-item")).toBe(true);
    expect(screen.getByRole("group", { name: "Sites" })).toBeTruthy();
    act(() => input.focus());
    fireEvent.paste(input, { clipboardData: { getData: () => "site" } });
    await waitFor(() => expect(screen.getByRole("option", { name: "Alpha" }).getAttribute("aria-selected")).toBe("true"));
    fireEvent.keyDown(input, { key: "ArrowDown" });
    await waitFor(() => expect(itemRef.current?.getAttribute("aria-selected")).toBe("true"));
    fireEvent.keyDown(input, { key: "Enter", keyCode: 13 });
    expect(selected).toHaveBeenCalledExactlyOnceWith("gamma");
    expect(focus).toHaveBeenCalledTimes(1);
    expect(paste).toHaveBeenCalledTimes(1);
    expect(keys).toHaveBeenCalledTimes(2);
    act(() => input.blur());
    expect(blur).toHaveBeenCalledTimes(1);
  });
});
