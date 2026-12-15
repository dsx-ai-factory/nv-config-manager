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
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView"); });

function triggers() {
  return <TabsList aria-label="Config views"><TabsTrigger value="first">First</TabsTrigger><TabsTrigger value="disabled" disabled>Disabled</TabsTrigger><TabsTrigger value="last">Last</TabsTrigger></TabsList>;
}
function panels() {
  return <><TabsContent value="first">First panel</TabsContent><TabsContent value="last">Last panel</TabsContent></>;
}

describe("native Foundations Tabs", () => {
  it("uses native scrollable anatomy and links named tabs to their panels", () => {
    const root = React.createRef<HTMLDivElement>();
    const list = React.createRef<HTMLDivElement>();
    const trigger = React.createRef<HTMLButtonElement>();
    const content = React.createRef<HTMLDivElement>();
    render(<Tabs defaultValue="leases" ref={root} data-testid="tabs">
      <TabsList ref={list} aria-label="DHCP collections" className="w-full">
        <TabsTrigger value="leases" ref={trigger}>Leases</TabsTrigger>
        <TabsTrigger value="pools">Pools</TabsTrigger>
      </TabsList>
      <TabsContent value="leases" ref={content} className="grid gap-3" data-panel="leases">Active leases</TabsContent>
      <TabsContent value="pools">Address pools</TabsContent>
    </Tabs>);
    const tab = screen.getByRole("tab", { name: "Leases" });
    const panel = screen.getByRole("tabpanel", { name: "Leases" });
    expect(root.current).toBe(screen.getByTestId("tabs"));
    expect(root.current?.classList.contains("nv-tabs-root")).toBe(true);
    expect(list.current).toBe(screen.getByRole("tablist", { name: "DHCP collections" }));
    expect(list.current?.classList.contains("nv-tabs-list--kind-secondary")).toBe(true);
    expect(tab.parentElement?.classList.contains("nv-tabs-scroll-container")).toBe(true);
    expect(trigger.current).toBe(tab);
    expect(tab.getAttribute("aria-controls")).toBe(panel.id);
    expect(panel.getAttribute("aria-labelledby")).toBe(tab.id);
    expect(content.current).toBe(panel);
    expect(panel.getAttribute("data-panel")).toBe("leases");
    expect(panel.classList.contains("grid")).toBe(true);
    expect(panel.classList.contains("block")).toBe(false);
    expect(screen.queryByText("Address pools")).toBeNull();
  });

  it("keeps automatic horizontal activation, disabled skipping, Home/End and looping", () => {
    const changed = vi.fn();
    render(<Tabs defaultValue="first" onValueChange={changed}>{triggers()}{panels()}</Tabs>);
    const first = screen.getByRole("tab", { name: "First" });
    const last = screen.getByRole("tab", { name: "Last" });
    act(() => first.focus());
    expect(changed).not.toHaveBeenCalled();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(document.activeElement).toBe(last);
    expect(changed).toHaveBeenCalledExactlyOnceWith("last");
    expect(screen.getByRole("tabpanel").textContent).toBe("Last panel");
    fireEvent.keyDown(last, { key: "ArrowRight" });
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: "End" });
    expect(document.activeElement).toBe(last);
    fireEvent.keyDown(last, { key: "Home" });
    expect(document.activeElement).toBe(first);
    expect((screen.getByRole("tab", { name: "Disabled" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("supports native manual activation without selecting on arrow focus", () => {
    const changed = vi.fn();
    render(<Tabs defaultValue="first" activationMode="manual" onValueChange={changed}>{triggers()}{panels()}</Tabs>);
    const first = screen.getByRole("tab", { name: "First" });
    const last = screen.getByRole("tab", { name: "Last" });
    act(() => first.focus());
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(document.activeElement).toBe(last);
    expect(changed).not.toHaveBeenCalled();
    expect(screen.getByRole("tabpanel").textContent).toBe("First panel");
    // Native buttons dispatch click for Enter/Space in the browser.
    fireEvent.click(last);
    expect(changed).toHaveBeenCalledExactlyOnceWith("last");
    fireEvent.click(last);
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it("preserves the shared config filter when the controlled panel value changes", () => {
    const mounted = vi.fn();
    function Content() {
      React.useEffect(() => { mounted(); }, []);
      return <input aria-label="Shared filter" defaultValue="retained" />;
    }
    function Harness() {
      const [value, setValue] = React.useState("first");
      return <Tabs value={value} onValueChange={setValue}>{triggers()}<TabsContent value={value}><Content /></TabsContent></Tabs>;
    }
    render(<Harness />);
    const input = screen.getByRole("textbox", { name: "Shared filter" }) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "leaf" } });
    const last = screen.getByRole("tab", { name: "Last" });
    fireEvent.click(last);
    expect(screen.getByRole("textbox", { name: "Shared filter" })).toBe(input);
    expect(input.value).toBe("leaf");
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(last.getAttribute("aria-controls")).toBe(screen.getByRole("tabpanel").id);
  });

  it("keeps controlled selection until the caller supplies its next value", () => {
    const changed = vi.fn();
    const { rerender } = render(<Tabs value="first" onValueChange={changed}>{triggers()}{panels()}</Tabs>);
    fireEvent.click(screen.getByRole("tab", { name: "Last" }));
    expect(changed).toHaveBeenCalledExactlyOnceWith("last");
    expect(screen.getByRole("tabpanel").textContent).toBe("First panel");
    rerender(<Tabs value="last" onValueChange={changed}>{triggers()}{panels()}</Tabs>);
    expect(screen.getByRole("tabpanel").textContent).toBe("Last panel");
  });

  it("links panels rendered inside collection components such as the DHCP tables", () => {
    function Collection() { return <TabsContent value="first">Collection rows</TabsContent>; }
    render(<Tabs defaultValue="first">{triggers()}<Collection /></Tabs>);
    const first = screen.getByRole("tab", { name: "First" });
    const panel = screen.getByRole("tabpanel", { name: "First" });
    expect(first.getAttribute("aria-controls")).toBe(panel.id);
  });

  it("unmounts inactive panels and retains force-mounted state while hidden", () => {
    render(<Tabs defaultValue="first">{triggers()}
      <TabsContent value="first" forceMount><input aria-label="Kept input" defaultValue="initial" /></TabsContent>
      <TabsContent value="last"><input aria-label="Transient input" defaultValue="initial" /></TabsContent>
    </Tabs>);
    const kept = screen.getByRole("textbox", { name: "Kept input" }) as HTMLInputElement;
    fireEvent.change(kept, { target: { value: "edited" } });
    expect(screen.queryByRole("textbox", { name: "Transient input" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Last" }));
    expect(kept.closest('[role="tabpanel"]')?.hasAttribute("hidden")).toBe(true);
    expect(screen.queryByRole("textbox", { name: "Kept input" })).toBeNull();
    expect(screen.getByRole("textbox", { name: "Transient input" })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "First" }));
    expect(screen.getByRole("textbox", { name: "Kept input" })).toBe(kept);
    expect(kept.value).toBe("edited");
    expect(screen.queryByRole("textbox", { name: "Transient input" })).toBeNull();
  });
});
