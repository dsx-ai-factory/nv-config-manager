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
import * as CheckboxPrimitive from "@radix-ui/react-checkbox";
import * as SwitchPrimitive from "@radix-ui/react-switch";
import { CheckboxInput } from "@nvidia/foundations-react-core/Checkbox";
import { SwitchInput } from "@nvidia/foundations-react-core/Switch";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

type Kind = "checkbox" | "switch";
type ToggleProps = Omit<React.ComponentProps<typeof Switch>, "onCheckedChange"> & {
  onCheckedChange?: (checked: boolean | "indeterminate") => void;
};

function control(kind: Kind, props: ToggleProps, baseline = false) {
  if (kind === "checkbox") {
    return baseline ? (
      <CheckboxPrimitive.Root {...props}><CheckboxPrimitive.Indicator /></CheckboxPrimitive.Root>
    ) : <Checkbox {...props} />;
  }
  return baseline ? (
    <SwitchPrimitive.Root {...props}><SwitchPrimitive.Thumb /></SwitchPrimitive.Root>
  ) : <Switch {...props} />;
}

beforeEach(() => {
  // jsdom has no layout; Radix observes its visible control to size a form proxy.
  vi.stubGlobal("ResizeObserver", class {
    observe() {}
    unobserve() {}
    disconnect() {}
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

for (const kind of ["checkbox", "switch"] as const) {
  describe(`Foundations ${kind} visual adapter`, () => {
    it("retains button refs, event targets, attributes, focus, and caller classes", () => {
      const ref = React.createRef<HTMLButtonElement>();
      const onClick = vi.fn();
      const onFocus = vi.fn();
      render(<>
        <span id="help">Changes the visible items.</span>
        {control(kind, {
          ref, id: "toggle", "aria-label": "Show items", "aria-describedby": "help",
          "aria-invalid": "true", className: "caller-class", tabIndex: 3,
          onFocus,
          onClick: (event) => onClick(event.currentTarget, event.target),
        })}
      </>);
      const toggle = screen.getByRole(kind, { name: "Show items" });
      expect(ref.current).toBe(toggle);
      expect(toggle).toBeInstanceOf(HTMLButtonElement);
      expect(toggle.getAttribute("type")).toBe("button");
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
      expect(toggle.getAttribute("aria-checked")).toBe("true");
    });

    it("retains one controlled update per activation and disabled/prevented clicks", () => {
      const onCheckedChange = vi.fn();
      const Harness = () => {
        const [checked, setChecked] = React.useState(false);
        return control(kind, {
          "aria-label": "Controlled", checked,
          onCheckedChange: (next) => { onCheckedChange(next); setChecked(next === true); },
        });
      };
      const { rerender } = render(<Harness />);
      const toggle = screen.getByRole(kind, { name: "Controlled" });
      fireEvent.click(toggle);
      expect(toggle.getAttribute("data-state")).toBe("checked");
      expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
      fireEvent.click(toggle);
      expect(onCheckedChange.mock.calls).toEqual([[true], [false]]);
      rerender(control(kind, { "aria-label": "Controlled", disabled: true, onCheckedChange }));
      fireEvent.click(screen.getByRole(kind));
      expect(onCheckedChange).toHaveBeenCalledTimes(2);
      rerender(control(kind, {
        "aria-label": "Controlled", onCheckedChange,
        onClick: (event) => event.preventDefault(),
      }));
      fireEvent.click(screen.getByRole(kind));
      expect(onCheckedChange).toHaveBeenCalledTimes(2);
    });

    it("retains external labels and form association, validation and submitted values", () => {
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
      const toggle = screen.getByRole(kind, { name: "Include inactive items" });
      const input = document.querySelector('input[name="include"]');
      if (!(input instanceof HTMLInputElement)) throw new Error("Expected form proxy");
      expect(input.form).toBe(form);
      expect(input.required).toBe(true);
      expect(toggle.getAttribute("aria-required")).toBe("true");
      expect(form.checkValidity()).toBe(false);
      expect(new FormData(form).has("include")).toBe(false);
      fireEvent.click(screen.getByText("Include inactive items"));
      expect(toggle.getAttribute("aria-checked")).toBe("true");
      expect(form.checkValidity()).toBe(true);
      expect(new FormData(form).getAll("include")).toEqual(["inactive"]);
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });

    it("toggles exactly once inside an existing wrapping label", () => {
      const onCheckedChange = vi.fn();
      render(<label>{control(kind, { onCheckedChange })}<span>Hide completed</span></label>);
      fireEvent.click(screen.getByText("Hide completed"));
      expect(screen.getByRole(kind).getAttribute("aria-checked")).toBe("true");
      expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
    });

    it("matches existing Radix form bubbling, callback counts, submission and reset", () => {
      const observations = [true, false].map((baseline) => {
        const changes: (boolean | "indeterminate")[] = [];
        const clicks: string[] = [];
        const submits: FormDataEntryValue[][] = [];
        const view = render(<form aria-label="Toggle form"
          onClick={(event) => { if (event.target instanceof HTMLElement) clicks.push(event.target.tagName); }}
          onSubmit={(event) => { event.preventDefault(); submits.push(new FormData(event.currentTarget).getAll("option")); }}
        >
          {control(kind, { "aria-label": "Option", name: "option", defaultChecked: true, onCheckedChange: (value) => changes.push(value) }, baseline)}
          <button type="submit">Save</button>
          <button type="reset">Reset</button>
        </form>);
        const toggle = screen.getByRole(kind, { name: "Option" });
        fireEvent.click(toggle);
        fireEvent.click(screen.getByRole("button", { name: "Save" }));
        fireEvent.click(screen.getByRole("button", { name: "Reset" }));
        const afterReset = toggle.getAttribute("aria-checked");
        fireEvent.click(screen.getByRole("button", { name: "Save" }));
        const result = { changes, clicks, submits, afterReset };
        view.unmount();
        return result;
      });
      expect(observations[1]).toEqual(observations[0]);
      expect(observations[1].clicks[0]).toBe("INPUT");
      expect(observations[1].submits).toHaveLength(2);
    });

    it("preserves existing asChild slot behavior and keyboard event cancellation", () => {
      const observations = [true, false].map((baseline) => {
        const onKeyDown = vi.fn();
        const onClick = vi.fn();
        const view = render(control(kind, {
          asChild: true, checked: true, "aria-label": "Slot", onKeyDown, onClick,
        }, baseline));
        const toggle = screen.getByRole(kind, { name: "Slot" });
        const enter = fireEvent.keyDown(toggle, { key: "Enter" });
        const space = fireEvent.keyDown(toggle, { key: " " });
        fireEvent.click(toggle);
        const result = { tag: toggle.tagName, enter, space, keys: onKeyDown.mock.calls.length, clicks: onClick.mock.calls.length };
        view.unmount();
        return result;
      });
      expect(observations[1]).toEqual(observations[0]);
      expect(observations[1].enter).toBe(kind !== "checkbox");
      expect(observations[1].space).toBe(true);
    });
  });
}

describe("Checkbox mixed state", () => {
  it("preserves uncontrolled and controlled indeterminate state and resolves once to checked", () => {
    const onCheckedChange = vi.fn();
    const { rerender } = render(<Checkbox aria-label="Select all" defaultChecked="indeterminate" onCheckedChange={onCheckedChange} />);
    const toggle = screen.getByRole("checkbox", { name: "Select all" });
    expect(toggle.getAttribute("aria-checked")).toBe("mixed");
    expect(toggle.getAttribute("data-state")).toBe("indeterminate");
    fireEvent.click(toggle);
    expect(onCheckedChange).toHaveBeenCalledExactlyOnceWith(true);
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    rerender(<Checkbox aria-label="Select all" checked="indeterminate" onCheckedChange={onCheckedChange} />);
    fireEvent.click(toggle);
    expect(onCheckedChange.mock.calls).toEqual([[true], [true]]);
    expect(toggle.getAttribute("aria-checked")).toBe("mixed");
  });

  it("does not submit a mixed value and still requires a fully checked option", () => {
    render(<form aria-label="Mixed form"><Checkbox name="selection" value="all" required defaultChecked="indeterminate" aria-label="Select all" /></form>);
    const form = screen.getByRole("form", { name: "Mixed form" });
    if (!(form instanceof HTMLFormElement)) throw new Error("Expected mixed form");
    expect(new FormData(form).has("selection")).toBe(false);
    expect(form.checkValidity()).toBe(false);
    fireEvent.click(screen.getByRole("checkbox"));
    expect(new FormData(form).get("selection")).toBe("all");
    expect(form.checkValidity()).toBe(true);
  });
});

it("records why native Foundations inputs cannot replace the public button-ref API", () => {
  const checkboxRef = React.createRef<HTMLInputElement>();
  const switchRef = React.createRef<HTMLInputElement>();
  render(<>
    <CheckboxInput aria-label="Native checkbox" ref={checkboxRef} />
    <SwitchInput aria-label="Native switch" ref={switchRef} />
    <Checkbox aria-label="Existing checkbox" />
    <Switch aria-label="Existing switch" />
  </>);
  expect(checkboxRef.current).toBeInstanceOf(HTMLInputElement);
  expect(switchRef.current).toBeInstanceOf(HTMLInputElement);
  expect(screen.getByRole("checkbox", { name: "Existing checkbox" })).toBeInstanceOf(HTMLButtonElement);
  expect(screen.getByRole("switch", { name: "Existing switch" })).toBeInstanceOf(HTMLButtonElement);
  expect(fireEvent.keyDown(screen.getByRole("checkbox", { name: "Native checkbox" }), { key: "Enter" })).toBe(true);
  expect(fireEvent.keyDown(screen.getByRole("checkbox", { name: "Existing checkbox" }), { key: "Enter" })).toBe(false);
});
