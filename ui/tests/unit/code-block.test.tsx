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

import { CodeBlock } from "@/components/ui/code-block";

const theme = vi.hoisted(() => ({ theme: "system", systemTheme: "light" }));
vi.mock("next-themes", () => ({ useTheme: () => theme }));

const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
const writeText = vi.fn<(text: string) => Promise<void>>();

beforeEach(() => {
  vi.useFakeTimers();
  theme.theme = "system";
  theme.systemTheme = "light";
  writeText.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
  else Reflect.deleteProperty(navigator, "clipboard");
});

function codeElement(container: HTMLElement) {
  const element = container.querySelector("pre > code");
  if (!(element instanceof HTMLElement)) throw new Error("Expected highlighted code");
  return element;
}

function sourceText(element: HTMLElement) {
  const source = element.cloneNode(true) as HTMLElement;
  source.querySelectorAll(".linenumber").forEach((number) => number.remove());
  return source.textContent;
}

describe("shared configuration CodeBlock", () => {
  it.each([
    { filename: "query.sql", code: "SELECT name FROM devices WHERE active = true;", language: undefined },
    { filename: "device.xml", code: '<device enabled="true">spine-01</device>', language: undefined },
    { filename: "settings.toml", code: '[device]\nhostname = "spine-01"\nmtu = 9216', language: undefined },
    { filename: "settings.ini", code: "[device]\nhostname=spine-01\nmtu=9216", language: undefined },
    { filename: "server.conf", code: "server {\n  listen 443;\n}", language: undefined },
    { filename: "device.yaml", code: "hostname: spine-01\nmtu: 9216", language: undefined },
    { filename: "device.json", code: '{"hostname": "spine-01", "mtu": 9216}', language: undefined },
    { filename: "changes.txt", code: "--- a/config\n+++ b/config\n- mtu: 1500\n+ mtu: 9216", language: "diff" },
  ])("renders real syntax tokens for $filename with explicit language $language", ({ filename, code, language }) => {
    const { container } = render(<CodeBlock code={code} filename={filename} language={language} />);
    const element = codeElement(container);
    expect(element.querySelectorAll(".token").length).toBeGreaterThan(0);
    expect(sourceText(element)).toBe(code);
    expect(container.querySelector(".nv-code-snippet-root")).not.toBeNull();
  });

  it("preserves indentation, blank lines and the trailing newline alongside numbered lines", () => {
    const code = "\tinterface eth0\n  mtu: 9216\n\n# trailing newline\n";
    const { container } = render(<CodeBlock code={code} filename="device.yaml" />);
    const element = codeElement(container);
    expect(sourceText(element)).toBe(code);
    const numbers = Array.from(element.querySelectorAll(".linenumber"), (number) => number.textContent?.trim());
    expect(numbers.slice(0, 4)).toEqual(["1", "2", "3", "4"]);
    expect(numbers.length).toBeGreaterThanOrEqual(4);
  });

  it("copies the complete raw source without line numbers and restores visible feedback after two seconds", async () => {
    const code = "hostname: spine-01\n\tinterfaces:\n  - eth0\n\n";
    render(<CodeBlock code={code} filename="device.yaml" />);
    const copy = screen.getByRole("button", { name: "Copy configuration" });
    expect(copy.textContent).toContain("Copy");
    await act(async () => { fireEvent.click(copy); });
    expect(writeText).toHaveBeenCalledExactlyOnceWith(code);
    expect(screen.getByRole("button", { name: "Copied configuration" }).textContent).toContain("Copied");
    act(() => vi.advanceTimersByTime(1999));
    expect(screen.getByRole("button", { name: "Copied configuration" })).toBe(copy);
    act(() => vi.advanceTimersByTime(1));
    expect(screen.getByRole("button", { name: "Copy configuration" })).toBe(copy);
    expect(copy.textContent).toContain("Copy");
    expect(copy.textContent).not.toContain("Copied");
  });

  it("does not claim the source was copied when the clipboard rejects the write", async () => {
    writeText.mockRejectedValueOnce(new Error("Clipboard unavailable"));
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    render(<CodeBlock code="hostname: spine-01" filename="device.yaml" />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy configuration" })); });
    expect(writeText).toHaveBeenCalledExactlyOnceWith("hostname: spine-01");
    expect(screen.queryByRole("button", { name: "Copied configuration" })).toBeNull();
    expect(screen.getByRole("button", { name: "Copy configuration" }).textContent).toContain("Copy");
    expect(logged).toHaveBeenCalledTimes(1);
  });

  it("uses the resolved system theme for actual token colors and honors an explicit theme", () => {
    const code = "SELECT name FROM devices;";
    const { container, rerender } = render(<CodeBlock code={code} filename="query.sql" />);
    const tokenColor = () => {
      const token = Array.from(codeElement(container).querySelectorAll<HTMLElement>(".token"))
        .find((element) => element.textContent === "SELECT");
      if (!token) throw new Error("Expected SQL keyword token");
      expect(token.textContent).toBe("SELECT");
      expect(token.style.color).not.toBe("");
      return token.style.color;
    };
    const light = tokenColor();
    theme.systemTheme = "dark";
    rerender(<CodeBlock code={code} filename="query.sql" />);
    const dark = tokenColor();
    expect(dark).not.toBe(light);
    theme.theme = "light";
    rerender(<CodeBlock code={code} filename="query.sql" />);
    expect(tokenColor()).toBe(light);
    theme.theme = "dark";
    theme.systemTheme = "light";
    rerender(<CodeBlock code={code} filename="query.sql" />);
    expect(tokenColor()).toBe(dark);
  });
});
