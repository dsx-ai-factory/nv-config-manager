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
import { act } from "@testing-library/react";
import { hydrateRoot, type Root } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import WorkflowLoadingPage from "@/app/workflows/[id]/loading";

let root: Root | undefined;
let container: HTMLDivElement;

class HydrationBoundary extends React.Component<
  React.PropsWithChildren<{ onError: (error: Error) => void }>,
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: Error) {
    this.props.onError(error);
  }
  render() {
    return this.state.failed ? (
      <div role="alert">Panel initialization failed</div>
    ) : (
      this.props.children
    );
  }
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  // React 18 reports server layout effects; capture actual hydration failures below.
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  container.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("hydrates labelled native loading panels at a different Suspense tree position", async () => {
  const onError = vi.fn();
  const recoverable = vi.fn();
  container.innerHTML = renderToString(
    <HydrationBoundary onError={onError}>
      <WorkflowLoadingPage />
    </HydrationBoundary>,
  );
  // Next streams this skeleton both as a route fallback and inside the page.
  // Their DOM matches, but React.useId receives a different tree-position path.
  await act(async () => {
    root = hydrateRoot(
      container,
      <HydrationBoundary onError={onError}>
        <>
          <WorkflowLoadingPage />
          {null}
        </>
      </HydrationBoundary>,
      { onRecoverableError: recoverable },
    );
  });

  expect(onError).not.toHaveBeenCalled();
  expect(recoverable).not.toHaveBeenCalled();
  const unexpectedErrors = vi.mocked(console.error).mock.calls.filter(
    ([message]) => !String(message).includes("useLayoutEffect does nothing on the server"),
  );
  expect(unexpectedErrors).toEqual([]);
  expect(container.querySelector('[role="alert"]')).toBeNull();
  const group = container.querySelector<HTMLElement>(".nv-resizable-root")!;
  const panels = group.querySelectorAll<HTMLElement>(".nv-resizable-panel");
  const handle = group.querySelector<HTMLElement>('[role="separator"]')!;
  expect(panels).toHaveLength(2);
  expect(panels[0].id).toBe("workflow-loading-stages");
  expect(panels[1].id).toBe("workflow-loading-details");
  expect(panels[0].getAttribute("aria-label")).toBe("Workflow stages");
  expect(panels[1].getAttribute("aria-label")).toBe("Stage details");
  expect(
    panels[0].style.getPropertyValue("--nv-resizable-panel-default-size"),
  ).toBe("360px");
  expect(panels[0].style.getPropertyValue("--nv-resizable-panel-min")).toBe(
    "200px",
  );
  expect(panels[1].style.getPropertyValue("--nv-resizable-panel-min")).toBe(
    "240px",
  );
  expect(handle.tagName).toBe("HR");
});
