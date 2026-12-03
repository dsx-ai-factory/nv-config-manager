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

import { useState } from "react";
import { useTheme } from "next-themes";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneDark, oneLight } from "react-syntax-highlighter/dist/esm/styles/prism";
import { CodeSnippetRoot } from "@nvidia/foundations-react-core/CodeSnippet";
import { Button } from "@/components/ui/button";
import { Check, Copy } from "lucide-react";

interface CodeBlockProps {
  code: string;
  filename?: string;
  language?: string;
}

// Function to detect language from filename extension
function detectLanguage(filename?: string, explicitLanguage?: string): string {
  if (explicitLanguage) return explicitLanguage;
  if (!filename) return "text";
  
  const ext = filename.split('.').pop()?.toLowerCase();
  
  const languageMap: Record<string, string> = {
    'yaml': 'yaml',
    'yml': 'yaml',
    'json': 'json',
    'py': 'python',
    'js': 'javascript',
    'jsx': 'jsx',
    'ts': 'typescript',
    'tsx': 'tsx',
    'sh': 'bash',
    'bash': 'bash',
    'xml': 'xml',
    'html': 'html',
    'css': 'css',
    'md': 'markdown',
    'sql': 'sql',
    'toml': 'toml',
    'ini': 'ini',
    'conf': 'nginx',
    'config': 'nginx',
    'txt': 'text',
  };
  
  return languageMap[ext || ''] || 'text';
}

export function CodeBlock({
  code,
  filename,
  language,
}: Readonly<CodeBlockProps>) {
  const { theme, systemTheme } = useTheme();
  const currentTheme = theme === "system" ? systemTheme : theme;
  const detectedLanguage = detectLanguage(filename, language);
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (err) {
      console.error('Failed to copy:', err);
    }
  };
  
  return (
    <CodeSnippetRoot kind="block" copyButton="none" className="min-w-0 bg-surface-sunken text-mono-md">
      <div className="absolute top-2 right-2 z-10">
        <Button
          variant="outline"
          size="sm"
          onClick={handleCopy}
          className="backdrop-blur-[4px]"
        >
          {copied ? (
            <>
              <Check className="h-4 w-4 mr-1" />
              Copied
            </>
          ) : (
            <>
              <Copy className="h-4 w-4 mr-1" />
              Copy
            </>
          )}
        </Button>
      </div>
      <SyntaxHighlighter
        language={detectedLanguage}
        style={currentTheme === "dark" ? oneDark : oneLight}
        codeTagProps={{ style: { background: 'transparent' } }}
        customStyle={{
          margin: 0,
          padding: 'var(--spacing-density-xl)',
          background: 'var(--background-color-surface-sunken)',
          color: 'var(--text-color-primary)',
          fontFamily: 'inherit',
          fontSize: 'inherit',
          lineHeight: 'inherit',
        }}
        lineNumberStyle={{ color: 'var(--text-color-secondary)' }}
        showLineNumbers
        wrapLines
      >
        {code}
      </SyntaxHighlighter>
    </CodeSnippetRoot>
  );
}
