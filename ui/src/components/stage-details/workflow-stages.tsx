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

import { useEffect, useState, useMemo } from "react";
import { StagesList } from "@/components/stage-details";
import { Badge } from "@/components/ui/badge";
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
  TableHead,
  TableHeader,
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
import WorkflowSummary from "@/components/stage-details/workflow-summary";
import WorkflowInputDisplay from "@/components/stage-details/workflow-input-display";
import { WorkflowClientComponentProps } from "@/types/workflow-page.types";
import { StateHistory, WorkflowStage } from "@/types/data-table.types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { LoadingSpinner } from "@/components/ui/loading-spinner";
import { useToast } from "@/components/ui/use-toast";
import {
  cn,
  handleBadgeClassName,
  sanitizeUrl,
  getInitialStage,
} from "@/lib/utils";
import { ErrorTracebackViewer } from "@/components/error-traceback";
import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Layers } from "lucide-react";
import "@/styles/markdown.css";

function getWorkflowStatusBadgeState(
  status: string
): StateHistory["state"] {
  switch (status) {
    case "RUNNING":
      return "IN_PROGRESS";
    case "COMPLETED":
      return "COMPLETE";
    case "TERMINATED":
      return "UNREACHABLE";
    case "FAILED":
      return "FAILED";
    default:
      return status as StateHistory["state"];
  }
}

const getApiConfig = async () => {
  const configResponse = await fetch('/api/config');
  return (await configResponse.json()).workflowApiUrl;
};

class WorkflowSignalError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "WorkflowSignalError";
    this.status = status;
  }
}

// The workflow API returns 409 when the workflow closed before the signal arrived.
const isClosedWorkflowError = (error: unknown) =>
  error instanceof WorkflowSignalError && error.status === 409;

const sendWorkflowSignal = async (
  workflowId: string,
  stageName: string,
  signal: string
) => {
  const apiURL = await getApiConfig();
  const response = await fetch(
    sanitizeUrl(`${apiURL}/v1/workflow/${workflowId}/${signal}/${stageName}`),
    {
      credentials: "include",
      redirect: "error",
      mode: "cors",
      method: "post",
    }
  );

  if (!response.ok) {
    throw new WorkflowSignalError(
      response.status,
      `API returned ${response.status}: ${await response.text()}`
    );
  }

  return response;
};

const terminateWorkflow = async (workflowId: string) => {
  const apiURL = await getApiConfig();
  const response = await fetch(
    sanitizeUrl(`${apiURL}/v1/workflow/${workflowId}/terminate`),
    {
      credentials: "include",
      redirect: "error",
      mode: "cors",
      method: "post",
    }
  );

  if (!response.ok) {
    throw new Error(
      `API returned ${response.status}: ${await response.text()}`
    );
  }

  return response;
};

function customUrlTransform(url: string) {
  // Allow CSV and Excel data URLs
  if (
    url.startsWith("data:text/csv") ||
    url.startsWith(
      "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
  ) {
    return url;
  }
  return sanitizeUrl(defaultUrlTransform(url));
}

const StageOutput = ({ stage }: { stage: WorkflowStage }) => {
  const stageOutput = stage?.output as { display?: string } | null | undefined;
  const output = stageOutput?.display;

  if (stage.state === "FAILED") {
    return (
      <div className="flex min-w-0 flex-col gap-density-xl">
        {output && (
          <Markdown
            className="stageMarkdown"
            remarkPlugins={[remarkGfm]}
            urlTransform={customUrlTransform}
          >
            {output}
          </Markdown>
        )}
        <ErrorTracebackViewer error={{ traceback: stage.traceback || "" }} />
      </div>
    );
  }

  if (!output) {
    return <div>No output to display</div>;
  }

  return (
    <Markdown
      className="stageMarkdown"
      remarkPlugins={[remarkGfm]}
      urlTransform={customUrlTransform}
    >
      {output}
    </Markdown>
  );
};

export const WorkflowClientComponent: React.FC<
  WorkflowClientComponentProps
> = ({ workflow, mutate }) => {
  const visibleStages = useMemo(
    () => workflow.stages.filter((stage) => stage.state !== "UNREACHABLE"),
    [workflow.stages]
  );

  const [stage, setStage] = useState<WorkflowStage | null>(
    getInitialStage(visibleStages)
  );
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isTerminating, setIsTerminating] = useState<boolean>(false);
  const [isTerminateDialogOpen, setIsTerminateDialogOpen] = useState(false);
  const [terminateOutcome, setTerminateOutcome] = useState<
    "success" | "failed" | null
  >(null);
  const [reviewedStage, setReviewedStage] = useState<string | null>(null);
  const { toast } = useToast();

  const canShowTerminate = true;
  const isTerminateEnabled =
    workflow.status === "RUNNING" && !isTerminating;

  const workflowStatusBadgeState = getWorkflowStatusBadgeState(
    workflow.status
  );

  useEffect(() => {
    setStage((currentStage) => {
      if (!currentStage) {
        return getInitialStage(visibleStages);
      }

      return (
        visibleStages.find(
          (visibleStage) => visibleStage.name === currentStage.name
        ) ?? getInitialStage(visibleStages)
      );
    });
  }, [visibleStages]);

  useEffect(() => {
    setTerminateOutcome(null);
  }, [workflow.id]);

  // Re-arm the buttons once the reviewed stage has left PENDING_APPROVAL, so a
  // later approval stage in the same workflow can be reviewed.
  useEffect(() => {
    if (reviewedStage === null) {
      return;
    }
    const reviewed = workflow.stages.find(
      (workflowStage) => workflowStage.name === reviewedStage
    );
    if (reviewed?.state !== "PENDING_APPROVAL") {
      setReviewedStage(null);
    }
  }, [workflow.stages, reviewedStage]);

  async function handleClosedWorkflow(error: unknown, action: string) {
    if (!isClosedWorkflowError(error)) {
      return false;
    }
    toast({
      variant: "destructive",
      title: `${action}: Unavailable`,
      description: "The workflow is no longer running. Showing its current state.",
    });
    await mutate?.();
    return true;
  }

  async function handleRetry() {
    try {
      setIsLoading(true);
      await sendWorkflowSignal(workflow.id, stage!.name, "retry");
      toast({
        title: "Retry: Success",
        description: "Retrying Stage",
      });
    } catch (error) {
      console.error(error);
      if (await handleClosedWorkflow(error, "Retry")) {
        return;
      }
      toast({
        variant: "destructive",
        title: "Retry: Failed",
        description: "Failed to retry stage.",
      });
    } finally {
      setIsLoading(false);
    }
  }

  async function handleApprove(stageName = stage!.name) {
    try {
      setIsLoading(true);
      await sendWorkflowSignal(workflow.id, stageName, "approve");
      toast({
        title: "Approval: Success",
        description: "Approving Stage",
      });
      setReviewedStage(stageName);
    } catch (error) {
      console.error(error);
      if (await handleClosedWorkflow(error, "Approval")) {
        return;
      }
      toast({
        variant: "destructive",
        title: "Approval: Failed",
        description: "Failed to approve stage.",
      });
    } finally {
      setIsLoading(false);
    }
  }

  async function handleReject(stageName = stage!.name) {
    try {
      setIsLoading(true);
      await sendWorkflowSignal(workflow.id, stageName, "reject");
      toast({
        title: "Rejection: Success",
        description: "Rejecting Stage.",
      });
      setReviewedStage(stageName);
    } catch (error) {
      console.error(error);
      if (await handleClosedWorkflow(error, "Rejection")) {
        return;
      }
      toast({
        variant: "destructive",
        title: "Rejection: Failed",
        description: "Failed to reject stage.",
      });
    } finally {
      setIsLoading(false);
    }
  }

  async function handleTerminate() {
    try {
      setIsTerminating(true);
      setTerminateOutcome(null);
      await terminateWorkflow(workflow.id);
      setTerminateOutcome("success");
      setIsTerminateDialogOpen(false);
      toast({
        title: "Terminate: Success",
        description: "Workflow termination requested.",
      });
      await mutate?.();
    } catch (error) {
      console.error(error);
      setTerminateOutcome("failed");
      toast({
        variant: "destructive",
        title: "Terminate: Failed",
        description: "Failed to terminate workflow.",
      });
    } finally {
      setIsTerminating(false);
    }
  }

  const handleStageFooterButtons = (
    state: StateHistory["state"]
  ): React.ReactNode => {
    if (state == "PENDING_APPROVAL") {
      const isReviewed = reviewedStage === stage?.name;
      return (
        <div className="flex flex-wrap gap-density-xl">
          <Button
            className="w-32"
            variant="approval"
            disabled={isLoading || isReviewed}
            onClick={() => handleApprove()}
          >
            {isLoading ? <LoadingSpinner /> : "Approve"}
          </Button>
          <Button
            className="w-32"
            variant="destructive"
            disabled={isLoading || isReviewed}
            onClick={() => handleReject()}
          >
            {isLoading ? <LoadingSpinner /> : "Reject"}
          </Button>
        </div>
      );
    } else if (state == "FAILED") {
      if (!stage!.retryable || workflow.status !== "RUNNING") {
        return (
          <span className="text-body-regular-md text-secondary">
            This failed stage cannot be retried.
          </span>
        );
      }
      return (
        <Button disabled={isLoading} onClick={handleRetry}>
          {isLoading ? <LoadingSpinner /> : "Retry"}
        </Button>
      );
    }
    return null;
  };

  return (
    <div className="h-screen">
      <ResizablePanelGroup className="h-full" direction="horizontal">
        <ResizablePanel defaultSize={25} className="flex flex-col">
          <div className="my-density-lg flex min-w-0 shrink-0 flex-col items-center px-density-xs">
            <h1 className="max-w-full text-center text-title-xs leading-8 [overflow-wrap:anywhere] sm:text-title-sm sm:leading-8 lg:text-title-md lg:leading-8">
              Workflow Details
            </h1>
            {workflow.workflow_type && (
              <h2 className="max-w-full text-center text-body-regular-sm leading-7 text-secondary [overflow-wrap:anywhere] sm:text-body-regular-xl sm:leading-7">
                {workflow.workflow_type}
              </h2>
            )}
            <Badge
              className={cn(
                "mt-density-lg max-w-full whitespace-normal [overflow-wrap:anywhere]",
                handleBadgeClassName(workflowStatusBadgeState)
              )}
            >
              {workflow.status}
            </Badge>
            {canShowTerminate && (
              <div className="mt-3 flex flex-col items-center gap-1">
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={!isTerminateEnabled}
                  onClick={() => setIsTerminateDialogOpen(true)}
                >
                  {isTerminating ? <LoadingSpinner /> : "Terminate"}
                </Button>
                {terminateOutcome === "success" && (
                  <span className="text-body-regular-md text-feedback-danger">
                    Workflow was successfully terminated.
                  </span>
                )}
                {terminateOutcome === "failed" && (
                  <span className="text-body-regular-md text-feedback-danger">
                    Terminate failed. Check logs for details.
                  </span>
                )}
              </div>
            )}
          </div>
          <WorkflowSummary workflow={workflow} />
          <div className="flex flex-col items-center overflow-hidden flex-1 mt-4">
            <span className="text-body-bold-lg mb-2 shrink-0">Stages</span>
            <div className="w-full overflow-y-auto">
              <StagesList
                stages={visibleStages}
                selectedStageName={stage?.name ?? null}
                handleClick={setStage}
              />
            </div>
          </div>
        </ResizablePanel>
        <ResizableHandle />
        <ResizablePanel>
          <div className="flex h-full w-full min-w-0 items-center justify-center p-density-md sm:p-density-2xl">
            {stage ? (
              <Card
                className="h-full w-full min-h-0 min-w-0 justify-start overflow-auto"
                key={stage.name}
              >
                <CardHeader className="p-6">
                  <CardTitle className="leading-6 [overflow-wrap:anywhere]">{stage.description}</CardTitle>
                  <div className="flex flex-wrap gap-density-md">
                    <Badge
                      className={handleBadgeClassName(
                        stage.state as StateHistory["state"]
                      )}
                    >
                      {stage.state}
                    </Badge>
                    {stage.requires_approval &&
                      stage.state == "PENDING_APPROVAL" && (
                        <Badge>Requires Approval</Badge>
                      )}
                  </div>
                </CardHeader>
                <CardContent className="min-w-0 px-6 text-body-regular-lg">
                  <>
                    <span className="text-body-bold-lg">Description:</span>
                    <span className="ml-2">{stage.description}</span>
                  </>
                  <Accordion type="multiple" defaultValue={["item-2"]}>
                    <AccordionItem value="item-1">
                      <AccordionTrigger>State History</AccordionTrigger>
                      <AccordionContent>
                        <Table>
                          <TableHeader>
                            <TableRow className="sr-only">
                              <TableHead>State</TableHead>
                              <TableHead>Time</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {stage.state_history.map((state, index) => (
                              <TableRow key={index}>
                                <TableCell>
                                  <Badge
                                    className={handleBadgeClassName(
                                      state.state
                                    )}
                                  >
                                    {state.state}
                                  </Badge>
                                </TableCell>
                                <TableCell>{state.time}</TableCell>
                              </TableRow>
                            ))}
                          </TableBody>
                        </Table>
                      </AccordionContent>
                    </AccordionItem>
                    <AccordionItem value="item-2">
                      <AccordionTrigger>Output</AccordionTrigger>
                      <AccordionContent>
                        <StageOutput stage={stage} />
                      </AccordionContent>
                    </AccordionItem>
                    <AccordionItem value="item-3">
                      <AccordionTrigger>Input Parameters</AccordionTrigger>
                      <AccordionContent>
                        <WorkflowInputDisplay workflow={workflow} />
                      </AccordionContent>
                    </AccordionItem>
                  </Accordion>
                </CardContent>
                <CardFooter className="px-6">
                  {handleStageFooterButtons(
                    stage.state as StateHistory["state"]
                  )}
                </CardFooter>
              </Card>
            ) : (
              <Card className="w-full h-fit">
                <CardContent className="flex flex-col items-center justify-center px-density-2xl py-density-5xl gap-density-xl">
                  <div className="rounded-full bg-background-subtle p-4">
                    <Layers className="h-8 w-8 text-secondary" />
                  </div>
                  <div className="flex flex-col gap-density-md text-center">
                    <h3 className="text-title-md text-primary">
                      No Stages Available
                    </h3>
                    <p className="text-body-regular-md text-secondary max-w-sm">
                      All workflow stages are currently unreachable.
                    </p>
                  </div>
                </CardContent>
              </Card>
            )}
          </div>
        </ResizablePanel>
      </ResizablePanelGroup>
      <Dialog open={isTerminateDialogOpen} onOpenChange={setIsTerminateDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Terminate Workflow?</DialogTitle>
            <DialogDescription>
              This will terminate {workflow.workflow_type || "this workflow"}{" "}
              <span className="text-body-semibold-md text-primary">{workflow.id}</span>.
              Current status: {workflow.status}. This action cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setIsTerminateDialogOpen(false)}
              disabled={isTerminating}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={handleTerminate}
              disabled={isTerminating}
            >
              {isTerminating ? <LoadingSpinner /> : "Terminate Workflow"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};
