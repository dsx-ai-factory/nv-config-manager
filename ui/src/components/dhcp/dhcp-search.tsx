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

import { Search } from "lucide-react";

import { Input } from "@/components/ui/input";

interface DhcpSearchProps {
  readonly value: string;
  readonly onValueChange: (value: string) => void;
}

/** Filter the active DHCP collection without owning or resetting its query. */
export function DhcpSearch({ value, onValueChange }: DhcpSearchProps) {
  return (
    <div className="relative mb-4 max-w-xl">
      <Search
        className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-secondary"
        aria-hidden="true"
      />
      <Input
        type="search"
        aria-label="Filter displayed DHCP data"
        placeholder="Filter by IP, hostname, MAC address, client ID, or subnet"
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        className="pl-9"
      />
    </div>
  );
}
