// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import * as React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

afterEach(cleanup);

describe("Foundations presentation with retained Tabs behavior", () => {
  it("preserves native anatomy, refs, generated ARIA linkage and caller attributes", () => {
    const root = React.createRef<HTMLDivElement>();
    const list = React.createRef<HTMLDivElement>();
    const trigger = React.createRef<HTMLButtonElement>();
    const content = React.createRef<HTMLDivElement>();
    render(
      <Tabs defaultValue="leases" ref={root} data-testid="tabs" className="w-80">
        <TabsList ref={list} aria-label="DHCP collections" className="grid grid-cols-2">
          <TabsTrigger value="leases" ref={trigger}>Leases</TabsTrigger>
          <TabsTrigger value="pools">Pools</TabsTrigger>
        </TabsList>
        <TabsContent value="leases" ref={content} className="grid gap-3" data-panel="leases">
          Active leases
        </TabsContent>
        <TabsContent value="pools">Address pools</TabsContent>
      </Tabs>
    );
    const leases = screen.getByRole("tab", { name: "Leases" });
    const panel = screen.getByRole("tabpanel", { name: "Leases" });
    expect(root.current).toBe(screen.getByTestId("tabs"));
    expect(root.current?.classList.contains("nv-tabs-root")).toBe(true);
    expect(list.current).toBe(screen.getByRole("tablist", { name: "DHCP collections" }));
    expect(list.current?.classList.contains("nv-tabs-list--kind-secondary")).toBe(true);
    expect(list.current?.classList.contains("grid")).toBe(true);
    expect(list.current?.children).toHaveLength(2);
    expect(trigger.current).toBe(leases);
    expect(leases.tagName).toBe("BUTTON");
    expect(leases.parentElement).toBe(list.current);
    expect(leases.classList.contains("nv-tabs-trigger")).toBe(true);
    expect(leases.getAttribute("aria-controls")).toBe(panel.id);
    expect(panel.getAttribute("aria-labelledby")).toBe(leases.id);
    expect(content.current).toBe(panel);
    expect(panel.parentElement).toBe(root.current);
    expect(panel.getAttribute("data-panel")).toBe("leases");
    expect(panel.classList.contains("grid")).toBe(true);
    expect(panel.classList.contains("block")).toBe(false);
    expect(panel.hasAttribute("data-active")).toBe(true);
    expect(leases.hasAttribute("data-active")).toBe(true);
    expect(screen.getByRole("tab", { name: "Pools" }).hasAttribute("data-active")).toBe(false);
  });

  it("keeps default automatic activation, disabled skipping and keyboard looping", async () => {
    const changed = vi.fn();
    render(
      <Tabs defaultValue="first" onValueChange={changed}>
        <TabsList>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="disabled" disabled>Disabled</TabsTrigger>
          <TabsTrigger value="last">Last</TabsTrigger>
        </TabsList>
        <TabsContent value="first">First panel</TabsContent>
        <TabsContent value="last">Last panel</TabsContent>
      </Tabs>
    );
    const first = screen.getByRole("tab", { name: "First" });
    const last = screen.getByRole("tab", { name: "Last" });
    act(() => first.focus());
    expect(changed).not.toHaveBeenCalled();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    await waitFor(() => expect(document.activeElement).toBe(last));
    expect(changed).toHaveBeenCalledExactlyOnceWith("last");
    expect(screen.getByRole("tabpanel").textContent).toBe("Last panel");
    changed.mockClear();
    fireEvent.keyDown(last, { key: "ArrowRight" });
    await waitFor(() => expect(document.activeElement).toBe(first));
    expect(changed).toHaveBeenCalledExactlyOnceWith("first");
    expect((screen.getByRole("tab", { name: "Disabled" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("retains manual activation and one callback for each actual selection change", () => {
    const changed = vi.fn();
    render(
      <Tabs defaultValue="first" activationMode="manual" onValueChange={changed}>
        <TabsList>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="last">Last</TabsTrigger>
        </TabsList>
        <TabsContent value="first">First panel</TabsContent>
        <TabsContent value="last">Last panel</TabsContent>
      </Tabs>
    );
    const last = screen.getByRole("tab", { name: "Last" });
    act(() => last.focus());
    expect(changed).not.toHaveBeenCalled();
    expect(screen.getByRole("tabpanel").textContent).toBe("First panel");
    fireEvent.keyDown(last, { key: "Enter" });
    expect(changed).toHaveBeenCalledExactlyOnceWith("last");
    fireEvent.mouseDown(last, { button: 0 });
    fireEvent.click(last);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("tabpanel").textContent).toBe("Last panel");
  });

  it("keeps controlled dynamic-value panels mounted across selection updates", () => {
    const changed = vi.fn();
    const mounted = vi.fn();
    const unmounted = vi.fn();
    function Content() {
      React.useEffect(() => { mounted(); return unmounted; }, []);
      return <input aria-label="Shared filter" defaultValue="retained" />;
    }
    function Harness() {
      const [value, setValue] = React.useState("intended");
      return (
        <Tabs value={value} onValueChange={(next) => { changed(next); setValue(next); }}>
          <TabsList>
            <TabsTrigger value="intended">Intended</TabsTrigger>
            <TabsTrigger value="backup">Backup</TabsTrigger>
          </TabsList>
          <TabsContent value={value}><Content /></TabsContent>
        </Tabs>
      );
    }
    render(<Harness />);
    const input = screen.getByRole("textbox", { name: "Shared filter" });
    fireEvent.change(input, { target: { value: "leaf" } });
    const backup = screen.getByRole("tab", { name: "Backup" });
    fireEvent.mouseDown(backup, { button: 0 });
    fireEvent.click(backup);
    expect(changed).toHaveBeenCalledExactlyOnceWith("backup");
    expect(screen.getByRole("textbox", { name: "Shared filter" })).toBe(input);
    expect((input as HTMLInputElement).value).toBe("leaf");
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(unmounted).not.toHaveBeenCalled();
    expect(backup.getAttribute("aria-controls")).toBe(screen.getByRole("tabpanel").id);
  });

  it("honors caller cancellation before pointer, focus and keyboard selection", () => {
    const changed = vi.fn();
    render(
      <Tabs defaultValue="first" onValueChange={changed}>
        <TabsList>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="cancelled" onMouseDown={(event) => event.preventDefault()}
            onFocus={(event) => event.preventDefault()} onKeyDown={(event) => event.preventDefault()}>
            Cancelled
          </TabsTrigger>
        </TabsList>
        <TabsContent value="first">First panel</TabsContent>
        <TabsContent value="cancelled">Cancelled panel</TabsContent>
      </Tabs>
    );
    const cancelled = screen.getByRole("tab", { name: "Cancelled" });
    fireEvent.mouseDown(cancelled, { button: 0 });
    act(() => cancelled.focus());
    fireEvent.keyDown(cancelled, { key: "Enter" });
    expect(changed).not.toHaveBeenCalled();
    expect(screen.getByRole("tabpanel").textContent).toBe("First panel");
  });

  it("keeps vertical and RTL directional navigation and respects loop=false", async () => {
    const { rerender } = render(
      <Tabs defaultValue="first" orientation="vertical" dir="rtl">
        <TabsList loop={false}>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="last">Last</TabsTrigger>
        </TabsList>
      </Tabs>
    );
    const first = screen.getByRole("tab", { name: "First" });
    const last = screen.getByRole("tab", { name: "Last" });
    expect(screen.getByRole("tablist").getAttribute("aria-orientation")).toBe("vertical");
    act(() => first.focus());
    fireEvent.keyDown(first, { key: "ArrowDown" });
    await waitFor(() => expect(document.activeElement).toBe(last));
    fireEvent.keyDown(last, { key: "ArrowDown" });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(document.activeElement).toBe(last);
    rerender(
      <Tabs defaultValue="first" orientation="horizontal" dir="rtl">
        <TabsList loop={false}>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="last">Last</TabsTrigger>
        </TabsList>
      </Tabs>
    );
    act(() => first.focus());
    fireEvent.keyDown(first, { key: "ArrowLeft" });
    await waitFor(() => expect(document.activeElement).toBe(last));
  });

  it("retains hidden inactive panel shells while unmounting their children by default", () => {
    const mounted = vi.fn();
    const unmounted = vi.fn();
    function Child() {
      React.useEffect(() => { mounted(); return unmounted; }, []);
      return <input aria-label="Panel input" defaultValue="initial" />;
    }
    const { container } = render(
      <Tabs defaultValue="first">
        <TabsList>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="last">Last</TabsTrigger>
        </TabsList>
        <TabsContent value="first"><Child /></TabsContent>
        <TabsContent value="last">Last panel</TabsContent>
      </Tabs>
    );
    expect(container.querySelectorAll('[role="tabpanel"]')).toHaveLength(2);
    const input = screen.getByRole("textbox", { name: "Panel input" });
    fireEvent.change(input, { target: { value: "edited" } });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Last" }), { button: 0 });
    const hidden = container.querySelector('[role="tabpanel"][hidden]')!;
    expect(hidden.children).toHaveLength(0);
    expect(hidden.classList.contains("[&[hidden]]:hidden")).toBe(true);
    expect(unmounted).toHaveBeenCalledTimes(1);
    fireEvent.mouseDown(screen.getByRole("tab", { name: "First" }), { button: 0 });
    expect((screen.getByRole("textbox", { name: "Panel input" }) as HTMLInputElement).value).toBe("initial");
    expect(mounted).toHaveBeenCalledTimes(2);
  });

  it("preserves forceMount visibility, uncontrolled content and caller hidden overrides", () => {
    const { container } = render(
      <Tabs defaultValue="first">
        <TabsList>
          <TabsTrigger value="first">First</TabsTrigger>
          <TabsTrigger value="last">Last</TabsTrigger>
        </TabsList>
        <TabsContent value="first" forceMount><input aria-label="Kept input" defaultValue="initial" /></TabsContent>
        <TabsContent value="last" forceMount>Last panel</TabsContent>
        <TabsContent value="custom" forceMount hidden data-testid="custom-hidden">Hidden by caller</TabsContent>
      </Tabs>
    );
    const input = screen.getByRole("textbox", { name: "Kept input" });
    fireEvent.change(input, { target: { value: "edited" } });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Last" }), { button: 0 });
    expect(screen.getByRole("textbox", { name: "Kept input" })).toBe(input);
    expect((input as HTMLInputElement).value).toBe("edited");
    const firstPanel = input.closest('[role="tabpanel"]')!;
    expect(firstPanel.getAttribute("data-state")).toBe("inactive");
    expect(firstPanel.hasAttribute("hidden")).toBe(false);
    expect(firstPanel.hasAttribute("data-active")).toBe(true);
    expect(container.querySelectorAll('[role="tabpanel"]:not([hidden])')).toHaveLength(2);
    expect(screen.getByTestId("custom-hidden").hasAttribute("hidden")).toBe(true);
    expect(screen.getByTestId("custom-hidden").classList.contains("[&[hidden]]:hidden")).toBe(true);
  });

  it("preserves asChild elements, refs and child/adapter event composition without wrapper nodes", () => {
    const trigger = React.createRef<HTMLButtonElement>();
    const content = React.createRef<HTMLDivElement>();
    const adapterClick = vi.fn();
    const childClick = vi.fn();
    render(
      <Tabs defaultValue="first" asChild>
        <section data-testid="custom-root">
          <TabsList asChild><nav aria-label="Custom list">
            <TabsTrigger value="first" asChild ref={trigger} onClick={adapterClick}>
              <button onClick={childClick}>First</button>
            </TabsTrigger>
          </nav></TabsList>
          <TabsContent value="first" asChild ref={content}><article>First panel</article></TabsContent>
        </section>
      </Tabs>
    );
    const tab = screen.getByRole("tab", { name: "First" });
    const panel = screen.getByRole("tabpanel");
    expect(trigger.current).toBe(tab);
    expect(content.current).toBe(panel);
    expect(tab.tagName).toBe("BUTTON");
    expect(tab.parentElement?.tagName).toBe("NAV");
    expect(panel.tagName).toBe("ARTICLE");
    expect(panel.parentElement).toBe(screen.getByTestId("custom-root"));
    fireEvent.click(tab);
    expect(adapterClick).toHaveBeenCalledTimes(1);
    expect(childClick).toHaveBeenCalledTimes(1);
  });
});
