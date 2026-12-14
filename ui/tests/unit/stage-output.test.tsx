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
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { StageOutput } from "@/components/stage-details/stage-output";
import type { WorkflowStage } from "@/types/data-table.types";

const theme = vi.hoisted(() => ({ theme: "system", systemTheme: "light" }));
vi.mock("next-themes", () => ({ useTheme: () => theme }));

const originalClipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
const writeText = vi.fn<(text: string) => Promise<void>>();
const rawDiff = "--- intended\n+++ live\n@@ -1 +1 @@\n-  mtu: 1500\n+  mtu: 9216\n";

function stage(output: unknown, overrides: Partial<WorkflowStage> = {}): WorkflowStage {
  return {
    name: "configuration_diff",
    description: "Compare intended and live configuration",
    requires_approval: false,
    state: "COMPLETE",
    output,
    depends_on: [],
    approvers: [],
    rejecters: [],
    approval_threshold: 0,
    state_history: [],
    retryable: false,
    retry_count: 0,
    traceback: null,
    execution_time: 1,
    ...overrides,
  };
}

function codeSource(code: Element) {
  const clone = code.cloneNode(true) as Element;
  clone.querySelectorAll(".linenumber").forEach((number) => number.remove());
  return clone.textContent;
}

function tokenColor(container: Element, text: string) {
  const token = Array.from(container.querySelectorAll<HTMLElement>(".token"))
    .find((element) => element.textContent?.trim() === text && element.style.color !== "");
  if (!token) throw new Error(`Expected a colored syntax token for ${text}`);
  return token.style.color;
}

beforeEach(() => {
  vi.useFakeTimers();
  theme.theme = "system";
  theme.systemTheme = "light";
  writeText.mockReset().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
});

afterEach(() => {
  cleanup();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  if (originalClipboard) Object.defineProperty(navigator, "clipboard", originalClipboard);
  else Reflect.deleteProperty(navigator, "clipboard");
});

describe("workflow stage output", () => {
  it.each(["LF", "CRLF"] as const)("highlights the matching untagged diff and copies its exact structured %s source", async (lineEnding) => {
    const diff = lineEnding === "CRLF" ? rawDiff.replaceAll("\n", "\r\n") : rawDiff;
    const display = `### Configuration Diff\n\n\`\`\`\n${diff}\`\`\`\n\nOther output:\n\n\`\`\`\nshow interfaces\n\`\`\`\n`;
    const { container, rerender } = render(<StageOutput stage={stage({ display, diff })} />);
    const blocks = container.querySelectorAll("pre > code");
    expect(blocks).toHaveLength(2);
    expect(codeSource(blocks[0])?.replaceAll("\r\n", "\n")).toBe(rawDiff);
    const inserted = tokenColor(blocks[0], "mtu: 9216");
    const deleted = tokenColor(blocks[0], "mtu: 1500");
    expect(inserted).not.toBe(deleted);
    expect(tokenColor(blocks[0], "+")).toBe(inserted);
    expect(tokenColor(blocks[0], "-")).toBe(deleted);
    expect(codeSource(blocks[1])).toBe("show interfaces\n");
    expect(blocks[1].querySelectorAll(".token")).toHaveLength(0);
    const copyButtons = screen.getAllByRole("button", { name: "Copy configuration" });
    await act(async () => { fireEvent.click(copyButtons[0]); });
    await act(async () => { fireEvent.click(copyButtons[1]); });
    expect(writeText.mock.calls).toEqual([[diff], ["show interfaces\n"]]);

    theme.systemTheme = "dark";
    rerender(<StageOutput stage={stage({ display, diff })} />);
    const darkBlock = container.querySelector("pre > code");
    if (!darkBlock) throw new Error("Expected highlighted diff");
    expect(tokenColor(darkBlock, "mtu: 9216")).not.toBe(inserted);
    expect(tokenColor(darkBlock, "mtu: 1500")).not.toBe(deleted);
  });

  it("honors a tagged YAML fence while preserving ordinary inline code", () => {
    const display = "Inspect `show interfaces` before applying.\n\n```yaml\nhostname: spine-01\nmtu: 9216\n```\n";
    const { container } = render(<StageOutput stage={stage({ display })} />);
    const code = container.querySelector("pre > code");
    if (!code) throw new Error("Expected fenced YAML output");
    expect(codeSource(code)).toBe("hostname: spine-01\nmtu: 9216\n");
    expect(code.querySelectorAll(".token").length).toBeGreaterThan(0);
    const inline = screen.getByText("show interfaces");
    expect(inline.tagName).toBe("CODE");
    expect(inline.closest("pre")).toBeNull();
    expect(screen.getAllByRole("button", { name: "Copy configuration" })).toHaveLength(1);
  });

  it("highlights explicitly tagged diffs even when no structured diff field exists", () => {
    const { container } = render(<StageOutput stage={stage({ display: `\`\`\`diff\n${rawDiff}\`\`\`\n` })} />);
    const code = container.querySelector("pre > code");
    if (!code) throw new Error("Expected explicit diff output");
    expect(tokenColor(code, "mtu: 9216")).not.toBe(tokenColor(code, "mtu: 1500"));
  });

  it("preserves Markdown tables, safe links and CSV/Excel downloads while blocking unsafe URLs", () => {
    const csv = "data:text/csv;charset=utf-8,device%2Cmtu%0Aspine-01%2C9216";
    const excel = "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,UEsDBA==";
    const display = [
      "# Results",
      "",
      "| Device | MTU |",
      "| --- | --- |",
      "| spine-01 | 9216 |",
      "",
      "[Docs](https://example.com//configs///guide)",
      `[CSV](${csv})`,
      `[Excel](${excel})`,
      "[Unsafe](javascript:alert%281%29)",
      "[Unsafe HTML](data:text/html;base64,PHNjcmlwdD4=)",
      "",
      '<script>alert("unsafe")</script>',
    ].join("\n");
    const { container } = render(<StageOutput stage={stage({ display })} />);
    expect(screen.getByRole("heading", { name: "Results" }).tagName).toBe("H1");
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Device" })).not.toBeNull();
    expect(within(table).getByRole("cell", { name: "spine-01" })).not.toBeNull();
    expect(screen.getByRole("link", { name: "Docs" }).getAttribute("href")).toBe("https://example.com/configs/guide");
    expect(screen.getByRole("link", { name: "CSV" }).getAttribute("href")).toBe(csv);
    expect(screen.getByRole("link", { name: "Excel" }).getAttribute("href")).toBe(excel);
    expect(screen.getByText("Unsafe").getAttribute("href")).toBe("");
    expect(screen.getByText("Unsafe HTML").getAttribute("href")).toBe("");
    expect(container.querySelector("script")).toBeNull();
  });

  it.each([undefined, null, {}, { display: "" }])("shows the existing empty state for absent display %j", (output) => {
    render(<StageOutput stage={stage(output)} />);
    expect(screen.getByText("No output to display")).not.toBeNull();
    expect(screen.queryByRole("button", { name: "Copy configuration" })).toBeNull();
    expect(screen.queryByTestId("error-traceback-card")).toBeNull();
  });

  it("keeps failed-stage Markdown together with the actual traceback viewer", async () => {
    const traceback = 'Traceback (most recent call last):\n  File "deploy.py", line 42, in compare\n    raise ValueError("Config mismatch")\nValueError: Config mismatch';
    render(<StageOutput stage={stage({ display: "**Comparison failed.**\n\n```yaml\nmtu: 1500\n```\n" }, { state: "FAILED", traceback })} />);
    expect(screen.getByText("Comparison failed.").tagName).toBe("STRONG");
    expect(screen.getByRole("button", { name: "Copy configuration" })).not.toBeNull();
    const card = screen.getByTestId("error-traceback-card");
    expect(within(card).getByTestId("error-traceback-type").textContent).toBe("ValueError");
    expect(within(card).getByText("Config mismatch")).not.toBeNull();
    expect(within(card).getByText("deploy.py")).not.toBeNull();
    await act(async () => { fireEvent.click(within(card).getByRole("button", { name: "Copy" })); });
    expect(writeText).toHaveBeenCalledExactlyOnceWith(traceback);
  });

  it("keeps failed stages without output or traceback on the traceback fallback", () => {
    render(<StageOutput stage={stage(null, { state: "FAILED" })} />);
    expect(screen.getByText("No traceback information available")).not.toBeNull();
    expect(screen.queryByText("No output to display")).toBeNull();
  });
});
