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
import type { DeviceWithLatestConfig } from "@/types/config-store.types";

// Shared with Playwright; originally defined in tests/e2e/shared/apiMocks.ts.
export const CONFIG_STORE_DEVICES: DeviceWithLatestConfig[] = [
  {
    uuid: "device-uuid-1",
    name: "spine-001",
    site: "PDX01",
    latest_update: new Date().toISOString(),
    latest_author: "admin",
    latest_message:
      "Updated the PDX01 spine routing template to add redundant BGP sessions for the new leaf switches " +
      "and advertise their loopback addresses to both route reflectors. Adjusted the inbound prefix lists " +
      "to accept the new rack subnets, preserved the existing local preference for traffic through the " +
      "primary border routers, and removed the temporary static routes used during migration. Verified " +
      "that all expected prefixes remain reachable when either uplink is taken out of service.",
    active: true,
  },
  {
    uuid: "device-uuid-2",
    name: "leaf-001",
    site: "PDX01",
    latest_update: new Date(Date.now() - 3600000).toISOString(),
    latest_author: "automation",
    latest_message: "BGP peer configuration",
    active: true,
  },
  {
    uuid: "device-uuid-3",
    name: "core-001",
    site: "RNO1",
    latest_update: new Date(Date.now() - 86400000).toISOString(),
    latest_author: "admin",
    latest_message: "Initial config backup",
    active: true,
  },
  {
    uuid: "device-uuid-4",
    name: "decomm-001",
    site: "PDX01",
    latest_update: new Date(Date.now() - 604800000).toISOString(),
    latest_author: "admin",
    latest_message: "Last config before decommission",
    active: false,
  },
];
