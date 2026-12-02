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
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { LoadingSpinner } from "@/components/ui/loading-spinner";
import { Skeleton } from "@/components/ui/skeleton";

afterEach(cleanup);

describe("Foundations Label adapter", () => {
  it("preserves native association, activation, refs and attributes without a required marker", () => {
    const ref = React.createRef<HTMLLabelElement>();
    const onClick = vi.fn();
    render(
      <>
        <Label ref={ref} id="enabled-label" htmlFor="enabled" title="Control label" onClick={onClick}>
          Enable logging
        </Label>
        <input id="enabled" type="checkbox" required />
      </>
    );

    const label = screen.getByText("Enable logging");
    const checkbox = screen.getByRole("checkbox", { name: "Enable logging" }) as HTMLInputElement;
    expect(ref.current).toBe(label);
    expect(label.tagName).toBe("LABEL");
    expect(label.id).toBe("enabled-label");
    expect(label.title).toBe("Control label");
    expect(label.classList.contains("nv-label")).toBe(true);
    expect(label.classList.contains("nv-label--required")).toBe(false);
    expect(label.textContent).toBe("Enable logging");
    expect(checkbox.labels?.[0]).toBe(label);

    fireEvent.click(label);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(checkbox.checked).toBe(true);
    expect(checkbox.required).toBe(true);
  });

  it("retains double-click selection suppression and ignores nested interactive controls", () => {
    const onMouseDown = vi.fn();
    render(
      <Label onMouseDown={onMouseDown}>
        <span>Nested choice</span>
        <input type="checkbox" />
      </Label>
    );

    const text = screen.getByText("Nested choice");
    expect(fireEvent.mouseDown(text, { detail: 1 })).toBe(true);
    expect(fireEvent.mouseDown(text, { detail: 2 })).toBe(false);
    expect(onMouseDown).toHaveBeenCalledTimes(2);

    expect(fireEvent.mouseDown(screen.getByRole("checkbox"), { detail: 2 })).toBe(true);
    expect(onMouseDown).toHaveBeenCalledTimes(2);
  });

  it("honors a caller's prevented mouse event", () => {
    const onMouseDown = vi.fn((event: React.MouseEvent) => event.preventDefault());
    render(<Label onMouseDown={onMouseDown}>Choose a device</Label>);

    expect(fireEvent.mouseDown(screen.getByText("Choose a device"), { detail: 1 })).toBe(false);
    expect(onMouseDown).toHaveBeenCalledTimes(1);
  });

  it("keeps asChild composition on a single label with caller classes and events", () => {
    const ref = React.createRef<HTMLLabelElement>();
    const onClick = vi.fn();
    const onChildClick = vi.fn();
    const { container } = render(
      <>
        <Label asChild ref={ref} htmlFor="hostname" className="whitespace-nowrap" onClick={onClick}>
          <label className="text-label-regular-sm" onClick={onChildClick}>Hostname</label>
        </Label>
        <input id="hostname" />
      </>
    );

    const label = screen.getByText("Hostname");
    expect(container.querySelectorAll("label")).toHaveLength(1);
    expect(ref.current).toBe(label);
    expect(screen.getByLabelText("Hostname").id).toBe("hostname");
    expect(label.classList.contains("nv-label")).toBe(true);
    expect(label.classList.contains("whitespace-nowrap")).toBe(true);
    expect(label.classList.contains("text-label-regular-sm")).toBe(true);
    fireEvent.click(label);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(onChildClick).toHaveBeenCalledTimes(1);
  });
});

describe("Foundations loading adapters", () => {
  it("preserves Skeleton's single div, caller dimensions, native attributes and events", () => {
    const onClick = vi.fn();
    const { container } = render(
      <Skeleton
        id="workflow-placeholder" data-testid="workflow-placeholder" title="Workflow placeholder"
        className="h-10 w-full max-w-md" style={{ width: "12rem", height: "2rem" }}
        onClick={onClick}
      />
    );

    const placeholder = screen.getByTestId("workflow-placeholder");
    expect(container.childElementCount).toBe(1);
    expect(placeholder.tagName).toBe("DIV");
    expect(placeholder.id).toBe("workflow-placeholder");
    expect(placeholder.title).toBe("Workflow placeholder");
    expect(placeholder.classList.contains("nv-skeleton")).toBe(true);
    expect(placeholder.classList.contains("h-10")).toBe(true);
    expect(placeholder.classList.contains("w-full")).toBe(true);
    expect(placeholder.classList.contains("max-w-md")).toBe(true);
    expect(placeholder.style.width).toBe("12rem");
    expect(placeholder.style.height).toBe("2rem");
    fireEvent.click(placeholder);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("leaves existing loading-region text and announcements intact", () => {
    render(
      <div role="status" aria-live="polite">
        <Skeleton className="h-5 w-24" />
        <LoadingSpinner />
        Loading devices...
      </div>
    );

    expect(screen.getAllByRole("status")).toHaveLength(1);
    expect(screen.getByRole("status").textContent).toBe("Loading devices...");
    expect(document.querySelectorAll("[aria-live]")).toHaveLength(1);
    expect(screen.queryByLabelText("Loading")).toBeNull();
  });

  it("does not add a loading name to busy buttons or change their disabled behavior", () => {
    const onClick = vi.fn();
    render(
      <>
        <Button disabled aria-label="Approve" onClick={onClick}><LoadingSpinner /></Button>
        <Button disabled onClick={onClick}><LoadingSpinner /></Button>
        <Button disabled onClick={onClick}><LoadingSpinner /> Saving changes...</Button>
      </>
    );

    const buttons = [
      screen.getByRole("button", { name: "Approve" }),
      screen.getByRole("button", { name: "" }),
      screen.getByRole("button", { name: "Saving changes..." }),
    ];
    for (const button of buttons) fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("uses a decorative Foundations ring with its 24px size and caller placement class", () => {
    const { container } = render(<LoadingSpinner className="ml-2" />);
    const spinner = container.firstElementChild!;
    expect(spinner.classList.contains("nv-spinner-root--kind-ring")).toBe(true);
    expect(spinner.classList.contains("nv-spinner-root--size-large")).toBe(true);
    expect(spinner.classList.contains("ml-2")).toBe(true);
    expect(spinner.querySelector(".nv-spinner-ring")).not.toBeNull();
    expect(spinner.getAttribute("aria-hidden")).toBe("true");
    expect(spinner.getAttribute("role")).toBe("presentation");
    expect(spinner.textContent).toBe("");
  });
});
