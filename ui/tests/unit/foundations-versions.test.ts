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
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

import { describe, expect, it } from "vitest";

const require = createRequire(import.meta.url);

function installedVersion(packageName: string): string {
  const manifestPath = require.resolve(`${packageName}/package.json`);
  return (JSON.parse(readFileSync(manifestPath, "utf8")) as { version: string }).version;
}

describe("Foundations packages", () => {
  it("are installed at the same version", () => {
    const versions = [
      "@nvidia/foundations-css",
      "@nvidia/foundations-react-core",
      "@nvidia/foundations-tailwind-plugin",
    ].map((name) => [name, installedVersion(name)] as const);

    expect(new Set(versions.map(([, version]) => version)).size, JSON.stringify(versions)).toBe(1);
  });
});
