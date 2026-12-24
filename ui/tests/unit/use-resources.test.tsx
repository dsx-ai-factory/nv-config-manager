// @vitest-environment jsdom
/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { SWRConfig, useSWRConfig } from "swr";
import { afterEach, expect, it, vi } from "vitest";

import { useResources } from "@/components/nav/resources";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps the last successful resource links when runtime configuration refresh fails", async () => {
  const fetchConfig = vi.fn()
    .mockResolvedValueOnce(Response.json({
      workflowApiUrl: "https://workflow.example.com",
      dcimDisplayName: "NetBox",
      dcimUrl: "https://netbox.example.com",
    }))
    .mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", fetchConfig);

  const { result } = renderHook(
    () => ({ ...useResources(), mutate: useSWRConfig().mutate }),
    {
      wrapper: ({ children }) => (
        <SWRConfig value={{ provider: () => new Map(), shouldRetryOnError: false }}>
          {children}
        </SWRConfig>
      ),
    },
  );
  await waitFor(() => expect(result.current.resources).not.toBeNull());
  const loaded = result.current.resources;

  await act(async () => {
    await result.current.mutate("/api/config");
  });

  expect(fetchConfig).toHaveBeenCalledTimes(2);
  expect(result.current.resources).toEqual(loaded);
  expect(result.current.message).toBeNull();
});
