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
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";

afterEach(cleanup);

it("preserves alert content, heading level, descriptions, refs and actions", () => {
  const root = React.createRef<HTMLDivElement>();
  const title = React.createRef<HTMLHeadingElement>();
  const description = React.createRef<HTMLDivElement>();
  const retry = vi.fn();
  render(<Alert ref={root} variant="destructive" data-testid="form-errors" aria-describedby="details">
    <AlertTitle ref={title}>Request failed</AlertTitle>
    <AlertDescription ref={description} id="details"><ul><li>Device is required</li></ul></AlertDescription>
    <button onClick={retry}>Retry</button>
  </Alert>);
  const alert = screen.getByRole("alert");
  expect(root.current).toBe(alert);
  expect(alert.getAttribute("data-testid")).toBe("form-errors");
  expect(alert.getAttribute("aria-describedby")).toBe("details");
  expect(alert.classList.contains("nv-banner-root--status-error")).toBe(true);
  expect(title.current).toBe(screen.getByRole("heading", { name: "Request failed", level: 5 }));
  expect(description.current?.id).toBe("details");
  expect(screen.getByRole("listitem").textContent).toBe("Device is required");
  expect(screen.getAllByRole("button")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledTimes(1);
});

it("keeps ordinary alerts non-dismissible with the caller's native attributes", () => {
  render(<Alert id="permission" className="max-w-3xl"><AlertDescription>No access</AlertDescription></Alert>);
  const alert = screen.getByRole("alert");
  expect(alert.id).toBe("permission");
  expect(alert.classList.contains("nv-banner-root")).toBe(true);
  expect(alert.classList.contains("max-w-3xl")).toBe(true);
  expect(screen.queryByRole("button")).toBeNull();
});
