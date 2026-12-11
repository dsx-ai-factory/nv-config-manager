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
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";
import {
  Table,
  TableBody,
  TableCell,
  TableRow,
} from "@/components/ui/table";
import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { Skeleton } from "@/components/ui/skeleton";
import { PageHeader } from "@/components/layout/page-header";
import {
  WorkflowDetailFrame,
  workflowStagesDefaultSize,
} from "@/components/stage-details/workflow-detail-frame";

const SkeletonDataTable = () => {
  const rows = ["row-1", "row-2", "row-3", "row-4", "row-5"];

  return (
    <Table aria-hidden="true">
      <TableBody>
        {rows.map((row) => (
          <TableRow key={row}>
            <TableCell>
              <Skeleton className="h-5 w-40 mx-auto" />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
};

const WorkflowLoadingPage = () => {
  return (
    <WorkflowDetailFrame>
      <PageHeader title="Workflow details" description={<Skeleton className="h-5 w-48 max-w-full" />} descriptionAs="div" />
      {/* The route fallback and page loading tree must share panel identities during hydration. */}
      <ResizablePanelGroup id="workflow-loading-panels" className="min-h-0 flex-1" orientation="horizontal">
        <ResizablePanel id="workflow-loading-stages" value="stages" aria-label="Workflow stages" defaultSize={workflowStagesDefaultSize} minSize="200px">
          <h2 className="mb-2 px-density-xs text-body-bold-lg sm:px-density-xl">Stages</h2>
          <SkeletonDataTable />
        </ResizablePanel>
        <ResizableHandle id="workflow-loading-resize" />
        <ResizablePanel id="workflow-loading-details" value="details" aria-label="Stage details" minSize="240px">
          <div className="flex w-full h-full min-w-0 items-center justify-center pl-6 [[data-stacked]_&]:pl-0 [[data-stacked]_&]:pt-4">
            <Card className="w-full h-full min-h-0 justify-start overflow-auto">
              <CardHeader>
                <CardTitle>
                  <Skeleton className="h-6 w-40" />
                </CardTitle>
                <div className="flex gap-density-md">
                  <Skeleton className="h-6 w-20" />{" "}
                  <Skeleton className="h-6 w-32" />
                </div>
              </CardHeader>
              <CardContent>
                <>
                  <Skeleton className="h-5 w-24" />{" "}
                  <Skeleton className="h-5 w-full mt-2" />
                </>
                <Accordion type="multiple">
                  <AccordionItem id="workflow-loading-output" value="item-1">
                    <AccordionTrigger>
                      <Skeleton className="h-6 w-40" />
                    </AccordionTrigger>
                    <AccordionContent>
                      <Table aria-hidden="true">
                        <TableBody>
                          {["metadata", "inputs", "outputs"].map((row) => (
                            <TableRow key={row}>
                              <TableCell>
                                <Skeleton className="h-5 w-20" />
                              </TableCell>
                              <TableCell>
                                <Skeleton className="h-5 w-32" />
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </AccordionContent>
                  </AccordionItem>
                  <AccordionItem id="workflow-loading-input" value="item-2">
                    <AccordionTrigger>
                      <Skeleton className="h-6 w-20" />
                    </AccordionTrigger>
                    <AccordionContent>
                      <Skeleton className="h-5 w-full" />
                    </AccordionContent>
                  </AccordionItem>
                </Accordion>
              </CardContent>
              <CardFooter>
                <Skeleton className="h-10 w-32" />
                {" "}
              </CardFooter>
            </Card>
          </div>
        </ResizablePanel>
      </ResizablePanelGroup>
    </WorkflowDetailFrame>
  );
};

export default WorkflowLoadingPage;
