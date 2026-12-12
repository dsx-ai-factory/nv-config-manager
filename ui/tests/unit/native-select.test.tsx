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
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { NativeSelect } from "@/components/ui/native-select";

const items = [
  { value: "alpha", children: "Alpha" },
  { value: "azure", children: "Azure" },
  { value: "beta", children: "Beta", disabled: true },
  { value: "gamma", children: "Gamma" },
];
const originalScrollIntoView = Object.getOwnPropertyDescriptor(
  Element.prototype,
  "scrollIntoView",
);

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  Object.defineProperty(Element.prototype, "scrollIntoView", {
    configurable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (originalScrollIntoView)
    Object.defineProperty(
      Element.prototype,
      "scrollIntoView",
      originalScrollIntoView,
    );
  else Reflect.deleteProperty(Element.prototype, "scrollIntoView");
});

it.each([false, true])(
  "keeps closed typeahead and repeated-letter cycling for controlled=%s",
  (controlled) => {
    const changed = vi.fn();
    const submitted = vi.fn((event: React.FormEvent) => event.preventDefault());
    function Harness() {
      const [value, setValue] = React.useState("alpha");
      return (
        <form onSubmit={submitted}>
          <NativeSelect
            aria-label="Choice"
            items={items}
            {...(controlled ? { value } : { defaultValue: "alpha" })}
            onValueChange={(next) => {
              changed(next);
              setValue(next);
            }}
          />
        </form>
      );
    }
    render(<Harness />);
    const trigger = screen.getByRole("combobox", { name: "Choice" });
    const now = vi.spyOn(Date, "now").mockReturnValue(10000);
    fireEvent.keyDown(trigger, { key: "a" });
    expect(trigger.textContent).toBe("Azure");
    fireEvent.keyDown(trigger, { key: "a" });
    expect(trigger.textContent).toBe("Alpha");
    now.mockReturnValue(11001);
    fireEvent.keyDown(trigger, { key: "b" });
    expect(trigger.textContent).toBe("Alpha");
    now.mockReturnValue(12002);
    fireEvent.keyDown(trigger, { key: "g" });
    expect(trigger.textContent).toBe("Gamma");
    expect(changed.mock.calls).toEqual([["azure"], ["alpha"], ["gamma"]]);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(submitted).not.toHaveBeenCalled();
  },
);

it("honors caller cancellation, modifier shortcuts and IME composition", () => {
  const changed = vi.fn();
  const { rerender } = render(
    <NativeSelect
      aria-label="Choice"
      items={items}
      defaultValue="alpha"
      onValueChange={changed}
      onKeyDown={(event) => event.preventDefault()}
    />,
  );
  fireEvent.keyDown(screen.getByRole("combobox"), { key: "g" });
  expect(changed).not.toHaveBeenCalled();
  rerender(
    <NativeSelect
      aria-label="Choice"
      items={items}
      defaultValue="alpha"
      onValueChange={changed}
    />,
  );
  for (const modifiers of [
    { ctrlKey: true },
    { altKey: true },
    { metaKey: true },
    { isComposing: true },
    { keyCode: 229 },
  ]) {
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "g", ...modifiers });
  }
  expect(changed).not.toHaveBeenCalled();
});

it.each(["disabled", "readOnly"] as const)(
  "closes an open %s select and stays closed after unlocking",
  async (lock) => {
    const changed = vi.fn();
    const select = (locked: boolean) => (
      <NativeSelect
        aria-label="Choice"
        items={items}
        defaultValue="alpha"
        onValueChange={changed}
        {...{ [lock]: locked }}
      />
    );
    const { rerender } = render(select(false));
    const trigger = screen.getByRole("combobox", { name: "Choice" });
    fireEvent.click(trigger);
    await waitFor(() =>
      expect(trigger.getAttribute("aria-expanded")).toBe("true"),
    );
    rerender(select(true));
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.keyDown(trigger, { key: "g" });
    expect(changed).not.toHaveBeenCalled();
    rerender(select(false));
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(trigger);
    await waitFor(() =>
      expect(trigger.getAttribute("aria-expanded")).toBe("true"),
    );
  },
);

it("closes on Escape from the trigger and keeps focus on it", async () => {
  const opened = vi.fn();
  render(<NativeSelect aria-label="Choice" items={items} onOpenChange={opened} />);
  const trigger = screen.getByRole("combobox", { name: "Choice" });
  trigger.focus();
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  await waitFor(() =>
    expect(trigger.getAttribute("aria-expanded")).toBe("true"),
  );
  fireEvent.keyDown(trigger, { key: "Escape" });
  await waitFor(() =>
    expect(trigger.getAttribute("aria-expanded")).toBe("false"),
  );
  expect(opened).toHaveBeenLastCalledWith(false);
  expect(document.activeElement).toBe(trigger);
});

it("keeps the picker open on trigger Escape when hideOnEscape is false", () => {
  const changed = vi.fn();
  render(<NativeSelect aria-label="Choice" items={items} hideOnEscape={false} onOpenChange={changed} />);
  const trigger = screen.getByRole("combobox", { name: "Choice" });
  fireEvent.click(trigger);
  trigger.focus();
  fireEvent.keyDown(trigger, { key: "Escape" });
  expect(trigger.getAttribute("aria-expanded")).toBe("true");
  expect(changed.mock.calls).toEqual([[true]]);
});

it("updates the supplied content ref when hydration moves the content to a portal", async () => {
  const contentRef = React.createRef<HTMLDivElement>();
  const sample = <NativeSelect portal aria-label="Choice" items={items} attributes={{ SelectContent: { ref: contentRef, "data-testid": "portal-choice" } }} />;
  const container = document.createElement("div");
  document.body.appendChild(container);
  const logged = vi.spyOn(console, "error").mockImplementation(() => {});
  container.innerHTML = renderToString(sample);
  logged.mockRestore();
  const inline = container.querySelector('[data-testid="portal-choice"]');
  let root: ReturnType<typeof hydrateRoot>;
  await act(async () => { root = hydrateRoot(container, sample); });
  try {
    expect(contentRef.current).not.toBe(inline);
    expect(contentRef.current?.isConnected).toBe(true);
    expect(contentRef.current).toBe(screen.getByTestId("portal-choice"));
    expect(container.contains(contentRef.current)).toBe(false);
  } finally {
    act(() => root.unmount());
    container.remove();
  }
  expect(contentRef.current).toBeNull();
});
