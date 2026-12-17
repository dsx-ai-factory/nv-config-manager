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

import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

type Kind = "checkbox" | "switch";
type ToggleProps = React.ComponentProps<typeof Switch>;

function control(kind: Kind, props: ToggleProps) {
  return kind === "checkbox" ? (
    <Checkbox {...props} onCheckedChange={(checked) => props.onCheckedChange?.(checked === true)} />
  ) : <Switch {...props} />;
}

function input(kind: Kind, name?: string) {
  const element = screen.getByRole(kind, name ? { name } : undefined);
  if (!(element instanceof HTMLInputElement)) throw new Error("Expected native input");
  return element;
}

afterEach(cleanup);

for (const kind of ["checkbox", "switch"] as const) {
  describe(`Foundations native ${kind}`, () => {
    it("forwards native refs, events, accessibility attributes and caller classes", () => {
      const ref = React.createRef<HTMLInputElement>();
      const onClick = vi.fn();
      const onFocus = vi.fn();
      render(<>
        <span id="help">Changes the visible items.</span>
        {control(kind, {
          ref, id: "toggle", "aria-label": "Show items", "aria-describedby": "help",
          "aria-invalid": "true", className: "caller-class", tabIndex: 3,
          onFocus, onClick: (event) => onClick(event.currentTarget, event.target),
        })}
      </>);
      const toggle = input(kind, "Show items");
      expect(ref.current).toBe(toggle);
      expect(toggle.type).toBe("checkbox");
      expect(toggle.getAttribute("aria-describedby")).toBe("help");
      expect(toggle.getAttribute("aria-invalid")).toBe("true");
      expect(toggle.tabIndex).toBe(3);
      expect(toggle.classList.contains(`nv-${kind}-input`)).toBe(true);
      expect(toggle.classList.contains("caller-class")).toBe(true);
      act(() => ref.current?.focus());
      expect(document.activeElement).toBe(toggle);
      expect(onFocus).toHaveBeenCalledTimes(1);
      fireEvent.click(toggle);
      expect(onClick).toHaveBeenCalledExactlyOnceWith(toggle, toggle);
      expect(toggle.checked).toBe(true);
    });

    it("emits one native change and checked callback for each controlled activation", () => {
      const onCheckedChange = vi.fn();
      const onChange = vi.fn();
      const Harness = () => {
        const [checked, setChecked] = React.useState(false);
        return control(kind, {
          "aria-label": "Controlled", checked,
          onChange: (event) => onChange(event.currentTarget, event.currentTarget.checked),
          onCheckedChange: (next) => { onCheckedChange(next); setChecked(next); },
        });
      };
      render(<Harness />);
      const toggle = input(kind, "Controlled");
      fireEvent.click(toggle);
      expect(toggle.checked).toBe(true);
      expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
      expect(onChange).toHaveBeenCalledExactlyOnceWith(toggle, true);
      fireEvent.click(toggle);
      expect(toggle.checked).toBe(false);
      expect(onCheckedChange.mock.calls).toEqual([[true], [false]]);
      expect(onChange.mock.calls).toEqual([[toggle, true], [toggle, false]]);
    });

    it("supports external labels, native validation and externally associated forms", () => {
      const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
      render(<>
        <form id="settings" aria-label="Settings" onSubmit={onSubmit}>
          <button type="submit">Save</button>
        </form>
        <Label htmlFor="setting">Include inactive items</Label>
        {control(kind, { id: "setting", form: "settings", name: "include", value: "inactive", required: true })}
      </>);
      const form = screen.getByRole("form", { name: "Settings" });
      if (!(form instanceof HTMLFormElement)) throw new Error("Expected settings form");
      const toggle = input(kind, "Include inactive items");
      expect(toggle.form).toBe(form);
      expect(toggle.required).toBe(true);
      expect(form.checkValidity()).toBe(false);
      expect(new FormData(form).has("include")).toBe(false);
      fireEvent.click(screen.getByText("Include inactive items"));
      expect(toggle.checked).toBe(true);
      expect(form.checkValidity()).toBe(true);
      expect(new FormData(form).getAll("include")).toEqual(["inactive"]);
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });

    it("toggles once from a wrapping label and leaves disabled controls untouched", () => {
      const onCheckedChange = vi.fn();
      const { rerender } = render(<label>{control(kind, { onCheckedChange })}<span>Hide completed</span></label>);
      fireEvent.click(screen.getByText("Hide completed"));
      expect(input(kind).checked).toBe(true);
      expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
      rerender(<label>{control(kind, { disabled: true, onCheckedChange })}<span>Hide completed</span></label>);
      fireEvent.click(screen.getByText("Hide completed"));
      expect(input(kind).disabled).toBe(true);
      expect(onCheckedChange).toHaveBeenCalledTimes(1);
    });

    it("bubbles input events and restores the native default on form reset", () => {
      const onChange = vi.fn();
      const onCheckedChange = vi.fn();
      render(<form aria-label="Toggle form" onChange={(event) => onChange(event.target)}>
        {control(kind, { "aria-label": "Option", name: "option", defaultChecked: true, onCheckedChange })}
        <button type="reset">Reset</button>
      </form>);
      const toggle = input(kind, "Option");
      const form = toggle.form!;
      fireEvent.click(toggle);
      expect(toggle.checked).toBe(false);
      expect(onChange).toHaveBeenCalledExactlyOnceWith(toggle);
      expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(false);
      expect(new FormData(form).has("option")).toBe(false);
      fireEvent.click(screen.getByRole("button", { name: "Reset" }));
      expect(toggle.checked).toBe(true);
      expect(new FormData(form).getAll("option")).toEqual(["on"]);
      expect(onCheckedChange).toHaveBeenCalledTimes(1);
    });

    it("does not require optional controls to be checked for form submission", () => {
      render(<form>{control(kind, { "aria-label": "Optional" })}</form>);
      const toggle = input(kind);
      expect(toggle.required).toBe(false);
      expect(toggle.form!.checkValidity()).toBe(true);
    });

    it("cancels Enter submission while preserving caller handlers and Space activation", () => {
      const onKeyDown = vi.fn();
      const onCheckedChange = vi.fn();
      render(control(kind, { "aria-label": "Option", onKeyDown, onCheckedChange }));
      const toggle = input(kind);
      expect(fireEvent.keyDown(toggle, { key: "Enter" })).toBe(false);
      expect(fireEvent.keyDown(toggle, { key: " " })).toBe(true);
      expect(onKeyDown).toHaveBeenCalledTimes(2);
      if (kind === "switch") {
        expect(toggle.checked).toBe(true);
        expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
      } else {
        expect(onCheckedChange).not.toHaveBeenCalled();
      }
      // jsdom does not synthesize the browser's click for Space.
      fireEvent.click(toggle);
      expect(onCheckedChange.mock.calls).toEqual(kind === "switch" ? [[true], [false]] : [[true]]);
    });
  });
}

describe("Switch Enter activation", () => {
  it("toggles through native events without submitting its surrounding form", () => {
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const onChange = vi.fn();
    const onCheckedChange = vi.fn();
    render(<form onSubmit={onSubmit}>
      <Switch aria-label="Show inactive" onChange={onChange} onCheckedChange={onCheckedChange} />
      <button type="submit">Save</button>
    </form>);
    const toggle = input("switch");
    expect(fireEvent.keyDown(toggle, { key: "Enter" })).toBe(false);
    expect(toggle.checked).toBe(true);
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it.each(["prevented", "disabled", "readOnly"] as const)("does not toggle when Enter is %s", (mode) => {
    const onCheckedChange = vi.fn();
    render(<Switch
      aria-label="Show inactive"
      disabled={mode === "disabled"}
      readOnly={mode === "readOnly"}
      onKeyDown={mode === "prevented" ? (event) => event.preventDefault() : undefined}
      onCheckedChange={onCheckedChange}
    />);
    const toggle = input("switch");
    fireEvent.keyDown(toggle, { key: "Enter" });
    expect(toggle.checked).toBe(false);
    expect(onCheckedChange).not.toHaveBeenCalled();
  });
});

describe("Checkbox mixed state", () => {
  it("exposes native indeterminate state and resolves an uncontrolled value to checked", () => {
    const onCheckedChange = vi.fn();
    render(<Checkbox aria-label="Select all" defaultChecked="indeterminate" onCheckedChange={onCheckedChange} />);
    const toggle = input("checkbox", "Select all");
    expect(toggle.indeterminate).toBe(true);
    expect(toggle.checked).toBe(false);
    fireEvent.click(toggle);
    expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
    expect(toggle.indeterminate).toBe(false);
    expect(toggle.checked).toBe(true);
  });

  it("updates controlled native indeterminate state when the parent changes selection", () => {
    const Harness = () => {
      const [checked, setChecked] = React.useState<boolean | "indeterminate">("indeterminate");
      return <Checkbox aria-label="Select all" checked={checked} onCheckedChange={setChecked} />;
    };
    render(<Harness />);
    const toggle = input("checkbox");
    expect(toggle.indeterminate).toBe(true);
    fireEvent.click(toggle);
    expect(toggle.indeterminate).toBe(false);
    expect(toggle.checked).toBe(true);
  });

  it("does not submit a mixed value and requires a fully checked option only when requested", () => {
    render(<form aria-label="Mixed form"><Checkbox name="selection" value="all" required defaultChecked="indeterminate" aria-label="Select all" /></form>);
    const toggle = input("checkbox");
    const form = toggle.form!;
    expect(new FormData(form).has("selection")).toBe(false);
    expect(form.checkValidity()).toBe(false);
    fireEvent.click(toggle);
    expect(new FormData(form).get("selection")).toBe("all");
    expect(form.checkValidity()).toBe(true);
  });
});
