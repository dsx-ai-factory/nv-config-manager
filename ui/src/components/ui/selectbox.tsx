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
// NOTE: Component from https://github.com/shadcn-ui/ui/issues/927#issuecomment-2272458201
"use client";

import { InputShell } from "@nvidia/foundations-react-core/InputShell";
import {
  ComboboxRoot,
  ComboboxListbox,
  ComboboxItem,
  useComboboxContext,
} from "@nvidia/foundations-react-core/Combobox";
import { Tag } from "@nvidia/foundations-react-core/Tag";
import { TextInput } from "@nvidia/foundations-react-core/TextInput";
import { ArrowUpDownIcon, Search, XIcon } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";

interface Option {
  value: string;
  key: string;
  description?: string;
}

interface SelectBoxProps {
  id?: string;
  accessibleLabel: string;
  options: Option[];
  value?: string[] | string;
  onChange?: (values: string[] | string) => void;
  placeholder?: string;
  inputPlaceholder?: string;
  emptyPlaceholder?: string;
  className?: string;
  multiple?: boolean;
  disabled?: boolean;
  searchable?: boolean;
  describedBy?: string;
  required?: boolean;
  invalid?: boolean;
}

const filterOption = (
  value: string,
  search: string,
  keywords: string[] = [],
) => {
  const normalizedSearch = search.trim().toLowerCase();
  if (!normalizedSearch) return 1;

  const candidates = [value, ...keywords].map((candidate) =>
    candidate.toLowerCase(),
  );

  if (candidates.includes(normalizedSearch)) return 1;
  if (candidates.some((candidate) => candidate.startsWith(normalizedSearch))) {
    return 0.75;
  }
  if (candidates.some((candidate) => candidate.includes(normalizedSearch))) {
    return 0.5;
  }

  return 0;
};

type SelectBoxOptionsProps = Pick<
  SelectBoxProps,
  | "accessibleLabel"
  | "options"
  | "searchable"
  | "inputPlaceholder"
  | "emptyPlaceholder"
> & {
  listId: string;
  searchTerm: string;
  setSearchTerm: (value: string) => void;
};

// Keep chosen options independent from the keyboard-active option.
const SelectBoxOptions = React.forwardRef<
  HTMLInputElement,
  SelectBoxOptionsProps
>(
  (
    {
      accessibleLabel,
      options,
      searchable,
      inputPlaceholder,
      emptyPlaceholder,
      listId,
      searchTerm,
      setSearchTerm,
    },
    ref,
  ) => {
    const {
      activeDescendantId,
      handleVirtualFocusKeyDown,
      listboxRef,
      disabled,
    } = useComboboxContext();
    const filteredOptions = options
      .map((option) => ({
        option,
        rank: filterOption(option.value, searchable ? searchTerm : "", [
          option.key,
          option.description ?? "",
        ]),
      }))
      .filter(({ rank }) => rank > 0)
      .sort((a, b) => b.rank - a.rank);
    const onKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
      if (
        event.defaultPrevented ||
        disabled ||
        event.nativeEvent.isComposing ||
        event.nativeEvent.keyCode === 229
      )
        return;
      // Other controls, such as Clear search, keep their native keyboard action.
      if (
        event.target !== listboxRef.current &&
        !(event.target instanceof HTMLInputElement)
      )
        return;
      if (event.key === "Enter" || (!searchable && event.key === " ")) {
        event.preventDefault();
        const listbox = listboxRef.current;
        const active = activeDescendantId
          ? document.getElementById(activeDescendantId)
          : null;
        const enabledOption = '[role="option"]:not([disabled]):not([aria-disabled="true"])';
        const target =
          active && listbox?.contains(active) && active.matches(enabledOption)
            ? active
            : listbox?.querySelector<HTMLElement>(enabledOption);
        target?.click();
      } else {
        handleVirtualFocusKeyDown(event);
      }
    };

    return (
      <div onKeyDown={onKeyDown}>
        {searchable ? (
          <div className="relative">
            <TextInput
              ref={ref}
              kind="floating"
              className="rounded-none border-b border-base"
              dismissible={false}
              slotStart={<Search className="size-4" aria-hidden="true" />}
              attributes={{
                Input: {
                  role: "combobox",
                  "aria-label": `Search ${accessibleLabel}`,
                  "aria-controls": listId,
                  "aria-expanded": true,
                  "aria-autocomplete": "list",
                  "aria-activedescendant": activeDescendantId,
                  disabled,
                  placeholder: inputPlaceholder ?? "Search...",
                  value: searchTerm,
                  onChange: (event) => setSearchTerm(event.target.value),
                  className: "pr-8",
                },
              }}
            />
            {searchTerm ? (
              <button
                type="button"
                aria-label="Clear search"
                disabled={disabled}
                className="absolute inset-y-0 right-0 flex cursor-pointer items-center pr-3 text-secondary hover:text-primary"
                onClick={() => setSearchTerm("")}
              >
                <XIcon className="size-4" aria-hidden="true" />
              </button>
            ) : null}
          </div>
        ) : null}
        <ComboboxListbox
          id={listId}
          aria-label={accessibleLabel}
          aria-activedescendant={!searchable ? activeDescendantId : undefined}
          tabIndex={searchable ? -1 : 0}
          className="max-h-64 overflow-y-auto"
          filterMatchFn="disable"
          data-empty-message={undefined}
        >
          {filteredOptions.length === 0 ? (
            <div className="p-3 text-center text-body-regular-md text-placeholder">
              {emptyPlaceholder ?? "No results found."}
            </div>
          ) : (
            filteredOptions.map(({ option }) => (
              <ComboboxItem
                key={option.value}
                value={option.value}
                filterValue={option.key}
              >
                <span className="flex flex-col">
                  <span>{option.key}</span>
                  {option.description ? (
                    <span className="text-secondary">{option.description}</span>
                  ) : null}
                </span>
              </ComboboxItem>
            ))
          )}
        </ComboboxListbox>
      </div>
    );
  },
);
SelectBoxOptions.displayName = "SelectBoxOptions";

const SelectBox = React.forwardRef<HTMLInputElement, SelectBoxProps>(
  (
    {
      accessibleLabel,
      inputPlaceholder,
      emptyPlaceholder,
      placeholder,
      className,
      options,
      value,
      onChange,
      multiple,
      disabled,
      searchable = true,
      id,
      describedBy,
      required,
      invalid,
    },
    ref,
  ) => {
    const [searchTerm, setSearchTerm] = React.useState<string>("");
    const [isOpen, setIsOpen] = React.useState(false);
    const generatedId = React.useId();
    const open = isOpen && !disabled;
    React.useEffect(() => {
      if (disabled) setIsOpen(false);
    }, [disabled]);
    const changeSelection = (next: string | string[]) => {
      if (!disabled) onChange?.(next);
    };

    const handleSelect = (selectedValue: string) => {
      if (disabled) return;
      if (multiple) {
        const newValue = Array.isArray(value)
          ? value.includes(selectedValue)
            ? value.filter((v) => v !== selectedValue) // Remove if exists
            : [...value, selectedValue] // Add if not exists
          : [selectedValue]; // If value is not an array, create a new array with selectedValue
        changeSelection(newValue);
      } else {
        changeSelection(selectedValue);
        setIsOpen(false);
      }
    };

    const handleClear = () => {
      changeSelection(multiple ? [] : "");
    };

    const selectedLabels = options
      .filter((option) =>
        Array.isArray(value)
          ? value.includes(option.value)
          : option.value === value,
      )
      .map((option) => option.key);
    const selectionLabel = selectedLabels.length
      ? `${selectedLabels.join(", ")}. Open options`
      : (placeholder ?? "Open options");
    const triggerLabel = `${accessibleLabel}: ${selectionLabel}`;
    const hasSelection = Boolean(value && value.length > 0);
    const optionsId = `${id ?? generatedId}__options`;

    let selectedContent: React.ReactNode;
    if (hasSelection && multiple) {
      selectedContent = options
        .filter(
          (option) => Array.isArray(value) && value.includes(option.value),
        )
        .map((option) => (
          <Tag
            asChild
            key={option.value}
            color="gray"
            kind="outline"
            density="compact"
          >
            <span>
              <span aria-hidden="true">{option.key}</span>
              <button
                type="button"
                disabled={disabled}
                aria-label={`Remove ${option.key}`}
                onClick={() => handleSelect(option.value)}
                className="pointer-events-auto flex items-center rounded-sm px-[1px] text-secondary hover:bg-interaction-hover hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--nv-focus-outline-color,var(--text-color-primary))]"
              >
                <XIcon aria-hidden="true" />
              </button>
            </span>
          </Tag>
        ));
    } else if (hasSelection) {
      selectedContent = (
        <span aria-hidden="true">
          {options.find((option) => option.value === value)?.key}
        </span>
      );
    } else {
      selectedContent = (
        <span className="mr-auto text-secondary" aria-hidden="true">
          {placeholder}
        </span>
      );
    }

    return (
      <ComboboxRoot
        {...(multiple
          ? {
              multiple: true as const,
              value: Array.isArray(value) ? value : [],
              onValueChange: changeSelection,
            }
          : {
              multiple: false as const,
              value: typeof value === "string" ? value : "",
              onValueChange: changeSelection,
            })}
        disabled={disabled}
        open={open}
        onOpenChange={(next) => setIsOpen(next && !disabled)}
        // Preserve the separate search when native items request a text reset.
        inputValue={searchTerm}
      >
        <Popover
          open={open}
          onOpenChange={(next) => setIsOpen(next && !disabled)}
        >
          <InputShell
            disableFocusRedirect
            data-disabled={disabled || undefined}
            className={cn("nv-selectbox relative justify-between", className)}
          >
            <PopoverTrigger asChild>
              <button
                id={id}
                data-input-slot=""
                data-status={invalid ? "error" : undefined}
                type="button"
                role="combobox"
                disabled={disabled}
                aria-label={triggerLabel}
                aria-controls={optionsId}
                aria-haspopup="listbox"
                aria-describedby={describedBy}
                aria-expanded={open}
                aria-required={required || undefined}
                aria-invalid={invalid || undefined}
                className="absolute inset-0 rounded-md"
              />
            </PopoverTrigger>
            <div
              className={cn(
                "pointer-events-none relative z-10 min-w-0 items-center gap-1 overflow-hidden pl-[var(--nv-input-padding)]",
                multiple
                  ? "flex grow flex-wrap "
                  : "inline-flex whitespace-nowrap",
              )}
            >
              {selectedContent}
            </div>
            <div className="pointer-events-none relative z-10 flex shrink-0 items-center self-stretch pl-1 text-secondary hover:text-primary">
              {hasSelection ? (
                <button
                  type="button"
                  disabled={disabled}
                  aria-label="Clear selection"
                  className="pointer-events-auto flex items-center self-stretch focus-visible:outline-2 focus-visible:outline-[var(--nv-focus-outline-color,var(--text-color-primary))]"
                  onClick={handleClear}
                >
                  <XIcon className="size-4" aria-hidden="true" />
                </button>
              ) : (
                <div
                  className="flex items-center self-stretch"
                  aria-hidden="true"
                >
                  <ArrowUpDownIcon className="size-4" />
                </div>
              )}
            </div>
          </InputShell>
          <PopoverContent
            className="w-[var(--nvcm-popover-trigger-width)] p-0"
            align="start"
          >
            <SelectBoxOptions
              ref={ref}
              accessibleLabel={accessibleLabel}
              options={options}
              searchable={searchable}
              inputPlaceholder={inputPlaceholder}
              emptyPlaceholder={emptyPlaceholder}
              listId={optionsId}
              searchTerm={searchTerm}
              setSearchTerm={setSearchTerm}
            />
          </PopoverContent>
        </Popover>
      </ComboboxRoot>
    );
  },
);

SelectBox.displayName = "SelectBox";

export { SelectBox };
