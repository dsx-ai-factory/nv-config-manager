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
import { afterEach, describe, expect, it, vi } from "vitest";

import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";

afterEach(cleanup);
function sections(disabledMiddle = false) {
  return ["History", "Output", "Inputs"].map((label, index) => (
    <AccordionItem value={label} key={label} disabled={disabledMiddle && index === 1}>
      <AccordionTrigger>{label}</AccordionTrigger>
      <AccordionContent><span>{label} content</span></AccordionContent>
    </AccordionItem>
  ));
}
function trigger(name: string) { return screen.getByRole("button", { name }); }
async function toggle(name: string, open: boolean) {
  fireEvent.click(trigger(name));
  await waitFor(() => expect(trigger(name).getAttribute("aria-expanded")).toBe(String(open)));
}

describe("native Foundations Accordion", () => {
  it("uses details/summary refs, native labels and named content regions", () => {
    const root = React.createRef<HTMLDivElement>();
    const item = React.createRef<HTMLDetailsElement>();
    const summary = React.createRef<HTMLElement>();
    const content = React.createRef<HTMLDivElement>();
    const onClick = vi.fn();
    render(<Accordion type="multiple" defaultValue={["output"]} ref={root} id="sections" className="root-class">
      <AccordionItem value="output" ref={item} id="output-item" className="item-class">
        <AccordionTrigger ref={summary} className="trigger-class" onClick={onClick}>Output</AccordionTrigger>
        <AccordionContent ref={content} className="content-class p-2" data-probe="content"><a href="/configs">View config</a></AccordionContent>
      </AccordionItem>
    </Accordion>);
    const button = trigger("Output");
    const region = screen.getByRole("region", { name: "Output" });
    expect(root.current?.id).toBe("sections");
    expect(root.current?.classList.contains("nv-accordion-root")).toBe(true);
    expect(root.current?.classList.contains("root-class")).toBe(true);
    expect(item.current?.tagName).toBe("DETAILS");
    expect(item.current?.open).toBe(true);
    expect(item.current?.id).toBe("output-item");
    expect(summary.current).toBe(button);
    expect(button.tagName).toBe("SUMMARY");
    expect(button.parentElement).toBe(item.current);
    expect(button.classList.contains("nv-accordion-trigger")).toBe(true);
    expect(button.querySelectorAll(".nv-animated-chevron")).toHaveLength(1);
    expect(button.getAttribute("aria-controls")).toBe(region.id);
    expect(region.getAttribute("aria-labelledby")).toBe(button.id);
    expect(content.current).toBe(region);
    expect(region.classList.contains("content-class")).toBe(true);
    expect(region.getAttribute("data-probe")).toBe("content");
    expect(screen.getByRole("link", { name: "View config" }).getAttribute("href")).toBe("/configs");
    act(() => summary.current?.focus());
    expect(document.activeElement).toBe(button);
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("preserves independent multiple sections and array callback order", async () => {
    const changed = vi.fn();
    render(<Accordion type="multiple" defaultValue={["Output"]} onValueChange={changed}>{sections()}</Accordion>);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    expect(changed).not.toHaveBeenCalled();
    await toggle("History", true);
    expect(changed).toHaveBeenLastCalledWith(["Output", "History"]);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    await toggle("Inputs", true);
    expect(changed).toHaveBeenLastCalledWith(["Output", "History", "Inputs"]);
    await toggle("Output", false);
    expect(changed).toHaveBeenLastCalledWith(["History", "Inputs"]);
    expect(changed).toHaveBeenCalledTimes(3);
  });

  it("keeps a single noncollapsible selection until another section opens", async () => {
    const changed = vi.fn();
    render(<Accordion type="single" defaultValue="Output" onValueChange={changed}>{sections()}</Accordion>);
    fireEvent.click(trigger("Output"));
    expect((trigger("Output").parentElement as HTMLDetailsElement).open).toBe(true);
    expect(changed).not.toHaveBeenCalled();
    await toggle("History", true);
    expect(changed).toHaveBeenCalledExactlyOnceWith("History");
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("false");
  });

  it("supports controlled single values and explicit collapsibility", async () => {
    const changed = vi.fn();
    function Harness() {
      const [value, setValue] = React.useState("History");
      return <Accordion type="single" collapsible value={value} onValueChange={(next) => { changed(next); setValue(next); }}>{sections()}</Accordion>;
    }
    render(<Harness />);
    await toggle("Output", true);
    expect(changed).toHaveBeenLastCalledWith("Output");
    expect(trigger("History").getAttribute("aria-expanded")).toBe("false");
    await toggle("Output", false);
    expect(changed).toHaveBeenLastCalledWith("");
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it("updates controlled multiple sections when the caller changes values", () => {
    const changed = vi.fn();
    const { rerender } = render(<Accordion type="multiple" value={["Output"]} onValueChange={changed}>{sections()}</Accordion>);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    rerender(<Accordion type="multiple" value={["Inputs"]} onValueChange={changed}>{sections()}</Accordion>);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("false");
    expect(trigger("Inputs").getAttribute("aria-expanded")).toBe("true");
    expect(changed).not.toHaveBeenCalled();
  });

  it("preserves disabled root/item behavior and caller cancellation", async () => {
    const changed = vi.fn();
    const { rerender } = render(<Accordion type="multiple" disabled onValueChange={changed}>{sections()}</Accordion>);
    for (const button of screen.getAllByRole("button")) {
      expect(button.getAttribute("aria-disabled")).toBe("true");
      fireEvent.click(button);
      expect((button.parentElement as HTMLDetailsElement).open).toBe(false);
    }
    rerender(<Accordion type="multiple" onValueChange={changed}>{sections(true)}</Accordion>);
    fireEvent.click(trigger("Output"));
    expect((trigger("Output").parentElement as HTMLDetailsElement).open).toBe(false);
    rerender(<Accordion type="multiple" onValueChange={changed}>
      <AccordionItem value="output"><AccordionTrigger onClick={(event) => event.preventDefault()}>Output</AccordionTrigger><AccordionContent>Output content</AccordionContent></AccordionItem>
    </Accordion>);
    fireEvent.click(trigger("Output"));
    expect((trigger("Output").parentElement as HTMLDetailsElement).open).toBe(false);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(changed).not.toHaveBeenCalled();
  });

  it("uses native vertical navigation, Home/End, disabled skipping and bounded focus", () => {
    const changed = vi.fn();
    render(<Accordion type="multiple" onValueChange={changed}>{sections(true)}</Accordion>);
    act(() => trigger("History").focus());
    fireEvent.keyDown(trigger("History"), { key: "ArrowDown" });
    expect(document.activeElement).toBe(trigger("Inputs"));
    fireEvent.keyDown(trigger("Inputs"), { key: "ArrowDown" });
    expect(document.activeElement).toBe(trigger("Inputs"));
    fireEvent.keyDown(trigger("Inputs"), { key: "Home" });
    expect(document.activeElement).toBe(trigger("History"));
    fireEvent.keyDown(trigger("History"), { key: "End" });
    expect(document.activeElement).toBe(trigger("Inputs"));
    fireEvent.keyDown(trigger("Inputs"), { key: "ArrowUp" });
    expect(document.activeElement).toBe(trigger("History"));
    expect(changed).not.toHaveBeenCalled();
  });

  it("honors root keyboard cancellation", () => {
    const keyDown = vi.fn((event: React.KeyboardEvent) => event.preventDefault());
    render(<Accordion type="multiple" onKeyDown={keyDown}>{sections()}</Accordion>);
    act(() => trigger("History").focus());
    expect(fireEvent.keyDown(trigger("History"), { key: "ArrowDown" })).toBe(false);
    expect(document.activeElement).toBe(trigger("History"));
    expect(keyDown).toHaveBeenCalledTimes(1);
  });

  it("mounts details lazily and unmounts them again when collapsed", async () => {
    const mounted = vi.fn();
    const unmounted = vi.fn();
    function Content() {
      React.useEffect(() => { mounted(); return () => { unmounted(); }; }, []);
      return <input aria-label="Output editor" defaultValue="initial" />;
    }
    render(<Accordion type="multiple"><AccordionItem value="output"><AccordionTrigger>Output</AccordionTrigger><AccordionContent><Content /></AccordionContent></AccordionItem></Accordion>);
    expect(mounted).not.toHaveBeenCalled();
    await toggle("Output", true);
    expect(mounted).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "edited" } });
    await toggle("Output", false);
    expect(unmounted).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("textbox")).toBeNull();
    await toggle("Output", true);
    expect(mounted).toHaveBeenCalledTimes(2);
    expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("initial");
  });

  it("retains force-mounted input state inside collapsed native details", async () => {
    const mounted = vi.fn();
    function Content() {
      React.useEffect(() => { mounted(); }, []);
      return <input aria-label="Persistent editor" defaultValue="initial" />;
    }
    const content = React.createRef<HTMLDivElement>();
    render(<Accordion type="multiple"><AccordionItem value="output"><AccordionTrigger>Output</AccordionTrigger><AccordionContent forceMount ref={content}><Content /></AccordionContent></AccordionItem></Accordion>);
    const editor = screen.getByLabelText("Persistent editor") as HTMLInputElement;
    fireEvent.change(editor, { target: { value: "edited" } });
    await toggle("Output", true);
    await toggle("Output", false);
    expect(content.current?.getAttribute("data-state")).toBe("closed");
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Persistent editor")).toBe(editor);
    expect(editor.value).toBe("edited");
  });
});
