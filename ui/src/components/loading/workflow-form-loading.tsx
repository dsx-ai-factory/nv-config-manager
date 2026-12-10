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
import { Skeleton } from "@/components/ui/skeleton";
import { Card, CardContent } from "@/components/ui/card";
import { PageContainer } from "@/components/layout/page-container";

export const WorkflowFormSkeleton: React.FC = () => {
  return (
    <PageContainer as="main" className="flex flex-col gap-8" aria-busy="true" aria-label="Loading workflow form">
      <div className="flex flex-col gap-2">
        <Skeleton className="h-10 w-96 max-w-full rounded-md" />
        <Skeleton className="h-[1.3125rem] w-64 max-w-full rounded-md" />
      </div>
      <Card className="w-full max-w-5xl border-base">
        <CardContent className="pt-density-xl">
          <div className="flex flex-col gap-density-2xl">
            <div className="flex flex-col gap-density-md">
              <Skeleton className="h-4 w-24 rounded-md" />{" "}
              <Skeleton className="h-10 w-full rounded-md" />
            </div>
            <Skeleton className="h-10 w-full rounded-md" />
          </div>
        </CardContent>
      </Card>
    </PageContainer>
  );
};
