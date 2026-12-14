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
import {
  ModalRoot,
  ModalTrigger,
  ModalDialog,
  ModalContent,
  ModalHeading,
  ModalFooter,
  ModalCloseButton,
} from "@nvidia/foundations-react-core/Modal";
import { Text } from "@nvidia/foundations-react-core/Text";

import { cn } from "@/lib/utils";
import { useDialogStateRef } from "@/lib/dialog-state";

const DescriptionContext = React.createContext("");

function Dialog({
  children,
  ...props
}: React.ComponentProps<typeof ModalRoot>) {
  const descriptionId = React.useId();
  return (
    <ModalRoot animateOutDuration={0} {...props}>
      <DescriptionContext.Provider value={descriptionId}>
        {children}
      </DescriptionContext.Provider>
    </ModalRoot>
  );
}

const DialogTrigger = ModalTrigger;
const DialogClose = ModalCloseButton;

type DialogContentProps = Omit<
  React.ComponentPropsWithoutRef<typeof ModalContent>,
  "onSubmit"
> &
  Pick<
    React.ComponentPropsWithoutRef<typeof ModalDialog>,
    | "onEscapeKeyDown"
    | "onInteractOutside"
    | "onPointerDownOutside"
    | "onOpenAutoFocus"
    | "forceMount"
    | "closeOnClickOutside"
    | "portal"
    | "portalContainer"
  >;

const DialogContent = React.forwardRef<HTMLDivElement, DialogContentProps>(
  (
    {
      children,
      className,
      onEscapeKeyDown,
      onInteractOutside,
      onPointerDownOutside,
      onOpenAutoFocus,
      forceMount,
      closeOnClickOutside,
      portal,
      portalContainer,
      ...props
    },
    ref,
  ) => {
    const descriptionId = React.useContext(DescriptionContext);
    const dialogRef = useDialogStateRef();
    const outsideClick = React.useRef<MouseEvent | null>(null);
    const handleOutside = (event: MouseEvent) => {
      onPointerDownOutside?.(event);
      onInteractOutside?.(event);
    };
    return (
      <ModalDialog
        ref={dialogRef}
        aria-describedby={descriptionId}
        onEscapeKeyDown={onEscapeKeyDown}
        onClickCapture={(event) => {
          if (event.target !== event.currentTarget) return;
          outsideClick.current = event.nativeEvent;
          handleOutside(event.nativeEvent);
          // Kaizen 1.22 passes the native event to its outside hook but checks
          // the React event afterward. Cancel during capture so protected forms
          // cannot reach the native dismissal handler after refusing a close.
          if (event.nativeEvent.defaultPrevented) {
            event.preventDefault();
            event.stopPropagation();
          }
        }}
        onKeyDown={(event) => {
          if (event.key !== "Tab" || event.defaultPrevented) return;
          const items = Array.from(
            event.currentTarget.querySelectorAll<HTMLElement>(
              'button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],[tabindex]:not([tabindex="-1"])',
            ),
          ).filter(
            (item) => item.tabIndex >= 0 && item.getClientRects().length > 0,
          );
          const first = items[0];
          const last = items[items.length - 1];
          if (
            (!event.shiftKey && event.target === last) ||
            (event.shiftKey && event.target === first)
          ) {
            event.preventDefault();
            (event.shiftKey ? last : first)?.focus();
          }
        }}
        onInteractOutside={(event) => {
          if (outsideClick.current === event) return;
          handleOutside(event);
        }}
        onOpenAutoFocus={onOpenAutoFocus}
        forceMount={forceMount}
        closeOnClickOutside={closeOnClickOutside}
        portal={portal ?? true}
        portalContainer={portalContainer}
      >
        <ModalContent
          ref={ref}
          mobileSheet={false}
          closeButtonProps={{ type: "button", "aria-label": "Close" }}
          className={cn(
            "grid w-full max-w-lg max-h-[90vh] overflow-y-auto",
            className,
          )}
          {...props}
        >
          {children}
        </ModalContent>
      </ModalDialog>
    );
  },
);
DialogContent.displayName = "DialogContent";

function DialogHeader({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("flex flex-col gap-2 text-center sm:text-left", className)}
      {...props}
    />
  );
}
function DialogFooter({
  className,
  ...props
}: React.ComponentPropsWithoutRef<typeof ModalFooter>) {
  return (
    <ModalFooter
      className={cn("flex-col-reverse sm:flex-row", className)}
      {...props}
    />
  );
}
const DialogTitle = React.forwardRef<
  HTMLHeadingElement,
  React.ComponentPropsWithoutRef<typeof ModalHeading>
>(({ className, ...props }, ref) => (
  <ModalHeading
    ref={ref}
    className={cn("pr-8 [overflow-wrap:anywhere]", className)}
    {...props}
  />
));
DialogTitle.displayName = "DialogTitle";
const DialogDescription = React.forwardRef<
  HTMLParagraphElement,
  React.ComponentPropsWithoutRef<"p">
>(({ className, ...props }, ref) => {
  const descriptionId = React.useContext(DescriptionContext);
  return (
    <Text asChild kind="body/regular/md">
      <p
        ref={ref}
        id={descriptionId}
        className={cn("text-secondary", className)}
        {...props}
      />
    </Text>
  );
});
DialogDescription.displayName = "DialogDescription";

export {
  Dialog,
  DialogClose,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogFooter,
  DialogTitle,
  DialogDescription,
};
