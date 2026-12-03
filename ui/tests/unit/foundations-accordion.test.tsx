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
import { Accordion as FoundationsAccordion } from "@nvidia/foundations-react-core/Accordion";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";

function sections(disabledMiddle = false) {
  return ["History", "Output", "Inputs"].map((label, index) => (
    <AccordionItem value={label} key={label} disabled={disabledMiddle && index === 1}>
      <AccordionTrigger>{label}</AccordionTrigger>
      <AccordionContent><span>{label} content</span></AccordionContent>
    </AccordionItem>
  ));
}

function trigger(name: string) {
  return screen.getByRole("button", { name });
}

afterEach(cleanup);

describe("Foundations Accordion compatibility adapter", () => {
  it("preserves h3/button/region anatomy, refs, IDs and native event targets", () => {
    const rootRef = React.createRef<HTMLDivElement>();
    const itemRef = React.createRef<HTMLDivElement>();
    const triggerRef = React.createRef<HTMLButtonElement>();
    const contentRef = React.createRef<HTMLDivElement>();
    const onClick = vi.fn();
    const onFocus = vi.fn();
    render(<Accordion type="multiple" defaultValue={["output"]} ref={rootRef} id="sections" className="root-class">
      <AccordionItem value="output" ref={itemRef} id="output-item" className="item-class">
        <AccordionTrigger ref={triggerRef} className="trigger-class" onFocus={onFocus}
          onClick={(event) => onClick(event.currentTarget, event.target)}>
          Output
        </AccordionTrigger>
        <AccordionContent ref={contentRef} className="inner-class p-2" data-probe="content">
          <a href="/configs">View config</a>
        </AccordionContent>
      </AccordionItem>
    </Accordion>);
    const button = trigger("Output");
    const heading = screen.getByRole("heading", { name: "Output", level: 3 });
    const region = screen.getByRole("region", { name: "Output" });
    expect(button.parentElement).toBe(heading);
    expect(button).toBeInstanceOf(HTMLButtonElement);
    expect(button.getAttribute("type")).toBe("button");
    expect(rootRef.current?.id).toBe("sections");
    expect(rootRef.current?.classList.contains("nv-accordion-root")).toBe(true);
    expect(rootRef.current?.classList.contains("root-class")).toBe(true);
    expect(itemRef.current?.id).toBe("output-item");
    expect(itemRef.current?.classList.contains("nv-accordion-item")).toBe(true);
    expect(triggerRef.current).toBe(button);
    expect(button.classList.contains("nv-accordion-trigger")).toBe(true);
    expect(button.classList.contains("trigger-class")).toBe(true);
    expect(button.querySelectorAll(".nv-animated-chevron")).toHaveLength(1);
    expect(button.querySelector(".nv-animated-chevron")?.getAttribute("aria-hidden")).toBe("true");
    expect(button.getAttribute("aria-controls")).toBe(region.id);
    expect(region.getAttribute("aria-labelledby")).toBe(button.id);
    expect(contentRef.current).toBe(region);
    expect(region.getAttribute("data-probe")).toBe("content");
    expect(region.classList.contains("inner-class")).toBe(false);
    expect(region.firstElementChild?.classList.contains("nv-accordion-content")).toBe(true);
    expect(region.firstElementChild?.classList.contains("inner-class")).toBe(true);
    expect(screen.getByRole("link", { name: "View config" }).getAttribute("href")).toBe("/configs");
    act(() => triggerRef.current?.focus());
    expect(document.activeElement).toBe(button);
    expect(onFocus).toHaveBeenCalledTimes(1);
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledExactlyOnceWith(button, button);
  });

  it("preserves independent multiple sections and array callback order", () => {
    const onValueChange = vi.fn();
    render(<Accordion type="multiple" defaultValue={["Output"]} onValueChange={onValueChange}>
      {sections()}
    </Accordion>);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    expect(trigger("History").getAttribute("aria-expanded")).toBe("false");
    expect(onValueChange).not.toHaveBeenCalled();
    fireEvent.click(trigger("History"));
    expect(onValueChange).toHaveBeenLastCalledWith(["Output", "History"]);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(trigger("Inputs"));
    expect(onValueChange).toHaveBeenLastCalledWith(["Output", "History", "Inputs"]);
    fireEvent.click(trigger("Output"));
    expect(onValueChange).toHaveBeenLastCalledWith(["History", "Inputs"]);
    expect(onValueChange).toHaveBeenCalledTimes(3);
  });

  it("retains single-mode noncollapsible default and caller click callbacks", () => {
    const onValueChange = vi.fn();
    const onClick = vi.fn();
    render(<Accordion type="single" defaultValue="output" onValueChange={onValueChange}>
      <AccordionItem value="output">
        <AccordionTrigger onClick={onClick}>Output</AccordionTrigger>
        <AccordionContent>Output content</AccordionContent>
      </AccordionItem>
      <AccordionItem value="history"><AccordionTrigger>History</AccordionTrigger></AccordionItem>
    </Accordion>);
    expect(trigger("Output").getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(trigger("Output"));
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(onValueChange).not.toHaveBeenCalled();
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(trigger("History"));
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith("history");
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("false");
  });

  it("preserves explicit collapsibility and controlled single values", () => {
    const onValueChange = vi.fn();
    const Harness = () => {
      const [value, setValue] = React.useState("History");
      return <Accordion type="single" collapsible value={value} onValueChange={(next) => { onValueChange(next); setValue(next); }}>
        {sections()}
      </Accordion>;
    };
    render(<Harness />);
    fireEvent.click(trigger("Output"));
    expect(onValueChange).toHaveBeenLastCalledWith("Output");
    expect(trigger("History").getAttribute("aria-expanded")).toBe("false");
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(trigger("Output"));
    expect(onValueChange).toHaveBeenLastCalledWith("");
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("false");
    expect(onValueChange).toHaveBeenCalledTimes(2);
  });

  it("does not mutate a controlled multiple value until its parent updates", () => {
    const onValueChange = vi.fn();
    const { rerender } = render(<Accordion type="multiple" value={["Output"]} onValueChange={onValueChange}>{sections()}</Accordion>);
    fireEvent.click(trigger("History"));
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith(["Output", "History"]);
    expect(trigger("History").getAttribute("aria-expanded")).toBe("false");
    rerender(<Accordion type="multiple" value={["Inputs"]} onValueChange={onValueChange}>{sections()}</Accordion>);
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("false");
    expect(trigger("Inputs").getAttribute("aria-expanded")).toBe("true");
    expect(onValueChange).toHaveBeenCalledTimes(1);
  });

  it("retains disabled root/item behavior and default-prevented activation", () => {
    const onValueChange = vi.fn();
    const { rerender } = render(<Accordion type="multiple" disabled onValueChange={onValueChange}>{sections()}</Accordion>);
    for (const button of screen.getAllByRole("button")) {
      expect(button.hasAttribute("disabled")).toBe(true);
      fireEvent.click(button);
    }
    expect(onValueChange).not.toHaveBeenCalled();
    rerender(<Accordion type="multiple" onValueChange={onValueChange}>{sections(true)}</Accordion>);
    fireEvent.click(trigger("Output"));
    expect(onValueChange).not.toHaveBeenCalled();
    rerender(<Accordion type="multiple" onValueChange={onValueChange}>
      <AccordionItem value="output">
        <AccordionTrigger onClick={(event) => event.preventDefault()}>Output</AccordionTrigger>
        <AccordionContent>Output content</AccordionContent>
      </AccordionItem>
    </Accordion>);
    fireEvent.click(trigger("Output"));
    expect(onValueChange).not.toHaveBeenCalled();
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("false");
  });

  it("retains vertical arrow wraparound, Home/End and disabled-item skipping", () => {
    const onValueChange = vi.fn();
    render(<Accordion type="multiple" onValueChange={onValueChange}>{sections(true)}</Accordion>);
    act(() => trigger("History").focus());
    fireEvent.keyDown(trigger("History"), { key: "ArrowDown" });
    expect(document.activeElement).toBe(trigger("Inputs"));
    fireEvent.keyDown(trigger("Inputs"), { key: "ArrowDown" });
    expect(document.activeElement).toBe(trigger("History"));
    fireEvent.keyDown(trigger("History"), { key: "ArrowUp" });
    expect(document.activeElement).toBe(trigger("Inputs"));
    fireEvent.keyDown(trigger("Inputs"), { key: "Home" });
    expect(document.activeElement).toBe(trigger("History"));
    fireEvent.keyDown(trigger("History"), { key: "End" });
    expect(document.activeElement).toBe(trigger("Inputs"));
    expect(onValueChange).not.toHaveBeenCalled();
  });

  it.each(["ltr", "rtl"] as const)("retains horizontal %s key navigation", (dir) => {
    render(<Accordion type="multiple" orientation="horizontal" dir={dir}>{sections()}</Accordion>);
    act(() => trigger("Output").focus());
    fireEvent.keyDown(trigger("Output"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(trigger(dir === "ltr" ? "Inputs" : "History"));
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "ArrowLeft" });
    expect(document.activeElement).toBe(trigger("Output"));
    fireEvent.keyDown(trigger("Output"), { key: "ArrowDown" });
    expect(document.activeElement).toBe(trigger("Output"));
    expect(trigger("Output").getAttribute("data-orientation")).toBe("horizontal");
  });

  it("retains root key event cancellation without changing focused triggers", () => {
    const onKeyDown = vi.fn((event: React.KeyboardEvent) => event.preventDefault());
    render(<Accordion type="multiple" onKeyDown={onKeyDown}>{sections()}</Accordion>);
    act(() => trigger("History").focus());
    expect(fireEvent.keyDown(trigger("History"), { key: "ArrowDown" })).toBe(false);
    expect(document.activeElement).toBe(trigger("History"));
    expect(onKeyDown).toHaveBeenCalledTimes(1);
  });

  it("keeps initially closed children unmounted and unmounts them again on close", () => {
    const mounted = vi.fn();
    const unmounted = vi.fn();
    const Content = () => {
      React.useEffect(() => { mounted(); return () => { unmounted(); }; }, []);
      return <input aria-label="Output editor" defaultValue="initial" />;
    };
    render(<Accordion type="multiple"><AccordionItem value="output">
      <AccordionTrigger>Output</AccordionTrigger>
      <AccordionContent><Content /></AccordionContent>
    </AccordionItem></Accordion>);
    expect(mounted).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.click(trigger("Output"));
    expect(mounted).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "edited" } });
    fireEvent.click(trigger("Output"));
    expect(unmounted).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.click(trigger("Output"));
    expect(mounted).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("textbox").getAttribute("value")).toBe("initial");
  });

  it("retains forceMount children and content state when closed", () => {
    const mounted = vi.fn();
    const Content = () => {
      React.useEffect(() => { mounted(); }, []);
      return <input aria-label="Persistent editor" defaultValue="initial" />;
    };
    const ref = React.createRef<HTMLDivElement>();
    render(<Accordion type="multiple"><AccordionItem value="output">
      <AccordionTrigger>Output</AccordionTrigger>
      <AccordionContent forceMount ref={ref}><Content /></AccordionContent>
    </AccordionItem></Accordion>);
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(ref.current?.getAttribute("data-state")).toBe("closed");
    const editor = screen.getByRole("textbox");
    fireEvent.change(editor, { target: { value: "edited" } });
    fireEvent.click(trigger("Output"));
    fireEvent.click(trigger("Output"));
    expect(ref.current?.getAttribute("data-state")).toBe("closed");
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("textbox")).toBe(editor);
    if (!(editor instanceof HTMLInputElement)) throw new Error("Expected editor input");
    expect(editor.value).toBe("edited");
  });

  it("retains native root/item asChild composition without inserting wrappers", () => {
    const rootRef = React.createRef<HTMLDivElement>();
    const itemRef = React.createRef<HTMLDivElement>();
    render(<Accordion type="multiple" asChild ref={rootRef} className="caller-root">
      <section aria-label="Sections">
        <AccordionItem value="output" asChild ref={itemRef} className="caller-item">
          <article><AccordionTrigger>Output</AccordionTrigger><AccordionContent>Output content</AccordionContent></article>
        </AccordionItem>
      </section>
    </Accordion>);
    const section = screen.getByRole("region", { name: "Sections" });
    expect(rootRef.current).toBe(section);
    expect(rootRef.current?.tagName).toBe("SECTION");
    expect(rootRef.current?.classList.contains("nv-accordion-root")).toBe(true);
    expect(itemRef.current).toBe(screen.getByRole("article"));
    expect(itemRef.current?.classList.contains("nv-accordion-item")).toBe(true);
    expect(section.firstElementChild).toBe(itemRef.current);
    fireEvent.click(trigger("Output"));
    expect(trigger("Output").getAttribute("aria-expanded")).toBe("true");
  });

  it("records native KUI anatomy and always-mounted content incompatibility", () => {
    const mounted = vi.fn();
    const Content = () => {
      React.useEffect(() => { mounted(); }, []);
      return <span>Native content</span>;
    };
    const { container } = render(<FoundationsAccordion items={[{ value: "output", slotTrigger: "Native output", slotContent: <Content /> }]} />);
    expect(container.querySelector("details")).not.toBeNull();
    expect(container.querySelector("summary")).not.toBeNull();
    expect(container.querySelector("h3 > button")).toBeNull();
    expect(container.querySelector("details")?.open).toBe(false);
    expect(mounted).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Native content").isConnected).toBe(true);
  });
});
