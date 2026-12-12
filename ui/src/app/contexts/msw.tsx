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

import { Suspense, useEffect, useState, type ReactNode } from "react";
import { PageContainer } from "@/components/layout/page-container";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { shouldEnableMocksFromGlobals } from "@/mocks/shouldEnableMocks";

type MockStartup = "starting" | "ready" | "failed";

const mockingStartupPromise: Promise<MockStartup> | null =
  shouldEnableMocksFromGlobals()
    ? Promise.all([
        import("@/mocks/browser"),
        import("@/mocks/handlers"),
      ]).then(async ([{ worker }, { handlers }]): Promise<MockStartup> => {
        worker.use(...handlers);
        await worker.start({
          onUnhandledRequest(request, print) {
            if (request.url.includes("_next")) {
              return;
            }
            print.warning();
          },
        });
        return "ready";
      }).catch((error: unknown) => {
        console.warn("Development mocks could not start", error);
        return "failed" as const;
      })
    : null;

export function MSWProvider({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  // Use the same initial state on the server and during hydration. Mount the
  // development app once the browser is ready to make API requests.
  const [startup, setStartup] = useState<MockStartup>(
    process.env.NODE_ENV === "development" ? "starting" : "ready",
  );

  useEffect(() => {
    if (mockingStartupPromise) {
      void mockingStartupPromise.then(setStartup);
    } else {
      setStartup("ready");
    }
  }, []);

  if (startup === "ready") {
    return <Suspense fallback={null}>{children}</Suspense>;
  }

  return (
    <PageContainer as="main">
      {startup === "starting" ? (
        <p role="status">Starting development mocks…</p>
      ) : (
        <Alert variant="destructive">
          <AlertTitle>Development mocks could not start</AlertTitle>
          <AlertDescription>
            <p>
              Allow service workers for this site, then reload. To use the
              configured APIs, restart the development server with{" "}
              <code>NEXT_PUBLIC_BYPASS_MSW=true</code>.
            </p>
            <Button className="mt-3" type="button" onClick={() => window.location.reload()}>
              Reload page
            </Button>
          </AlertDescription>
        </Alert>
      )}
    </PageContainer>
  );
}
