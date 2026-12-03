// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: Apache-2.0
 */
import * as React from "react";
import { act, fireEvent } from "@testing-library/react";
import { hydrateRoot, type Root } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import WorkflowLoadingPage from "@/app/workflows/[id]/loading";

vi.mock("react-resizable-panels", () =>
  vi.importActual<typeof import("react-resizable-panels")>(
    "../../node_modules/react-resizable-panels/dist/react-resizable-panels.browser.development.esm.js"
  )
);

let root: Root | undefined;
let container: HTMLDivElement;

class HydrationBoundary extends React.Component<
  React.PropsWithChildren<{ onError: (error: Error) => void }>,
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error: Error) { this.props.onError(error); }
  render() { return this.state.failed ? <div role="alert">Panel initialization failed</div> : this.props.children; }
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  // React 18 reports server layout effects; the client implementation is needed
  // here because its passive effects contain the failing DOM lookup.
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  container.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("hydrates the workflow loading panels at a different Suspense tree position and keeps keyboard resizing", async () => {
  const onError = vi.fn();
  const recoverable = vi.fn();
  container.innerHTML = renderToString(
    <HydrationBoundary onError={onError}><WorkflowLoadingPage /></HydrationBoundary>
  );
  // Next streams this skeleton both as a route fallback and inside the page.
  // Their DOM matches, but React.useId receives a different tree-position path.
  await act(async () => {
    root = hydrateRoot(container,
      <HydrationBoundary onError={onError}><><WorkflowLoadingPage />{null}</></HydrationBoundary>,
      { onRecoverableError: recoverable }
    );
  });

  expect(onError).not.toHaveBeenCalled();
  expect(recoverable).not.toHaveBeenCalled();
  expect(container.querySelector('[role="alert"]')).toBeNull();
  const group = container.querySelector<HTMLElement>("[data-panel-group]")!;
  const panels = group.querySelectorAll<HTMLElement>("[data-panel]");
  const handle = group.querySelector<HTMLElement>('[role="separator"]')!;
  expect(panels).toHaveLength(2);
  expect(Array.from(panels, (panel) => Number(panel.style.flexGrow))).toEqual([25, 75]);
  expect(handle.getAttribute("aria-controls")).toBe(panels[0].id);
  expect(handle.getAttribute("aria-valuenow")).toBe("25");
  act(() => handle.focus());
  fireEvent.keyDown(handle, { key: "ArrowRight" });
  expect(handle.getAttribute("aria-valuenow")).toBe("35");
  expect(Array.from(panels, (panel) => Number(panel.style.flexGrow))).toEqual([35, 65]);
  expect(document.activeElement).toBe(handle);
});
