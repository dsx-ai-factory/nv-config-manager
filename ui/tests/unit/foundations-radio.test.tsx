// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import * as React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("preserves required/orientation ARIA and caller overrides through composition", () => {
  const { rerender } = render(
    <RadioGroup required orientation="horizontal" aria-label="Mode">
      <RadioGroupItem value="host" aria-label="Host" />
    </RadioGroup>
  );
  const root = screen.getByRole("radiogroup", { name: "Mode" });
  expect(root.getAttribute("aria-required")).toBe("true");
  expect(root.getAttribute("aria-orientation")).toBe("horizontal");
  rerender(
    <RadioGroup
      required
      orientation="horizontal"
      aria-required="false"
      aria-orientation="vertical"
      aria-label="Mode"
    >
      <RadioGroupItem value="host" aria-label="Host" />
    </RadioGroup>
  );
  expect(root.getAttribute("aria-required")).toBe("false");
  expect(root.getAttribute("aria-orientation")).toBe("vertical");
});

it("preserves the nameless controlled mode group, button refs and one change callback", () => {
  const root = React.createRef<HTMLDivElement>();
  const item = React.createRef<HTMLButtonElement>();
  const changed = vi.fn();
  function Harness() {
    const [mode, setMode] = React.useState("host");
    return (
      <form aria-label="Modes">
        <RadioGroup
          ref={root}
          value={mode}
          onValueChange={(value) => {
            changed(value);
            setMode(value);
          }}
          className="flex flex-row gap-6"
        >
          <label><RadioGroupItem value="host" ref={item} />Host</label>
          <label><RadioGroupItem value="interface" />Interface</label>
        </RadioGroup>
      </form>
    );
  }
  render(<Harness />);
  const host = screen.getByRole("radio", { name: "Host" });
  const port = screen.getByRole("radio", { name: "Interface" });
  expect(item.current).toBe(host);
  expect(host.tagName).toBe("BUTTON");
  expect(root.current).toBe(screen.getByRole("radiogroup"));
  expect(root.current?.classList.contains("nv-radio-group-root")).toBe(true);
  expect(host.classList.contains("nv-radio-group-input")).toBe(true);
  expect(host.getAttribute("aria-checked")).toBe("true");
  expect([...new FormData(screen.getByRole("form", { name: "Modes" }) as HTMLFormElement).entries()]).toEqual([]);
  fireEvent.click(port);
  expect(changed).toHaveBeenCalledExactlyOnceWith("interface");
  expect(port.getAttribute("aria-checked")).toBe("true");
  expect(host.getAttribute("aria-checked")).toBe("false");
});

it("keeps uncontrolled values, group disabled inheritance and Enter suppression", () => {
  const changed = vi.fn();
  const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
  const { rerender } = render(
    <form aria-label="Uncontrolled modes" onSubmit={submit}>
      <RadioGroup name="mode" defaultValue="host" onValueChange={changed}>
        <RadioGroupItem value="host" aria-label="Host" />
        <RadioGroupItem value="interface" aria-label="Interface" />
      </RadioGroup>
    </form>
  );
  const host = screen.getByRole("radio", { name: "Host" });
  fireEvent.click(screen.getByRole("radio", { name: "Interface" }));
  expect(changed).toHaveBeenCalledExactlyOnceWith("interface");
  const form = screen.getByRole("form", { name: "Uncontrolled modes" }) as HTMLFormElement;
  expect(new FormData(form).get("mode")).toBe("interface");
  changed.mockClear();

  fireEvent.keyDown(host, { key: "Enter", code: "Enter" });
  expect(changed).not.toHaveBeenCalled();
  expect(submit).not.toHaveBeenCalled();
  rerender(
    <RadioGroup disabled defaultValue="host" onValueChange={changed}>
      <RadioGroupItem value="host" aria-label="Host" />
      <RadioGroupItem value="interface" aria-label="Interface" disabled={false} />
    </RadioGroup>
  );
  const port = screen.getByRole("radio", { name: "Interface" }) as HTMLButtonElement;
  expect(port.disabled).toBe(true);
  fireEvent.click(port);
  expect(changed).not.toHaveBeenCalled();
});
