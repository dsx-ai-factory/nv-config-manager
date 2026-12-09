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
import { createPortal } from "react-dom";

import {
  Toast,
  ToastClose,
  ToastDescription,
  ToastProvider,
  ToastTitle,
  ToastViewport,
} from "@/components/ui/toast";
import { useToast } from "@/components/ui/use-toast";
import { NotificationHeader } from "@nvidia/foundations-react-core/Notification";

export function Toaster() {
  const { toasts } = useToast();
  const [portalHost, setPortalHost] = React.useState<HTMLDivElement | null>(
    null,
  );
  const [modalActive, setModalActive] = React.useState(false);
  const [announcement, setAnnouncement] = React.useState("");
  const activeToast = toasts.find((item) => item.open);
  const activeToastId = activeToast?.id;

  React.useLayoutEffect(() => {
    const host = document.createElement("div");
    host.setAttribute("data-toast-portal", "");
    const relocate = () => {
      const dialogs = document.querySelectorAll<HTMLDialogElement>(
        'dialog[open][aria-modal="true"]',
      );
      const target = dialogs.item(dialogs.length - 1) ?? document.body;
      if (host.parentElement !== target) target.appendChild(host);
      setModalActive(target !== document.body);
    };
    relocate();
    const observer = new MutationObserver(relocate);
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["open", "aria-modal"],
    });
    setPortalHost(host);
    return () => {
      observer.disconnect();
      host.remove();
    };
  }, []);

  React.useEffect(() => {
    setAnnouncement("");
    if (!portalHost || !modalActive || !activeToastId) return;
    // Radix's own announcer portals to document.body, which is inert while a
    // native modal is open. Mirror only its plain message text inside the
    // dialog, after the empty live region has mounted; retain the brief lifetime.
    const announce = setTimeout(() => {
      const message = Array.from(
        portalHost.querySelectorAll<HTMLElement>(
          '[data-state="open"] .nv-notification-heading, [data-state="open"] .nv-notification-subheading, [data-state="open"] [data-radix-toast-announce-alt]',
        ),
      )
        .map(
          (element) =>
            element.getAttribute("data-radix-toast-announce-alt") ??
            element.textContent?.trim(),
        )
        .filter(Boolean)
        .join(" ");
      if (message) setAnnouncement(`Notification ${message}`);
    }, 50);
    const remove = setTimeout(() => setAnnouncement(""), 1000);
    return () => {
      clearTimeout(announce);
      clearTimeout(remove);
    };
  }, [portalHost, modalActive, activeToastId]);

  if (!portalHost) return null;

  // A stable host preserves Radix's remaining timer and keyboard state while
  // moving feedback into the active native dialog, where it stays interactive.
  return createPortal(
    <div
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        // Run after the toast's own cancellable Escape handler. Consume the key
        // here so its native default cannot also cancel a containing <dialog>.
        event.preventDefault();
        event.stopPropagation();
      }}
    >
      <ToastProvider>
        {toasts.map(function ({ id, title, description, action, ...props }) {
          return (
            <Toast key={id} {...props}>
              <NotificationHeader className="min-w-0 flex-1 gap-1">
                {title && <ToastTitle>{title}</ToastTitle>}
                {description && (
                  <ToastDescription>{description}</ToastDescription>
                )}
              </NotificationHeader>
              {action}
              <ToastClose />
            </Toast>
          );
        })}
        <ToastViewport />
        {modalActive && (
          <span
            role="status"
            aria-live={
              activeToast?.type === "background" ? "polite" : "assertive"
            }
            aria-atomic="true"
            className="sr-only"
          >
            {announcement}
          </span>
        )}
      </ToastProvider>
    </div>,
    portalHost,
  );
}
