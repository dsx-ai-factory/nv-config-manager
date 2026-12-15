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
import { afterEach, describe, expect, it, vi } from "vitest";

import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

afterEach(cleanup);

describe("Foundations native Input contracts", () => {
  it("keeps native constraints, metadata, form ownership and error state on the input", () => {
    const ref = React.createRef<HTMLInputElement>();
    render(<>
      <form id="settings" />
      <Input ref={ref} aria-label="Hostname" id="hostname" name="hostname" form="settings"
        type="text" defaultValue="leaf-01" autoComplete="off" pattern="[a-z0-9-]+"
        minLength={3} maxLength={30} size={12} required spellCheck={false}
        aria-invalid="true" aria-describedby="hostname-help" data-field="hostname"
        className="w-48" />
    </>);
    const input = screen.getByRole("textbox", { name: "Hostname" }) as HTMLInputElement;
    expect(ref.current).toBe(input);
    expect(input.id).toBe("hostname");
    expect(input.size).toBe(12);
    expect(input.minLength).toBe(3);
    expect(input.maxLength).toBe(30);
    expect(input.pattern).toBe("[a-z0-9-]+");
    expect(input.required).toBe(true);
    expect(input.getAttribute("autocomplete")).toBe("off");
    expect(input.getAttribute("spellcheck")).toBe("false");
    expect(input.getAttribute("data-status")).toBe("error");
    expect(input.getAttribute("data-field")).toBe("hostname");
    expect(input.getAttribute("aria-describedby")).toBe("hostname-help");
    expect(new FormData(input.form!).get("hostname")).toBe("leaf-01");
    expect(input.parentElement?.classList.contains("w-48")).toBe(true);
    expect(input.parentElement?.hasAttribute("name")).toBe(false);
    expect(input.parentElement?.hasAttribute("aria-label")).toBe(false);
  });

  it("keeps keyboard, paste, composition, invalid and click event targets native", () => {
    const calls: Array<[string, EventTarget]> = [];
    render(<Input aria-label="Query" onKeyDown={(event) => calls.push(["key", event.currentTarget])}
      onPaste={(event) => calls.push(["paste", event.currentTarget])}
      onCompositionEnd={(event) => calls.push(["composition", event.currentTarget])}
      onInvalid={(event) => { event.preventDefault(); calls.push(["invalid", event.currentTarget]); }}
      onClick={(event) => calls.push(["click", event.currentTarget])} />);
    const input = screen.getByRole("textbox", { name: "Query" });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.paste(input);
    fireEvent.compositionEnd(input, { data: "文字" });
    fireEvent.invalid(input);
    fireEvent.click(input);
    expect(calls).toEqual(["key", "paste", "composition", "invalid", "click"].map((name) => [name, input]));
  });

  it("preserves readonly/disabled form submission and never activates file inputs twice", () => {
    const fileClick = vi.fn();
    const { container } = render(<form>
      <Input name="readonly" aria-label="Readonly" readOnly defaultValue="retained" />
      <Input name="disabled" aria-label="Disabled" disabled defaultValue="omitted" />
      <Input name="upload" aria-label="Upload" type="file" accept=".txt" multiple onClick={fileClick} />
    </form>);
    const readonly = screen.getByRole("textbox", { name: "Readonly" }) as HTMLInputElement;
    const disabled = screen.getByRole("textbox", { name: "Disabled" }) as HTMLInputElement;
    const file = screen.getByLabelText("Upload") as HTMLInputElement;
    act(() => readonly.focus());
    expect(document.activeElement).toBe(readonly);
    act(() => disabled.focus());
    expect(document.activeElement).toBe(readonly);
    const data = new FormData(container.querySelector("form")!);
    expect(data.get("readonly")).toBe("retained");
    expect(data.has("disabled")).toBe(false);
    expect(file.multiple).toBe(true);
    expect(file.accept).toBe(".txt");
    fireEvent.click(file);
    expect(fileClick).toHaveBeenCalledTimes(1);
    fireEvent.click(file.parentElement!);
    expect(fileClick).toHaveBeenCalledTimes(1);
  });
});

describe("Foundations Textarea adapter", () => {
  it("preserves native attributes, caller classes/style and refs on the actual textarea", () => {
    const ref = React.createRef<HTMLTextAreaElement>();
    const { container } = render(<form id="notes-form">
      <label htmlFor="notes">Notes</label><span id="notes-help">Describe the change.</span>
      <Textarea ref={ref} id="notes" name="notes" defaultValue={"First line\nSecond line"}
        rows={5} cols={40} minLength={2} maxLength={500} wrap="hard" autoComplete="off"
        aria-describedby="notes-help" aria-invalid="true" required data-field="notes"
        className="h-40 resize-none font-mono" style={{ width: "320px" }} />
    </form>);
    const textarea = screen.getByLabelText("Notes") as HTMLTextAreaElement;
    expect(ref.current).toBe(textarea);
    expect(textarea.tagName).toBe("TEXTAREA");
    expect(textarea.rows).toBe(5);
    expect(textarea.cols).toBe(40);
    expect(textarea.minLength).toBe(2);
    expect(textarea.maxLength).toBe(500);
    expect(textarea.wrap).toBe("hard");
    expect(textarea.required).toBe(true);
    expect(textarea.getAttribute("autocomplete")).toBe("off");
    expect(textarea.getAttribute("aria-describedby")).toBe("notes-help");
    expect(textarea.getAttribute("aria-invalid")).toBe("true");
    expect(textarea.getAttribute("data-status")).toBe("error");
    expect(textarea.getAttribute("data-field")).toBe("notes");
    expect(textarea.classList.contains("nv-text-area-element")).toBe(true);
    expect(textarea.classList.contains("h-40")).toBe(true);
    expect(textarea.classList.contains("resize-none")).toBe(true);
    expect(textarea.style.width).toBe("320px");
    expect(textarea.parentElement?.classList.contains("nv-text-area-root")).toBe(true);
    expect(textarea.parentElement?.hasAttribute("id")).toBe(false);
    expect(textarea.parentElement?.hasAttribute("name")).toBe(false);
    expect(new FormData(container.querySelector("form")!).get("notes")).toBe("First line\nSecond line");
  });

  it("keeps controlled numeric zero, multiline edits, clearing and event targets", () => {
    const change = vi.fn();
    const focus = vi.fn();
    const blur = vi.fn();
    const key = vi.fn();
    const ref = React.createRef<HTMLTextAreaElement>();
    function Harness() {
      const [value, setValue] = React.useState<string | number>(0);
      return <Textarea aria-label="Configuration" ref={ref} value={value}
        onChange={(event) => { change(event.currentTarget, event.currentTarget.value); setValue(event.currentTarget.value); }}
        onFocus={(event) => focus(event.currentTarget)} onBlur={(event) => blur(event.currentTarget)}
        onKeyDown={(event) => key(event.currentTarget, event.key)} />;
    }
    render(<Harness />);
    const textarea = screen.getByRole("textbox", { name: "Configuration" }) as HTMLTextAreaElement;
    expect(textarea.value).toBe("0");
    act(() => ref.current?.focus());
    expect(document.activeElement).toBe(textarea);
    expect(focus).toHaveBeenCalledExactlyOnceWith(textarea);
    fireEvent.change(textarea, { target: { value: "hostname leaf\ninterface eth0" } });
    expect(change).toHaveBeenLastCalledWith(textarea, "hostname leaf\ninterface eth0");
    expect(textarea.value).toBe("hostname leaf\ninterface eth0");
    fireEvent.keyDown(textarea, { key: "Enter" });
    expect(key).toHaveBeenCalledExactlyOnceWith(textarea, "Enter");
    fireEvent.change(textarea, { target: { value: "" } });
    expect(change).toHaveBeenLastCalledWith(textarea, "");
    expect(change).toHaveBeenCalledTimes(2);
    expect(textarea.value).toBe("");
    fireEvent.blur(textarea);
    expect(blur).toHaveBeenCalledExactlyOnceWith(textarea);
  });

  it("retains uncontrolled edits, native reset and readonly/disabled form semantics", () => {
    const { container, rerender } = render(<form>
      <Textarea aria-label="Editable" name="notes" defaultValue="initial" />
      <Textarea aria-label="Readonly" name="readonly" readOnly defaultValue="retained" />
      <Textarea aria-label="Disabled" name="disabled" disabled defaultValue="omitted" />
    </form>);
    const textarea = screen.getByRole("textbox", { name: "Editable" }) as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "edited" } });
    rerender(<form>
      <Textarea aria-label="Editable" name="notes" defaultValue="initial" />
      <Textarea aria-label="Readonly" name="readonly" readOnly defaultValue="retained" />
      <Textarea aria-label="Disabled" name="disabled" disabled defaultValue="omitted" />
    </form>);
    expect(textarea.value).toBe("edited");
    const form = container.querySelector("form")!;
    const data = new FormData(form);
    expect(data.get("notes")).toBe("edited");
    expect(data.get("readonly")).toBe("retained");
    expect(data.has("disabled")).toBe(false);
    const readonly = screen.getByRole("textbox", { name: "Readonly" }) as HTMLTextAreaElement;
    const disabled = screen.getByRole("textbox", { name: "Disabled" }) as HTMLTextAreaElement;
    expect(readonly.readOnly).toBe(true);
    expect(disabled.disabled).toBe(true);
    act(() => readonly.focus());
    act(() => disabled.focus());
    expect(document.activeElement).toBe(readonly);
    act(() => form.reset());
    expect(textarea.value).toBe("initial");
  });

  it("preserves native default rows and manual resizing without adding actions or announcements", () => {
    render(<Textarea aria-label="Optional description" aria-required="true" />);
    const textarea = screen.getByRole("textbox", { name: "Optional description" }) as HTMLTextAreaElement;
    expect(textarea.rows).toBe(2);
    expect(textarea.required).toBe(false);
    expect(textarea.getAttribute("aria-required")).toBe("true");
    expect(textarea.classList.contains("nv-text-area-element--resizeable-manual")).toBe(true);
    expect(textarea.classList.contains("nv-text-area-element--resizeable-auto")).toBe(false);
    expect(textarea.style.height).toBe("");
    fireEvent.input(textarea, { target: { value: "line 1\nline 2\nline 3\nline 4" } });
    expect(textarea.style.height).toBe("");
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });
});
