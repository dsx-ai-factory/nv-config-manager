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

import { Children, isValidElement, useMemo, type ReactNode } from "react";
import Markdown, { defaultUrlTransform, type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { ErrorTracebackViewer } from "@/components/error-traceback";
import { CodeBlock } from "@/components/ui/code-block";
import { sanitizeUrl } from "@/lib/utils";
import type { WorkflowStage } from "@/types/data-table.types";
import "@/styles/markdown.css";

function customUrlTransform(url: string) {
  // Allow CSV and Excel data URLs
  if (
    url.startsWith("data:text/csv") ||
    url.startsWith(
      "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
  ) {
    return url;
  }
  return sanitizeUrl(defaultUrlTransform(url));
}

function StageCodeFence({
  children,
  structuredDiff,
}: {
  children?: ReactNode;
  structuredDiff?: string;
}) {
  const codeElement = Children.toArray(children).find(
    (child) =>
      isValidElement<{ children?: ReactNode; className?: string }>(child) &&
      child.type === "code",
  );
  if (
    !isValidElement<{ children?: ReactNode; className?: string }>(
      codeElement,
    ) ||
    typeof codeElement.props.children !== "string"
  ) {
    return <pre>{children}</pre>;
  }

  const text = codeElement.props.children;
  const language = /(?:^|\s)language-([^\s]+)/.exec(
    codeElement.props.className ?? "",
  )?.[1];
  // Markdown normalizes line endings and adds a terminal fence newline. Compare
  // those forms only to identify the diff; retain its original bytes for copy.
  const matchesStructuredDiff =
    !language &&
    typeof structuredDiff === "string" &&
    text.replace(/\r\n/g, "\n").trimEnd() ===
      structuredDiff.replace(/\r\n/g, "\n").trimEnd();

  return (
    <CodeBlock
      code={matchesStructuredDiff ? structuredDiff : text}
      language={language ?? (matchesStructuredDiff ? "diff" : "text")}
    />
  );
}

export const StageOutput = ({ stage }: { stage: WorkflowStage }) => {
  const stageOutput = stage?.output as
    | { display?: string; diff?: string }
    | null
    | undefined;
  const output = stageOutput?.display;
  const structuredDiff =
    typeof stageOutput?.diff === "string" ? stageOutput.diff : undefined;
  const components = useMemo<Components>(
    () => ({
      pre: ({ children }) => (
        <StageCodeFence structuredDiff={structuredDiff}>
          {children}
        </StageCodeFence>
      ),
    }),
    [structuredDiff],
  );

  if (stage.state === "FAILED") {
    return (
      <div className="flex min-w-0 flex-col gap-density-xl">
        {output && (
          <Markdown
            className="stageMarkdown [&_.nv-code-snippet-root_pre]:border-0 [&_.nv-code-snippet-root_pre]:rounded-none"
            remarkPlugins={[remarkGfm]}
            urlTransform={customUrlTransform}
            components={components}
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
      className="stageMarkdown [&_.nv-code-snippet-root_pre]:border-0 [&_.nv-code-snippet-root_pre]:rounded-none"
      remarkPlugins={[remarkGfm]}
      urlTransform={customUrlTransform}
      components={components}
    >
      {output}
    </Markdown>
  );
};
