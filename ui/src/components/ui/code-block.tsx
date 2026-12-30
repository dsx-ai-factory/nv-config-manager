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

import { useEffect, useRef, useState } from "react";
import { useTheme } from "next-themes";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import {
  oneDark,
  oneLight,
} from "react-syntax-highlighter/dist/esm/styles/prism";
import { Check, Copy } from "lucide-react";
import {
  CodeSnippetCopyButton,
  CodeSnippetRoot,
} from "@nvidia/foundations-react-core/CodeSnippet";
import { cn } from "@/lib/utils";

interface CodeBlockProps {
  code: string;
  filename?: string;
  language?: string;
  showSummary?: boolean;
  className?: string;
}

// Function to detect language from filename extension
function detectLanguage(filename?: string, explicitLanguage?: string): string {
  if (explicitLanguage) return explicitLanguage;
  if (!filename) return "text";

  const ext = filename.split(".").pop()?.toLowerCase();

  const languageMap: Record<string, string> = {
    yaml: "yaml",
    yml: "yaml",
    json: "json",
    py: "python",
    js: "javascript",
    jsx: "jsx",
    ts: "typescript",
    tsx: "tsx",
    sh: "bash",
    bash: "bash",
    xml: "xml",
    html: "html",
    css: "css",
    md: "markdown",
    sql: "sql",
    toml: "toml",
    ini: "ini",
    conf: "nginx",
    config: "nginx",
    txt: "text",
  };

  return languageMap[ext || ""] || "text";
}

export function CodeBlock({
  code,
  filename,
  language,
  showSummary = false,
  className,
}: Readonly<CodeBlockProps>) {
  const { theme, systemTheme } = useTheme();
  const currentTheme = theme === "system" ? systemTheme : theme;
  const detectedLanguage = detectLanguage(filename, language);
  const displayedCode = showSummary ? code.replace(/\r?\n$/, "") : code;
  const lines = showSummary && code ? displayedCode.split("\n").length : 0;
  const [copied, setCopied] = useState(false);
  const copyTimeout = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );
  useEffect(() => () => clearTimeout(copyTimeout.current), []);

  return (
    <CodeSnippetRoot
      kind="block"
      copyButton="none"
      className={cn("min-w-0 bg-surface-sunken text-mono-md", className)}
    >
      {showSummary && (
        <div className="px-4 pt-4 text-body-regular-sm text-secondary">
          {lines} {lines === 1 ? "line" : "lines"}
        </div>
      )}
      <div className="absolute top-2 right-2 z-10">
        <CodeSnippetCopyButton
          value={code}
          type="button"
          kind="secondary"
          color="neutral"
          size="small"
          className="backdrop-blur-[4px]"
          aria-label={copied ? "Copied configuration" : "Copy configuration"}
          onClick={() => {
            setCopied(true);
            clearTimeout(copyTimeout.current);
            copyTimeout.current = setTimeout(() => setCopied(false), 2000);
          }}
        >
          {copied ? (
            <>
              <Check aria-hidden="true" className="h-4 w-4 mr-1" />
              Copied
            </>
          ) : (
            <>
              <Copy aria-hidden="true" className="h-4 w-4 mr-1" />
              Copy
            </>
          )}
        </CodeSnippetCopyButton>
      </div>
      <SyntaxHighlighter
        language={detectedLanguage}
        style={currentTheme === "dark" ? oneDark : oneLight}
        codeTagProps={{ style: { background: "transparent" } }}
        customStyle={{
          margin: 0,
          padding: "var(--spacing-density-xl)",
          background: "var(--background-color-surface-sunken)",
          color: "var(--text-color-primary)",
          fontFamily: "inherit",
          fontSize: "inherit",
          lineHeight: "inherit",
        }}
        lineNumberStyle={{ color: "var(--text-color-secondary)" }}
        showLineNumbers
        wrapLines
      >
        {displayedCode}
      </SyntaxHighlighter>
    </CodeSnippetRoot>
  );
}
