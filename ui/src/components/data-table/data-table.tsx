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

import * as React from "react";
import { usePathname, useSearchParams } from "next/navigation";
import useSWRInfinite from "swr/infinite";
import {
  ColumnDef,
  ColumnFiltersState,
  flexRender,
  getCoreRowModel,
  getPaginationRowModel,
  RowData,
  Table as TanstackTable,
  VisibilityState,
  useReactTable,
} from "@tanstack/react-table";
import { Columns3, RefreshCw } from "lucide-react";
import { TableToolbar } from "@nvidia/foundations-react-core/Table";
import { Button } from "@nvidia/foundations-react-core/Button";
import { Checkbox } from "@nvidia/foundations-react-core/Checkbox";
import { Flex } from "@nvidia/foundations-react-core/Flex";
import { PortalProvider } from "@nvidia/foundations-react-core/PortalProvider";
import {
  PopoverContent,
  PopoverRoot,
  PopoverTrigger,
} from "@nvidia/foundations-react-core/Popover";
import { ColumnFilter } from "@/components/data-table/column-filter";
import { DateTimeColumnFilter } from "@/components/data-table/date-filter";
import {
  WorkflowFilterSummary,
  type WorkflowFilterSummaryItem,
} from "@/components/data-table/workflow-filter-summary";
import { usePopoverPosition } from "@/hooks/usePopoverPosition";
import { NativeSelect } from "@/components/ui/native-select";
import { fetcher } from "@/lib/fetcher";
import { TokenError } from "@/lib/errors";
import { useRuntimeConfig } from "@/config/runtime";
import { cn, sanitizeUrl } from "@/lib/utils";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  DataTableProps,
  Workflow,
  WorkflowListResponse,
  WORKFLOW_STATUS,
} from "@/types/data-table.types";
import { useHeaderContext } from "@/app/contexts/header";
import { LoadingSpinner } from "@/components/ui/loading-spinner";

declare module "@tanstack/react-table" {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- required by module augmentation contract
  interface ColumnMeta<TData extends RowData, TValue> {
    className?: string;
    grow?: boolean;
    columnLabel?: string;
    filterOptions?: { label: string; value: string }[];
    filterVariant?: "select";
    placeholder?: string;
  }
}

const defaultColumnVisibility: VisibilityState = {
  search_attributes_DeviceID: false,
  search_attributes_DevicePlatform: false,
  search_attributes_DeviceRole: false,
};
const workflowPageSizeStorageKey = "nvcm.workflowTable.pageSize";
const workflowPageSizeOptions = [10, 50, 100];

const logWorkflowFetchError = (error: unknown): void => {
  console.error("Failed to update workflow data", error);
};

const isWorkflowPageSize = (pageSize: number): boolean =>
  workflowPageSizeOptions.includes(pageSize);

const getStoredWorkflowPageSize = (): number => {
  if (typeof globalThis.window === "undefined") {
    return workflowPageSizeOptions[0];
  }

  const pageSize = Number(
    globalThis.localStorage.getItem(workflowPageSizeStorageKey)
  );
  return isWorkflowPageSize(pageSize) ? pageSize : workflowPageSizeOptions[0];
};

const setStoredWorkflowPageSize = (pageSize: number) => {
  if (
    typeof globalThis.window === "undefined" ||
    !isWorkflowPageSize(pageSize)
  ) {
    return;
  }

  globalThis.localStorage.setItem(workflowPageSizeStorageKey, String(pageSize));
};

const workflowApiFilterParams: Record<string, string> = {
  id: "workflow_id",
  search_attributes_DeviceID: "device_id",
  search_attributes_DeviceName: "device_name",
  search_attributes_DevicePlatform: "device_platform",
  search_attributes_DeviceRole: "device_role",
  search_attributes_Site: "site",
  search_attributes_User: "user",
  status: "status",
  workflow_type: "workflow_type",
};

const normalizeWorkflowStatusFilterValue = (value: string): string =>
  value.trim().replaceAll("-", "_").replaceAll(" ", "_").toUpperCase();

const hasCompletedStatusFilter = (filters: ColumnFiltersState): boolean =>
  filters.some(({ id, value }) =>
    id === "status" &&
    normalizeWorkflowStatusFilterValue(String(value)) === WORKFLOW_STATUS.completed
  );

const getWorkflowApiFilterString = (columnFilters: ColumnFiltersState): string => {
  const params = new URLSearchParams();

  columnFilters.forEach((filter) => {
    const value = String(filter.value ?? "").trim();
    const columnId = filter.id.replaceAll(".", "_");
    const apiParam = workflowApiFilterParams[columnId];

    if (apiParam && value) {
      const apiValue =
        columnId == "status" ? normalizeWorkflowStatusFilterValue(value) : value;

      if (columnId == "status" && apiValue == WORKFLOW_STATUS.pending_approval) {
        params.set("status", WORKFLOW_STATUS.running);
        params.set("pending_approval", "true");
      } else {
        params.set(apiParam, apiValue);
      }
    }
  });

  return params.toString();
};

type DateTimeFilterParts = {
  date: string;
  time: string;
};

const formatDateTimeFilterParts = (date: Date): DateTimeFilterParts => {
  const pad = (value: number) => String(value).padStart(2, "0");
  const year = date.getFullYear();
  const month = pad(date.getMonth() + 1);
  const day = pad(date.getDate());
  const hours = pad(date.getHours());
  const minutes = pad(date.getMinutes());

  return {
    date: `${year}-${month}-${day}`,
    time: `${hours}:${minutes}`,
  };
};

const getDateTimePartsFromSearchParam = (
  value: string | null
): DateTimeFilterParts => {
  if (!value) {
    return { date: "", time: "" };
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return { date: "", time: "" };
  }

  return formatDateTimeFilterParts(date);
};

const getIsoFromDateTimeParts = (
  dateValue: string,
  timeValue: string,
  fallbackTime: string
): string | null => {
  if (!dateValue) {
    return null;
  }

  const date = new Date(`${dateValue}T${timeValue || fallbackTime}`);
  if (Number.isNaN(date.getTime())) {
    return null;
  }

  return date.toISOString();
};

const getWorkflowRouteFilterString = ({
  columnFilters,
  hideCompleted,
  workflowEndClock,
  workflowEndDate,
  workflowStartClock,
  workflowStartDate,
}: {
  columnFilters: ColumnFiltersState;
  hideCompleted: boolean;
  workflowEndClock: string;
  workflowEndDate: string;
  workflowStartClock: string;
  workflowStartDate: string;
}): string => {
  const params = new URLSearchParams(getWorkflowApiFilterString(columnFilters));
  const startTime = getIsoFromDateTimeParts(
    workflowStartDate,
    workflowStartClock,
    "00:00"
  );
  const endTime = getIsoFromDateTimeParts(
    workflowEndDate,
    workflowEndClock,
    "23:59"
  );

  if (startTime) {
    params.set("start_time", startTime);
  }
  if (endTime) {
    params.set("end_time", endTime);
  }
  if (hideCompleted) {
    params.set("hidecompleted", "true");
  }

  return params.toString();
};

const getColumnFiltersFromSearchParams = (
  searchParams: { get: (name: string) => string | null } | null
): ColumnFiltersState => {
  if (!searchParams) {
    return [];
  }

  const pendingApprovalFilter =
    searchParams.get("pending_approval")?.toLowerCase() == "true";

  return Object.entries(workflowApiFilterParams).reduce<ColumnFiltersState>(
    (filters, [columnId, apiParam]) => {
      const value = searchParams.get(apiParam);
      const filterValue =
        columnId == "status" && value
          ? normalizeWorkflowStatusFilterValue(value)
          : value;

      if (
        columnId == "status" &&
        pendingApprovalFilter &&
        (!filterValue || filterValue == WORKFLOW_STATUS.running)
      ) {
        filters.push({ id: columnId, value: WORKFLOW_STATUS.pending_approval });
        return filters;
      }

      if (filterValue) {
        filters.push({ id: columnId, value: filterValue });
      }
      return filters;
    },
    []
  );
};

const getFilterStateFromSearchParams = (
  searchParams: { get: (name: string) => string | null } | null
): { columnFilters: ColumnFiltersState; hideCompleted: boolean } => {
  const columnFilters = getColumnFiltersFromSearchParams(searchParams);

  return {
    columnFilters,
    hideCompleted:
      searchParams?.get("hidecompleted")?.toLowerCase() === "true" &&
      !hasCompletedStatusFilter(columnFilters),
  };
};

const areColumnFiltersEqual = (
  left: ColumnFiltersState,
  right: ColumnFiltersState
): boolean => {
  if (left.length !== right.length) {
    return false;
  }

  return left.every(
    (filter, index) =>
      filter.id === right[index].id && filter.value === right[index].value
  );
};

function ColumnVisibilityMenu({
  table,
}: Readonly<{ table: TanstackTable<Workflow> }>) {
  const [open, setOpen] = React.useState(false);
  const triggerRef = React.useRef<HTMLButtonElement>(null);
  const contentRef = React.useRef<HTMLDivElement>(null);
  const popoverStyle = usePopoverPosition({ open, triggerRef, contentRef, align: "end", constrainToViewport: true });
  return (
    <PopoverRoot open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button ref={triggerRef} className="gap-2" size="small" kind="secondary">
          <Columns3 size={16} />
          Columns
        </Button>
      </PopoverTrigger>
      {open && <PopoverContent
        ref={contentRef}
        style={popoverStyle}
        aria-label="Visible workflow columns"
        align="end"
        className="w-64 max-h-[70vh] overflow-y-auto"
        tabIndex={-1}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          contentRef.current?.focus({ preventScroll: true });
        }}
      >
        <div className="flex flex-col gap-2">
          {table
            .getAllLeafColumns()
            .filter((column) => column.getCanHide())
            .map((column) => {
              const columnLabel = column.columnDef.meta?.columnLabel ?? column.id;

              return (
                <Checkbox
                  className="rounded-sm px-2 py-1.5 text-label-regular-sm hover:bg-interaction-hover"
                  key={column.id}
                  aria-label={`Toggle ${columnLabel} column`}
                  slotLabel={columnLabel}
                  checked={column.getIsVisible()}
                  onCheckedChange={(checked) => column.toggleVisibility(checked === true)}
                />
              );
            })}
        </div>
      </PopoverContent>}
    </PopoverRoot>
  );
}

export function DataTable<TData, TValue>({
  columns,
}: Readonly<DataTableProps<TData, TValue>>) {
  const { config } = useRuntimeConfig();
  const apiURL = config?.workflowApiUrl;
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const searchParamString = React.useMemo(
    () => searchParams?.toString() ?? "",
    [searchParams]
  );
  const [appliedSearchParamString, setAppliedSearchParamString] =
    React.useState(searchParamString);
  const writtenSearchParamString = React.useRef<string | null>(null);

  const [{ columnFilters, hideCompleted: isHideCompletedChecked }, setFilters] =
    React.useState(() => getFilterStateFromSearchParams(searchParams));
  const [workflowStartDate, setWorkflowStartDate] = React.useState<string>(() =>
    getDateTimePartsFromSearchParam(searchParams?.get("start_time") ?? null).date
  );
  const [workflowStartClock, setWorkflowStartClock] = React.useState<string>(() =>
    getDateTimePartsFromSearchParam(searchParams?.get("start_time") ?? null).time
  );
  const [workflowEndDate, setWorkflowEndDate] = React.useState<string>(() =>
    getDateTimePartsFromSearchParam(searchParams?.get("end_time") ?? null).date
  );
  const [workflowEndClock, setWorkflowEndClock] = React.useState<string>(() =>
    getDateTimePartsFromSearchParam(searchParams?.get("end_time") ?? null).time
  );
  const [columnVisibility, setColumnVisibility] = React.useState<VisibilityState>(
    defaultColumnVisibility
  );

  const { refreshPaused, setRefreshPaused } = useHeaderContext();
  const [pendingPageIndex, setPendingPageIndex] = React.useState<number | null>(
    null
  );
  const [pagination, setPagination] = React.useState({
    pageIndex: 0,
    pageSize: getStoredWorkflowPageSize(),
  });
  const hideCompletedRef = React.useRef<HTMLInputElement>(null);
  const apiFilterString = React.useMemo(() => {
    const params = new URLSearchParams(getWorkflowApiFilterString(columnFilters));
    const startTime = getIsoFromDateTimeParts(
      workflowStartDate,
      workflowStartClock,
      "00:00"
    );
    const endTime = getIsoFromDateTimeParts(
      workflowEndDate,
      workflowEndClock,
      "23:59"
    );

    if (startTime) {
      params.set("start_time", startTime);
    }
    if (endTime) {
      params.set("end_time", endTime);
    }
    if (isHideCompletedChecked) {
      params.set("hide_completed", "true");
    }

    return params.toString();
  }, [
    columnFilters,
    isHideCompletedChecked,
    workflowEndClock,
    workflowEndDate,
    workflowStartClock,
    workflowStartDate,
  ]);
  const routeFilterString = React.useMemo(
    () =>
      getWorkflowRouteFilterString({
        columnFilters,
        hideCompleted: isHideCompletedChecked,
        workflowEndClock,
        workflowEndDate,
        workflowStartClock,
        workflowStartDate,
      }),
    [
      columnFilters,
      isHideCompletedChecked,
      workflowEndClock,
      workflowEndDate,
      workflowStartClock,
      workflowStartDate,
    ]
  );

  const getWorkflowPageKey = React.useCallback(
    (
      pageIndex: number,
      previousPageData: WorkflowListResponse | null
    ): string | null => {
      if (refreshPaused || !apiURL) {
        return null;
      }

      const params = new URLSearchParams(apiFilterString);
      params.set("limit", String(pagination.pageSize));

      if (pageIndex > 0) {
        const nextPageToken = previousPageData?.next_page_token;
        if (!nextPageToken) {
          return null;
        }
        params.set("next_page_token", nextPageToken);
      }

      return sanitizeUrl(`${apiURL}/v1/workflow/?${params.toString()}`);
    },
    [apiFilterString, apiURL, pagination.pageSize, refreshPaused]
  );

  const {
    data: workflowPages,
    error: workflowError,
    isLoading,
    isValidating,
    mutate,
    setSize,
  } = useSWRInfinite<WorkflowListResponse>(
    getWorkflowPageKey,
    fetcher
  );

  const workflowData = React.useMemo(
    () => (workflowPages ?? []).flatMap((page) => page.workflows),
    [workflowPages]
  );
  const lastWorkflowPage = workflowPages?.[workflowPages.length - 1];
  const hasMoreData = Boolean(lastWorkflowPage?.next_page_token);
  const countScope = JSON.stringify([apiURL, apiFilterString]);
  const [confirmedCount, setConfirmedCount] = React.useState<{
    scope: string;
    total: number;
  } | null>(null);
  const responseTotal = lastWorkflowPage?.total_count;
  const totalWorkflowCount = responseTotal ?? (
    confirmedCount?.scope === countScope ? confirmedCount.total : undefined
  );

  React.useEffect(() => {
    if (responseTotal === undefined) return;

    setConfirmedCount((current) =>
      current?.scope === countScope && current.total === responseTotal
        ? current
        : { scope: countScope, total: responseTotal }
    );
  }, [countScope, responseTotal]);

  React.useEffect(() => {
    if (workflowError instanceof TokenError) {
      setRefreshPaused(true);
    }
  }, [workflowError, setRefreshPaused]);

  const tableData = workflowData;

  const resetWorkflowFetchState = React.useCallback(() => {
    setPendingPageIndex(null);
    setSize(1).catch(logWorkflowFetchError);
    setPagination((currentPagination) => ({ ...currentPagination, pageIndex: 0 }));
  }, [setSize]);
  const didMountFilters = React.useRef(false);

  const handleColumnFiltersChange = React.useCallback(
    (
      updater:
        | ColumnFiltersState
        | ((old: ColumnFiltersState) => ColumnFiltersState)
    ) => {
      setFilters((current) => {
        const nextFilters =
          typeof updater === "function" ? updater(current.columnFilters) : updater;
        const hideCompleted =
          current.hideCompleted && !hasCompletedStatusFilter(nextFilters);
        if (
          hideCompleted === current.hideCompleted &&
          areColumnFiltersEqual(current.columnFilters, nextFilters)
        ) {
          return current;
        }

        return { columnFilters: nextFilters, hideCompleted };
      });
    },
    []
  );

  const table = useReactTable({
    data: tableData,
    columns: columns as ColumnDef<Workflow, unknown>[],
    state: {
      columnFilters,
      columnVisibility,
      pagination,
    },
    autoResetPageIndex: false,
    enableSorting: false,
    onColumnVisibilityChange: setColumnVisibility,
    onPaginationChange: setPagination,
    onColumnFiltersChange: handleColumnFiltersChange,
    getCoreRowModel: getCoreRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
  });

  React.useEffect(() => {
    // A newer history update can precede React's search-parameter snapshot.
    if (searchParamString !== new URLSearchParams(window.location.search).toString()) {
      return;
    }

    setAppliedSearchParamString(searchParamString);
    if (writtenSearchParamString.current === searchParamString) {
      writtenSearchParamString.current = null;
      return;
    }
    writtenSearchParamString.current = null;

    const nextSearchParams = new URLSearchParams(searchParamString);
    const { columnFilters: nextFilters, hideCompleted } =
      getFilterStateFromSearchParams(nextSearchParams);
    const nextStartTime = getDateTimePartsFromSearchParam(
      nextSearchParams.get("start_time")
    );
    const nextEndTime = getDateTimePartsFromSearchParam(
      nextSearchParams.get("end_time")
    );

    setWorkflowStartDate(nextStartTime.date);
    setWorkflowStartClock(nextStartTime.time);
    setWorkflowEndDate(nextEndTime.date);
    setWorkflowEndClock(nextEndTime.time);
    setFilters((current) =>
      hideCompleted === current.hideCompleted &&
      areColumnFiltersEqual(current.columnFilters, nextFilters)
        ? current
        : { columnFilters: nextFilters, hideCompleted }
    );
  }, [searchParamString]);

  React.useEffect(() => {
    if (appliedSearchParamString != searchParamString) {
      return;
    }
    if (searchParamString == routeFilterString) {
      return;
    }
    if (searchParamString !== new URLSearchParams(window.location.search).toString()) {
      return;
    }

    // Next supports native history updates for client-only search parameters.
    // Unlike an RSC navigation, this cannot restore an older filter response.
    writtenSearchParamString.current = routeFilterString;
    window.history.replaceState(
      null,
      "",
      routeFilterString ? `${pathname}?${routeFilterString}` : pathname
    );
  }, [
    appliedSearchParamString,
    pathname,
    routeFilterString,
    searchParamString,
  ]);

  React.useEffect(() => {
    if (!didMountFilters.current) {
      didMountFilters.current = true;
      return;
    }

    resetWorkflowFetchState();
    mutate().catch(logWorkflowFetchError);
  }, [apiFilterString, mutate, resetWorkflowFetchState]);

  React.useEffect(() => {
    if (
      pendingPageIndex !== null &&
      tableData.length > pendingPageIndex * pagination.pageSize
    ) {
      setPagination((currentPagination) => ({
        ...currentPagination,
        pageIndex: pendingPageIndex,
      }));
      setPendingPageIndex(null);
    }
  }, [pagination.pageSize, pendingPageIndex, tableData.length]);

  const handleToggleHideCompleted = (checked: boolean | "indeterminate") => {
    setFilters((current) => ({ ...current, hideCompleted: checked === true }));
  };

  const handleClearFilters = () => {
    setFilters({ columnFilters: [], hideCompleted: false });
    setWorkflowStartDate("");
    setWorkflowStartClock("");
    setWorkflowEndDate("");
    setWorkflowEndClock("");
    resetWorkflowFetchState();
  };

  const handleRefresh = () => {
    mutate().catch(logWorkflowFetchError);
  };

  const handlePageSizeChange = (value: string) => {
    const pageSize = Number(value);
    if (!isWorkflowPageSize(pageSize)) {
      return;
    }

    setStoredWorkflowPageSize(pageSize);
    setPendingPageIndex(null);
    setPagination({ pageIndex: 0, pageSize });
    setSize(1).catch(logWorkflowFetchError);
  };

  const nextPageIndex = pagination.pageIndex + 1;
  const hasLoadedNextPage =
    tableData.length > nextPageIndex * pagination.pageSize;
  const hasNextPage = hasMoreData || hasLoadedNextPage;
  const totalPageCount =
    totalWorkflowCount === undefined
      ? lastWorkflowPage?.page_count ??
        (hasNextPage ? nextPageIndex + 1 : pagination.pageIndex + 1)
      : Math.ceil(totalWorkflowCount / pagination.pageSize);
  const countLoading = totalWorkflowCount === undefined && isLoading;
  const pageLabel =
    countLoading
      ? "Loading pages…"
      : totalPageCount === 0
        ? "Page 0 of 0"
        : `Page ${table.getState().pagination.pageIndex + 1} of ${totalPageCount}`;
  const displayedWorkflowCount = totalWorkflowCount ?? tableData.length;
  const workflowCountLabel = countLoading
    ? "Loading workflows…"
    : `${displayedWorkflowCount.toLocaleString()} ${displayedWorkflowCount === 1 ? "workflow" : "workflows"}`;

  const handleNextPage = () => {
    if (hasLoadedNextPage) {
      setPagination((currentPagination) => ({
        ...currentPagination,
        pageIndex: nextPageIndex,
      }));
      return;
    }

    if (hasMoreData && pendingPageIndex === null) {
      setPendingPageIndex(nextPageIndex);
      setSize((currentSize) => currentSize + 1).catch((error: unknown) => {
        logWorkflowFetchError(error);
        setPendingPageIndex(null);
      });
    }
  };

  const isFetchingNextPage = pendingPageIndex !== null;
  const completedStatusSelected = hasCompletedStatusFilter(columnFilters);
  const filters: WorkflowFilterSummaryItem[] = columnFilters
    .filter((filter) => String(filter.value ?? "").trim())
    .map((filter) => {
      const column = table.getColumn(filter.id);
      const value = String(filter.value);
      return {
        id: filter.id,
        label: column?.columnDef.meta?.columnLabel ?? filter.id,
        value: column?.columnDef.meta?.filterOptions?.find(
          (option) => option.value === value
        )?.label ?? value,
        hidden: column?.getIsVisible() === false,
        onRemove: () => setFilters((current) => ({
          ...current,
          columnFilters: current.columnFilters.filter((item) => item.id !== filter.id),
        })),
      };
    });

  if (isHideCompletedChecked) {
    filters.push({
      id: "hide-completed",
      label: "Hide completed",
      value: "On",
      onRemove: () => handleToggleHideCompleted(false),
    });
  }
  const addTimeFilter = (
    label: "Start" | "End",
    date: string,
    time: string,
    fallback: string,
    onDateChange: (value: string) => void,
    onTimeChange: (value: string) => void,
    columnId: string
  ) => {
    if (!date && !time) return;
    filters.push({
      id: `${label.toLowerCase()}-time`,
      label: `${label} Time`,
      value: date ? `${date} ${time || fallback}` : `${time} — date required`,
      applied: getIsoFromDateTimeParts(date, time, fallback) !== null,
      hidden: !table.getColumn(columnId)?.getIsVisible(),
      onRemove: () => {
        onDateChange("");
        onTimeChange("");
      },
    });
  };
  addTimeFilter(
    "Start", workflowStartDate, workflowStartClock, "00:00",
    setWorkflowStartDate, setWorkflowStartClock, "start_time"
  );
  addTimeFilter(
    "End", workflowEndDate, workflowEndClock, "23:59",
    setWorkflowEndDate, setWorkflowEndClock, "close_time"
  );
  const visibleColumns = table.getVisibleLeafColumns();
  // Preserve compact columns while giving descriptive columns the spare width.
  const minimumTableWidth = visibleColumns.reduce((width, column) => width + column.getSize(), 0);
  const growingColumnCount = visibleColumns.filter((column) => column.columnDef.meta?.grow).length;

  return (
    <PortalProvider>
      <div
        data-testid="workflow-table-card"
        className="relative mt-2 rounded-md border border-base bg-surface-raised shadow-sm"
      >
        <TableToolbar
          aria-label="Workflow filters"
          className="h-auto min-h-14 rounded-t-md border-b border-base bg-surface-raised px-3 py-2 [&>.nv-table-toolbar-content]:h-auto [&>.nv-table-toolbar-content]:[translate:none]"
        >
          <Flex className="w-full flex-wrap items-center justify-between gap-2">
            <Flex align="center" className="flex-wrap gap-2">
              <Checkbox
                ref={hideCompletedRef}
                aria-label="Hide completed workflows"
                onCheckedChange={handleToggleHideCompleted}
                checked={isHideCompletedChecked}
                disabled={completedStatusSelected && !isHideCompletedChecked}
                slotLabel="Hide completed"
              />
              <WorkflowFilterSummary filters={filters} fallbackFocusRef={hideCompletedRef} />
              <Button
                aria-label="Clear filters"
                disabled={filters.length === 0}
                onClick={handleClearFilters}
                size="small"
                kind="secondary"
              >
                Clear filters
              </Button>
            </Flex>
            <Flex align="center" className="ml-auto gap-2">
              <Button
                aria-label="Refresh workflows"
                className="gap-2"
                disabled={isValidating}
                onClick={handleRefresh}
                size="small"
                kind="secondary"
              >
                <RefreshCw
                  className={isValidating ? "animate-spin" : ""}
                  size={16}
                />
                Refresh
              </Button>
              <ColumnVisibilityMenu table={table} />
            </Flex>
          </Flex>
        </TableToolbar>
        <Table
          style={{ tableLayout: "fixed", minWidth: minimumTableWidth }}
          density="compact"
          cellHeight="dense"
          aria-label="Workflow executions"
          containerProps={{
            "data-testid": "workflow-table-scroll",
            className: "[container-type:inline-size]",
          }}
        >
          <colgroup>
            {visibleColumns.map((column) => (
              <col
                key={column.id}
                style={{
                  width: column.columnDef.meta?.grow
                    ? `calc(${column.getSize()}px + max(0px, 100cqw - ${minimumTableWidth}px) / ${growingColumnCount})`
                    : column.getSize(),
                }}
              />
            ))}
          </colgroup>
          <TableHeader className="relative z-20">
            {table.getHeaderGroups().map((headerGroup) => (
              <TableRow
                className="border-base hover:bg-transparent"
                key={headerGroup.id}
              >
                {headerGroup.headers.map((header) => {
                  return (
                    <TableHead
                      className={cn(
                        "relative z-20 border-r border-base bg-background-subtle px-3 pb-4 pt-3 align-top last:border-r-0",
                        header.column.columnDef.meta?.className
                      )}
                      key={header.id}
                    >
                      <div className="flex min-h-[4.25rem] flex-col gap-2">
                        <div className="flex min-h-8 items-center">
                          {header.isPlaceholder
                            ? null
                            : flexRender(
                              header.column.columnDef.header,
                              header.getContext()
                            )}
                        </div>
                        {header.column.getCanFilter() && (
                          <div className="max-w-sm">
                            <ColumnFilter column={header.column} />
                          </div>
                        )}
                        {header.column.id === "start_time" && (
                          <DateTimeColumnFilter
                            label="Start"
                            date={workflowStartDate}
                            time={workflowStartClock}
                            onApply={(date, time) => {
                              setWorkflowStartDate(date);
                              setWorkflowStartClock(time);
                              if (date === workflowStartDate && time === workflowStartClock) {
                                handleRefresh();
                              }
                            }}
                            fallbackTime="00:00"
                          />
                        )}
                        {header.column.id === "close_time" && (
                          <DateTimeColumnFilter
                            label="End"
                            date={workflowEndDate}
                            time={workflowEndClock}
                            onApply={(date, time) => {
                              setWorkflowEndDate(date);
                              setWorkflowEndClock(time);
                              if (date === workflowEndDate && time === workflowEndClock) {
                                handleRefresh();
                              }
                            }}
                            fallbackTime="23:59"
                          />
                        )}
                      </div>
                    </TableHead>
                  );
                })}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {isLoading &&
              table.getState().pagination.pageIndex *
              table.getState().pagination.pageSize >=
              tableData.length ? (
              <TableRow>
                <TableCell
                  colSpan={table.getVisibleLeafColumns().length}
                  className="h-24 text-center"
                >
                  <div className="flex items-center justify-center h-full">
                    <LoadingSpinner />
                  </div>
                </TableCell>
              </TableRow>
            ) : table.getRowModel().rows?.length ? (
              table.getRowModel().rows.map((row) => (
                <TableRow
                  className="group/row border-base"
                  key={row.id}
                  data-state={row.getIsSelected() && "selected"}
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell
                      className={cn(
                        "overflow-hidden border-r border-base px-3 py-1 last:border-r-0",
                        cell.column.columnDef.meta?.className
                      )}
                      key={cell.id}
                    >
                      {flexRender(
                        cell.column.columnDef.cell,
                        cell.getContext()
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell
                  colSpan={table.getVisibleLeafColumns().length}
                  className="h-24 text-center"
                >
                  No results.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <div
          data-testid="workflow-table-pagination"
          className="flex w-full flex-wrap items-center justify-between gap-3 rounded-b-md border-t border-base bg-background-subtle p-4 sm:grid sm:grid-cols-[1fr_auto_1fr]"
        >
          <div className="flex items-center gap-2">
            <NativeSelect
              aria-label="Rows per page"
              size="small"
              className="w-32"
              dismissible={false}
              value={String(table.getState().pagination.pageSize)}
              onValueChange={handlePageSizeChange}
              items={workflowPageSizeOptions.map((pageSize) => ({
                value: String(pageSize),
                children: `${pageSize} Rows`,
              }))}
            />
          </div>

          <div className="contents">
            <div className="order-last flex w-full flex-col items-center text-center sm:order-none sm:w-auto">
              <div className="text-body-regular-md">
                {pageLabel}
              </div>
              <div className="text-body-regular-sm text-secondary">
                {workflowCountLabel}
              </div>
            </div>

            <div className="flex items-center gap-2 sm:justify-self-end">
              <Button
                kind="secondary"
                size="small"
                onClick={() => table.previousPage()}
                disabled={!table.getCanPreviousPage()}
              >
                Previous
              </Button>
              <Button
                kind="secondary"
                size="small"
                onClick={handleNextPage}
                disabled={isFetchingNextPage || !hasNextPage}
              >
                {isFetchingNextPage ? "Loading..." : "Next"}
              </Button>
            </div>
          </div>
        </div>
      </div>
    </PortalProvider>
  );
}
