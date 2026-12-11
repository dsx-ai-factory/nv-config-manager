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
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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
  it("selects the first remaining option after its active option is removed", async () => {
    const changed = vi.fn();
    const entries = [{ key: "Alpha", value: "alpha" }, { key: "Beta", value: "beta" }];
    const { rerender } = render(<SelectBox accessibleLabel="Site" options={entries} onChange={changed} />);
    const search = await open();
    fireEvent.keyDown(search, { key: "ArrowDown" });
    expect(search.getAttribute("aria-activedescendant")).toBe(screen.getByRole("option", { name: "Alpha" }).id);
    rerender(<SelectBox accessibleLabel="Site" options={entries.slice(1)} onChange={changed} />);
    fireEvent.keyDown(search, { key: "Enter" });
    expect(changed).toHaveBeenCalledExactlyOnceWith("beta");
  });
  it.each(["value", "key", "description"] as const)("ranks exact, prefix and substring matches in %s with trimmed case-insensitive search", async (field) => {
    const entries = ["substring", "prefix", "exact"].map((match) => ({
      value: `${match}-id`, key: `${match}-label`, description: `${match}-detail`,
      [field]: match === "exact" ? "Needle" : match === "prefix" ? "Needle suffix" : "a Needle inside",
    }));
    const changed = vi.fn();
    render(<SelectBox accessibleLabel="Site" options={entries} onChange={changed} emptyPlaceholder="No matching sites" />);
    const search = await open();
    fireEvent.change(search, { target: { value: "  nEeDlE  " } });
    await waitFor(() => expect(screen.getAllByRole("option").map((item) => item.getAttribute("value")))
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

  it("exposes multiselect choices separately from the keyboard-active option", async () => {
    const changed = vi.fn();
    function Harness() {
      const [value, setValue] = React.useState<string[]>(["gamma", "alpha"]);
      return <SelectBox accessibleLabel="Site" multiple options={options} value={value}
        onChange={(next) => { changed(next); setValue(next as string[]); }} />;
    }
    render(<Harness />);
    const search = await open();
    const alpha = screen.getByRole("option", { name: /Alpha/ });
    const beta = screen.getByRole("option", { name: /Beta/ });
    const gamma = screen.getByRole("option", { name: /Gamma/ });
    expect(screen.getByRole("listbox").getAttribute("aria-multiselectable")).toBe("true");
    expect(alpha.getAttribute("aria-selected")).toBe("true");
    expect(beta.getAttribute("aria-selected")).toBe("false");
    expect(gamma.getAttribute("aria-selected")).toBe("true");

    for (let moves = 0; moves < options.length && search.getAttribute("aria-activedescendant") !== beta.id; moves += 1) {
      fireEvent.keyDown(search, { key: "ArrowDown" });
      await waitFor(() => expect(search.getAttribute("aria-activedescendant")).toBeTruthy());
    }
    expect(search.getAttribute("aria-activedescendant")).toBe(beta.id);
    expect(alpha.getAttribute("aria-selected")).toBe("true");
    expect(beta.getAttribute("aria-selected")).toBe("false");
    expect(gamma.getAttribute("aria-selected")).toBe("true");
    expect(changed).not.toHaveBeenCalled();

    fireEvent.keyDown(search, { key: "Enter", keyCode: 13 });
    expect(changed).toHaveBeenLastCalledWith(["gamma", "alpha", "beta"]);
    expect(beta.getAttribute("aria-selected")).toBe("true");
    expect(search.getAttribute("aria-activedescendant")).toBe(beta.id);
    fireEvent.keyDown(search, { key: "Enter", keyCode: 13 });
    expect(changed).toHaveBeenLastCalledWith(["gamma", "alpha"]);
    expect(beta.getAttribute("aria-selected")).toBe("false");
    expect(alpha.getAttribute("aria-selected")).toBe("true");
    expect(gamma.getAttribute("aria-selected")).toBe("true");
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it.each([false, true])("selects with Enter without submitting and restores focus after Escape (multiple=%s)", async (multiple) => {
    const changed = vi.fn();
    const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
    function Harness() {
      const [value, setValue] = React.useState<string | string[]>(multiple ? [] : "");
      return <form onSubmit={submitted}><SelectBox accessibleLabel="Site" multiple={multiple}
        options={options} value={value} onChange={(next) => { changed(next); setValue(next); }} /></form>;
    }
    render(<Harness />);
    const trigger = screen.getByRole("combobox", { name: /^Site:/ });
    const search = await open();
    const beta = screen.getByRole("option", { name: /Beta/ });
    for (let moves = 0; moves < options.length && search.getAttribute("aria-activedescendant") !== beta.id; moves += 1) {
      fireEvent.keyDown(search, { key: "ArrowDown" });
      await waitFor(() => expect(search.getAttribute("aria-activedescendant")).toBeTruthy());
    }
    expect(search.getAttribute("aria-activedescendant")).toBe(beta.id);
    expect(fireEvent.keyDown(search, { key: "Enter", keyCode: 13 })).toBe(false);
    expect(changed).toHaveBeenCalledExactlyOnceWith(multiple ? ["beta"] : "beta");
    expect(submitted).not.toHaveBeenCalled();

    const reopenedSearch = multiple ? search : await open();
    fireEvent.keyDown(reopenedSearch, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    expect(changed).toHaveBeenCalledTimes(1);
    expect(submitted).not.toHaveBeenCalled();
  });

  it("keeps Enter on Clear search separate from option activation", async () => {
    const changed = vi.fn();
    render(<SelectBox accessibleLabel="Site" options={options} onChange={changed} />);
    const search = await open();
    fireEvent.change(search, { target: { value: "Alpha" } });
    const alpha = await screen.findByRole("option", { name: /Alpha/ });
    fireEvent.keyDown(search, { key: "ArrowDown" });
    await waitFor(() => expect(search.getAttribute("aria-activedescendant")).toBe(alpha.id));
    const clear = screen.getByRole("button", { name: "Clear search" });
    act(() => clear.focus());
    expect(fireEvent.keyDown(clear, { key: "Enter", keyCode: 13 })).toBe(true);
    expect(changed).not.toHaveBeenCalled();
    // jsdom does not synthesize a native button click from keyboard events.
    fireEvent.click(clear);
    expect((search as HTMLInputElement).value).toBe("");
    expect(screen.getAllByRole("option")).toHaveLength(3);
    expect(changed).not.toHaveBeenCalled();
  });

  it("selects the first ranked search match with Enter without prior arrow navigation", async () => {
    const changed = vi.fn();
    const entries = [
      { value: "alpha", key: "A Needle inside" },
      { value: "beta", key: "Needle suffix" },
      { value: "gamma", key: "Needle" },
    ];
    render(<SelectBox accessibleLabel="Site" options={entries} onChange={changed} />);
    const search = await open();
    fireEvent.change(search, { target: { value: "needle" } });
    await waitFor(() => expect(screen.getAllByRole("option").map((option) => option.getAttribute("value")))
      .toEqual(["gamma", "beta", "alpha"]));
    expect(fireEvent.keyDown(search, { key: "Enter", keyCode: 13 })).toBe(false);
    expect(changed).toHaveBeenCalledExactlyOnceWith("gamma");
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  });

  it.each([
    { isComposing: true, keyCode: 13 },
    { isComposing: false, keyCode: 229 },
  ])("does not activate an option while committing IME input (%j)", async (composition) => {
    const changed = vi.fn();
    render(<SelectBox accessibleLabel="Site" options={options} onChange={changed} />);
    const search = await open();
    fireEvent.change(search, { target: { value: "Alpha" } });
    const alpha = await screen.findByRole("option", { name: /Alpha/ });
    fireEvent.keyDown(search, { key: "ArrowDown" });
    await waitFor(() => expect(search.getAttribute("aria-activedescendant")).toBe(alpha.id));

    expect(fireEvent.keyDown(search, { key: "Enter", ...composition })).toBe(true);
    expect(changed).not.toHaveBeenCalled();
    expect((search as HTMLInputElement).value).toBe("Alpha");
    expect(screen.getByRole("listbox")).toBeTruthy();
  });

  it("supports ArrowDown and Enter on the nonsearchable listbox", async () => {
    const changed = vi.fn();
    render(<SelectBox accessibleLabel="Site" searchable={false} options={options} onChange={changed} />);
    const trigger = screen.getByRole("combobox", { name: /^Site:/ });
    fireEvent.click(trigger);
    const listbox = await screen.findByRole("listbox");
    await waitFor(() => expect(document.activeElement).toBe(listbox));
    const beta = screen.getByRole("option", { name: /Beta/ });
    for (let moves = 0; moves < options.length && listbox.getAttribute("aria-activedescendant") !== beta.id; moves += 1) {
      fireEvent.keyDown(listbox, { key: "ArrowDown" });
      await waitFor(() => expect(listbox.getAttribute("aria-activedescendant")).toBeTruthy());
    }
    expect(listbox.getAttribute("aria-activedescendant")).toBe(beta.id);
    expect(fireEvent.keyDown(listbox, { key: "Enter", keyCode: 13 })).toBe(false);
    expect(changed).toHaveBeenCalledExactlyOnceWith("beta");
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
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

  it.each([false, true])("closes an open searchable=%s picker when disabled and stays closed when re-enabled", async (searchable) => {
    const changed = vi.fn();
    const picker = (disabled: boolean) => (
      <SelectBox accessibleLabel="Site" multiple options={options} value={["alpha"]}
        searchable={searchable} disabled={disabled} onChange={changed} />
    );
    const { rerender } = render(picker(false));
    const trigger = screen.getByRole("combobox", { name: /^Site:/ }) as HTMLButtonElement;
    fireEvent.click(trigger);
    await screen.findByRole("option", { name: /Beta/ });

    rerender(picker(true));
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
    expect(trigger.disabled).toBe(true);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByPlaceholderText("Search...")).toBeNull();
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove Alpha" }));
    expect(changed).not.toHaveBeenCalled();
    expect(screen.queryByRole("listbox")).toBeNull();

    rerender(picker(false));
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(trigger);
    fireEvent.click(await screen.findByRole("option", { name: /Beta/ }));
    expect(changed).toHaveBeenCalledExactlyOnceWith(["alpha", "beta"]);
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
