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
import Link from "next/link";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Button } from "@/components/ui/button";
import { DebouncedInput } from "@/components/ui/debounced-input";
import { Input } from "@/components/ui/input";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Foundations Button adapter", () => {
  it("preserves implicit submission, explicit button types, and disabled actions", () => {
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const onReset = vi.fn();
    const onDisabledClick = vi.fn();
    const ref = React.createRef<HTMLButtonElement>();
    render(
      <form onSubmit={onSubmit} onReset={onReset}>
        <Button ref={ref}>Implicit submit</Button>
        <Button type="button">Auxiliary action</Button>
        <Button type="submit">Explicit submit</Button>
        <Button type="reset">Reset</Button>
        <Button disabled onClick={onDisabledClick}>Pending action</Button>
      </form>
    );

    const implicit = screen.getByRole("button", { name: "Implicit submit" });
    expect(ref.current).toBe(implicit);
    expect(implicit.classList.contains("nv-button")).toBe(true);
    act(() => ref.current?.focus());
    expect(document.activeElement).toBe(implicit);

    fireEvent.click(implicit);
    expect(onSubmit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Auxiliary action" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Explicit submit" }));
    expect(onSubmit).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(onReset).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Pending action" }));
    expect(onDisabledClick).not.toHaveBeenCalled();
    expect(onSubmit).toHaveBeenCalledTimes(2);
  });

  it("keeps Next links as anchors and composes child and adapter handlers", () => {
    const onClick = vi.fn();
    const onChildClick = vi.fn((event: React.MouseEvent) => event.preventDefault());
    let element: HTMLElement | null = null;
    render(
      <Button
        asChild
        variant="outline"
        onClick={onClick}
        ref={(node) => { element = node; }}
      >
        <Link href="/workflows" prefetch={false} onClick={onChildClick}>
          View workflows
        </Link>
      </Button>
    );

    const link = screen.getByRole("link", { name: "View workflows" });
    expect(element).toBe(link);
    expect(link.getAttribute("href")).toBe("/workflows");
    expect(link.hasAttribute("type")).toBe(false);
    expect(link.classList.contains("nv-button")).toBe(true);
    expect(screen.queryByRole("button")).toBeNull();
    fireEvent.click(link);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(onChildClick).toHaveBeenCalledTimes(1);
  });

  it("preserves native child button submission and child type precedence", () => {
    const onSubmit = vi.fn((event: React.FormEvent) => event.preventDefault());
    render(
      <form onSubmit={onSubmit}>
        <Button asChild><button>Child submit</button></Button>
        <Button asChild><button type="button">Child auxiliary</button></Button>
      </form>
    );
    fireEvent.click(screen.getByRole("button", { name: "Child submit" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Child auxiliary" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });

  it("uses Foundations brand and danger treatments for approval and destructive actions", () => {
    render(<><Button variant="approval">Approve</Button><Button variant="destructive">Delete</Button></>);
    expect(screen.getByRole("button", { name: "Approve" }).classList.contains("nv-button--color-brand")).toBe(true);
    expect(screen.getByRole("button", { name: "Delete" }).classList.contains("nv-button--color-danger")).toBe(true);
  });
});

describe("Foundations Input adapter", () => {
  it("preserves numeric zero, clearing, native events, refs and field associations", () => {
    const ref = React.createRef<HTMLInputElement>();
    const onChange = vi.fn();
    const onBlur = vi.fn();
    const onFocus = vi.fn();
    const Harness = () => {
      const [value, setValue] = React.useState<string | number>(0);
      return (
        <>
          <label htmlFor="attempts">Attempts</label>
          <span id="attempts-help">Choose an attempt count.</span>
          <Input
            id="attempts" name="attempts" type="number" value={value}
            min={0} max={10} step={1} size={8} required
            aria-describedby="attempts-help" aria-invalid="true"
            ref={ref} onFocus={onFocus} onBlur={onBlur}
            onChange={(event) => {
              onChange(event.currentTarget, event.currentTarget.value);
              setValue(event.currentTarget.value);
            }}
          />
        </>
      );
    };
    render(<Harness />);
    const input = screen.getByLabelText("Attempts") as HTMLInputElement;
    expect(ref.current).toBe(input);
    expect(input.value).toBe("0");
    expect(input.name).toBe("attempts");
    expect(input.size).toBe(8);
    expect(input.required).toBe(true);
    expect(input.getAttribute("aria-describedby")).toBe("attempts-help");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(input.parentElement?.classList.contains("nv-text-input-root")).toBe(true);
    expect(input.parentElement?.hasAttribute("id")).toBe(false);
    act(() => ref.current?.focus());
    expect(document.activeElement).toBe(input);
    expect(onFocus).toHaveBeenCalledTimes(1);
    fireEvent.change(input, { target: { value: "3" } });
    expect(onChange).toHaveBeenLastCalledWith(input, "3");
    expect(input.value).toBe("3");
    fireEvent.change(input, { target: { value: "" } });
    expect(onChange).toHaveBeenLastCalledWith(input, "");
    expect(input.value).toBe("");
    fireEvent.blur(input);
    expect(onBlur).toHaveBeenCalledTimes(1);
  });

  it("retains uncontrolled edits and native disabled and readonly states", () => {
    const { rerender } = render(<Input aria-label="Uncontrolled" defaultValue="initial" />);
    const input = screen.getByRole("textbox", { name: "Uncontrolled" }) as HTMLInputElement;
    fireEvent.change(input, { target: { value: "edited" } });
    rerender(<Input aria-label="Uncontrolled" defaultValue="new default" />);
    expect(input.value).toBe("edited");
    rerender(<Input aria-label="Uncontrolled" defaultValue="new default" disabled readOnly />);
    expect(input.disabled).toBe(true);
    expect(input.readOnly).toBe(true);
  });

  it("adds no clear or picker actions to search, date, or time controls", () => {
    render(
      <>
        <Input type="search" aria-label="Search" defaultValue="leaf" />
        <Input type="date" aria-label="Start date" defaultValue="2026-11-24" />
        <Input type="time" aria-label="Start time" defaultValue="10:30" />
      </>
    );
    expect(screen.queryByRole("button")).toBeNull();
    const date = screen.getByLabelText("Start date") as HTMLInputElement;
    const time = screen.getByLabelText("Start time") as HTMLInputElement;
    expect(date.type).toBe("date");
    expect(date.value).toBe("2026-11-24");
    expect(time.type).toBe("time");
    expect(time.value).toBe("10:30");
    expect(date.parentElement?.classList.contains("nv-input-shell")).toBe(true);
  });

  it("keeps hidden inputs out of the styled shell and in native form data", () => {
    const { container } = render(<form><Input type="hidden" name="token" value="fixture" /></form>);
    const form = container.querySelector("form")!;
    expect(form.querySelector(".nv-input-shell")).toBeNull();
    expect(new FormData(form).get("token")).toBe("fixture");
  });

  it("preserves the DebouncedInput consumer's existing 500ms callback interval", () => {
    vi.useFakeTimers();
    const onChange = vi.fn();
    render(<DebouncedInput aria-label="Filter" value="initial" onChange={onChange} />);
    act(() => vi.advanceTimersByTime(500));
    onChange.mockClear();
    fireEvent.change(screen.getByRole("textbox", { name: "Filter" }), { target: { value: "leaf" } });
    act(() => vi.advanceTimersByTime(499));
    expect(onChange).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(onChange).toHaveBeenCalledExactlyOnceWith("leaf");
  });
});
