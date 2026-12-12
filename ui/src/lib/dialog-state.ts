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

const listeners = new Set<() => void>();

function notify() {
  listeners.forEach((listener) => listener());
}

export function subscribeDialogState(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useDialogStateRef() {
  const observer = React.useRef<MutationObserver | null>(null);
  return React.useCallback((dialog: HTMLDialogElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    if (dialog) {
      observer.current = new MutationObserver(notify);
      observer.current.observe(dialog, {
        attributes: true,
        attributeFilter: ["open", "aria-modal"],
      });
    }
    // Ref callbacks run during commit. Notify after native modal effects and
    // removals finish so subscribers see the final connected dialog elements.
    queueMicrotask(notify);
  }, []);
}
