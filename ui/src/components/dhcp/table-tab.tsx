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

import { useCallback, useEffect, useRef } from "react";
import { RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableHeader } from "@/components/ui/table";
import { TabsContent } from "@/components/ui/tabs";

/** Request and pagination state shared by each DHCP collection. */
export interface TableTabStatusProps {
  readonly error: unknown;
  readonly hasMore: boolean;
  readonly isLoading: boolean;
  readonly isValidating: boolean;
  readonly loadMore: () => Promise<unknown>;
}

interface InfiniteScrollStatusProps {
  readonly completeLabel?: string;
  readonly hasMore: boolean;
  readonly hasLoadError?: boolean;
  readonly isValidating: boolean;
  readonly itemCount: number;
  readonly loadErrorMessage?: string;
  readonly onLoadMore: () => Promise<unknown>;
  readonly resourceLabel: string;
  readonly totalCount?: number;
}

interface TableTabProps extends TableTabStatusProps {
  readonly children: React.ReactNode;
  readonly completeLabel?: string;
  readonly emptyMessage: string;
  readonly errorMessage: string;
  readonly headers: React.ReactNode;
  readonly itemCount: number;
  readonly resourceLabel: string;
  readonly totalCount?: number;
  readonly value: string;
}

/** Render a consistent empty state for a dashboard tab. */
function EmptyState({ message }: Readonly<{ message: string }>) {
  return (
    <div className="flex min-h-32 items-center justify-center rounded-md border border-dashed p-6 text-body-regular-md text-secondary border-base">
      {message}
    </div>
  );
}

/** Render a compact loading state for a lazily fetched dashboard tab. */
function CollectionLoading() {
  return (
    <div className="flex flex-col gap-density-lg rounded-md border border-base p-density-xl">
      {[0, 1, 2].map((item) => (
        <Skeleton key={item} className="h-10 w-full" />
      ))}
    </div>
  );
}

/** Build the pagination status without nested conditionals or templates. */
function getInfiniteScrollSummary({
  completeLabel,
  hasMore,
  itemCount,
  resourceLabel,
  totalCount,
}: Pick<
  InfiniteScrollStatusProps,
  "completeLabel" | "hasMore" | "itemCount" | "resourceLabel" | "totalCount"
>): string {
  const loadedCount = itemCount.toLocaleString();
  if (totalCount !== undefined) {
    return `Loaded ${loadedCount} of ${totalCount.toLocaleString()} ${resourceLabel}`;
  }

  const loadedSummary = `Loaded ${loadedCount} ${resourceLabel}`;
  if (hasMore) return loadedSummary;

  const completionSummary = completeLabel ?? `All ${resourceLabel} loaded`;
  return `${loadedSummary} · ${completionSummary}`;
}

/** Load the next cursor page when the shared collection footer enters view. */
function InfiniteScrollStatus({
  completeLabel,
  hasMore,
  hasLoadError = false,
  isValidating,
  itemCount,
  loadErrorMessage,
  onLoadMore,
  resourceLabel,
  totalCount,
}: InfiniteScrollStatusProps) {
  const sentinelRef = useRef<HTMLOutputElement | null>(null);
  const loadRequestedRef = useRef(false);

  const requestLoadMore = useCallback(() => {
    if (loadRequestedRef.current) return;
    loadRequestedRef.current = true;
    onLoadMore().then(
      () => {
        loadRequestedRef.current = false;
      },
      () => {
        loadRequestedRef.current = true;
      },
    );
  }, [onLoadMore]);

  const requestLoadMoreManually = useCallback(() => {
    loadRequestedRef.current = false;
    requestLoadMore();
  }, [requestLoadMore]);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (
      !sentinel ||
      !hasMore ||
      hasLoadError ||
      isValidating ||
      typeof IntersectionObserver === "undefined"
    ) {
      return;
    }

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return;
        requestLoadMore();
      },
      { rootMargin: "200px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasLoadError, hasMore, isValidating, requestLoadMore]);

  if (itemCount === 0) return null;

  const summary = getInfiniteScrollSummary({
    completeLabel,
    hasMore,
    itemCount,
    resourceLabel,
    totalCount,
  });

  return (
    <output
      ref={sentinelRef}
      aria-live="polite"
      className="mt-4 block border-t pt-4 text-center text-body-regular-md border-base"
    >
      <span className="block text-body-regular-sm text-secondary">
        {summary}
      </span>
      {loadErrorMessage && (
        <span className="mt-1 block text-body-regular-sm text-feedback-danger">
          {loadErrorMessage}
        </span>
      )}
      {hasMore && (
        <Button
          className="mt-2"
          variant="ghost"
          size="sm"
          aria-label={`Load more ${resourceLabel}`}
          onClick={requestLoadMoreManually}
          disabled={isValidating}
        >
          {isValidating && <RefreshCw className="mr-2 h-4 w-4 animate-spin" />}
          {isValidating ? "Loading more" : "Load more"}
        </Button>
      )}
    </output>
  );
}

/** Share collection states, table layout, and cursor pagination across DHCP tabs. */
export function TableTab({
  children,
  completeLabel,
  emptyMessage,
  error,
  errorMessage,
  hasMore,
  headers,
  isLoading,
  isValidating,
  itemCount,
  loadMore,
  resourceLabel,
  totalCount,
  value,
}: TableTabProps) {
  let content: React.ReactNode;
  if (isLoading) {
    content = <CollectionLoading />;
  } else if (itemCount === 0) {
    content = <EmptyState message={error ? errorMessage : emptyMessage} />;
  } else {
    content = (
      <Table>
        <TableHeader>{headers}</TableHeader>
        <TableBody>{children}</TableBody>
      </Table>
    );
  }

  return (
    <TabsContent value={value} className="mt-4">
      {content}
      <InfiniteScrollStatus
        completeLabel={completeLabel}
        hasMore={hasMore}
        hasLoadError={Boolean(error)}
        isValidating={isValidating}
        itemCount={itemCount}
        loadErrorMessage={error ? errorMessage : undefined}
        onLoadMore={loadMore}
        resourceLabel={resourceLabel}
        totalCount={totalCount}
      />
    </TabsContent>
  );
}
