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
import useSWR, { type SWRConfiguration } from 'swr';
import { useRuntimeConfig } from '@/config/runtime';
import type {
  ConfigFile,
  DeleteDeviceResponse,
  DeviceWithLatestConfig,
  ConfigVersionsResponse,
  DiffResponse,
} from '@/types/config-store.types';

const fetcher = (url: string) => fetch(url, {
  credentials: 'include',
}).then((res) => {
  if (!res.ok) throw Object.assign(new Error(`API error: ${res.status}`), { status: res.status });
  return res.json();
});

export function useDeviceConfigs(
  deviceUuid: string | null,
  fileType: 'intended' | 'backup' = 'intended',
  options?: SWRConfiguration,
) {
  const { config } = useRuntimeConfig();
  const url = config && deviceUuid 
    ? `${config.configStoreApiUrl}/v1/config/device/${encodeURIComponent(deviceUuid)}?file_type=${fileType}`
    : null;

  return useSWR<ConfigFile[]>(url, fetcher, options);
}

export function useConfigFile(deviceUuid: string | null, filename: string | null, fileType: 'intended' | 'backup' = 'intended', version?: number) {
  const { config } = useRuntimeConfig();
  const queryParams = new URLSearchParams({ file_type: fileType });
  if (version) queryParams.set('version', version.toString());
  
  const url = config && deviceUuid && filename
    ? `${config.configStoreApiUrl}/v1/config/${encodeURIComponent(deviceUuid)}/${encodeURIComponent(filename)}?${queryParams}`
    : null;

  return useSWR<ConfigFile>(url, fetcher);
}

export function useConfigVersions(deviceUuid: string | null, filename: string | null, fileType: 'intended' | 'backup' = 'intended') {
  const { config } = useRuntimeConfig();
  const url = config && deviceUuid && filename
    ? `${config.configStoreApiUrl}/v1/config/${encodeURIComponent(deviceUuid)}/${encodeURIComponent(filename)}/versions?file_type=${fileType}`
    : null;

  return useSWR<ConfigVersionsResponse>(url, fetcher);
}

export function useConfigDiff(
  deviceUuid: string | null,
  filename: string | null,
  fromVersion: number | null,
  toVersion: number | null,
  fileType: 'intended' | 'backup' = 'intended'
) {
  const { config } = useRuntimeConfig();
  const url = config && deviceUuid && filename && fromVersion !== null && toVersion !== null
    ? `${config.configStoreApiUrl}/v1/config/${encodeURIComponent(deviceUuid)}/${encodeURIComponent(filename)}/diff?from_version=${fromVersion}&to_version=${toVersion}&file_type=${fileType}`
    : null;

  // Keep the current comparison on screen while another pair of versions loads.
  return useSWR<DiffResponse>(url, fetcher, { keepPreviousData: true });
}

export function fetchConfigFile(
  apiUrl: string,
  deviceUuid: string,
  filename: string,
  fileType: 'intended' | 'backup' = 'intended'
): Promise<ConfigFile> {
  return fetcher(
    `${apiUrl}/v1/config/${encodeURIComponent(deviceUuid)}/${encodeURIComponent(filename)}?file_type=${fileType}`
  );
}

export async function fetchDeviceConfigs(
  apiUrl: string,
  deviceUuid: string,
  fileType: 'intended' | 'backup' = 'intended'
) {
  const response = await fetch(
    `${apiUrl}/v1/config/device/${encodeURIComponent(deviceUuid)}?file_type=${fileType}`,
    { credentials: 'include' }
  );
  if (!response.ok) throw new Error(`Failed to fetch configs: ${response.status}`);
  return response.json() as Promise<ConfigFile[]>;
}

export async function searchDevices(
  apiUrl: string,
  query: string = '',
  limit: number = 100,
  fileType: 'intended' | 'backup' = 'intended',
  includeInactive: boolean = false,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ limit: limit.toString(), file_type: fileType });
  if (query) {
    params.set('q', query);
  }
  if (includeInactive) {
    params.set('include_inactive', 'true');
  }
  const response = await fetch(`${apiUrl}/v1/admin/devices/search?${params}`, {
    credentials: 'include',
    signal,
  });
  if (!response.ok) throw new Error(`Device search error: ${response.status}`);
  return response.json() as Promise<DeviceWithLatestConfig[]>;
}

export async function deleteDevice(apiUrl: string, deviceUuid: string): Promise<DeleteDeviceResponse> {
  const response = await fetch(`${apiUrl}/v1/admin/devices/${encodeURIComponent(deviceUuid)}`, {
    method: 'DELETE',
    credentials: 'include',
  });
  if (!response.ok) throw new Error(`Delete device error: ${response.status}`);
  return response.json();
}

