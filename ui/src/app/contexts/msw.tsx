"use client";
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

import { Suspense, use } from "react";
import { shouldEnableMocksFromGlobals } from "@/mocks/shouldEnableMocks";

const mockingEnabledPromise: Promise<void> | null =
  shouldEnableMocksFromGlobals()
    ? Promise.all([
        import("@/mocks/browser"),
        import("@/mocks/handlers"),
      ]).then(async ([{ worker }, { handlers }]) => {
        worker.use(...handlers);
        await worker.start({
          onUnhandledRequest(request, print) {
            if (request.url.includes("_next")) {
              return;
            }
            print.warning();
          },
        });
      })
    : null;

export function MSWProvider({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // Keep the boundary in both trees so React can defer hydration while the
  // worker starts. The server skips the worker wait.
  return (
    <Suspense fallback={null}>
      <MSWProviderWrapper>{children}</MSWProviderWrapper>
    </Suspense>
  );
}

function MSWProviderWrapper({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  if (mockingEnabledPromise) {
    use(mockingEnabledPromise);
  }
  return children;
}
