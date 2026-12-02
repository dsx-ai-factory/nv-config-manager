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
import { ArrowUpDownIcon, CheckIcon, XIcon } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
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
  keywords: string[] = []
) => {
  const normalizedSearch = search.trim().toLowerCase();
  if (!normalizedSearch) return 1;

  const candidates = [value, ...keywords].map((candidate) =>
    candidate.toLowerCase()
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
    ref
  ) => {
    const [searchTerm, setSearchTerm] = React.useState<string>("");
    const [isOpen, setIsOpen] = React.useState(false);

    const handleSelect = (selectedValue: string) => {
      if (multiple) {
        const newValue = Array.isArray(value)
          ? value.includes(selectedValue)
            ? value.filter((v) => v !== selectedValue) // Remove if exists
            : [...value, selectedValue] // Add if not exists
          : [selectedValue]; // If value is not an array, create a new array with selectedValue
        onChange?.(newValue);
      } else {
        onChange?.(selectedValue);
        setIsOpen(false);
      }
    };

    const handleClear = () => {
      onChange?.(multiple ? [] : "");
    };

    const selectedLabels = options
      .filter((option) =>
        Array.isArray(value)
          ? value.includes(option.value)
          : option.value === value
      )
      .map((option) => option.key);
    const selectionLabel = selectedLabels.length
      ? `${selectedLabels.join(", ")}. Open options`
      : placeholder ?? "Open options";
    const triggerLabel = `${accessibleLabel}: ${selectionLabel}`;
    const hasSelection = Boolean(value && value.length > 0);
    const optionsId = id ? `${id}__options` : undefined;

    let selectedContent: React.ReactNode;
    if (hasSelection && multiple) {
      selectedContent = options
        .filter(
          (option) => Array.isArray(value) && value.includes(option.value)
        )
        .map((option) => (
          <span
            key={option.value}
            className="inline-flex items-center gap-1 rounded-md border py-0.5 pl-2 pr-1 text-body-regular-sm text-primary transition-colors border-base"
          >
            <span aria-hidden="true">{option.key}</span>
            <button
              type="button"
              disabled={disabled}
              aria-label={`Remove ${option.key}`}
              onClick={() => handleSelect(option.value)}
              className="pointer-events-auto flex items-center rounded-sm px-[1px] text-secondary/60 hover:bg-interaction-hover hover:text-secondary focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[var(--border-color-brand)]"
            >
              <XIcon aria-hidden="true" />
            </button>
          </span>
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
      <Popover open={isOpen} onOpenChange={setIsOpen}>
        <div
          className={cn(
            "relative flex min-h-[36px] h-full w-full cursor-pointer items-center justify-between rounded-md border border-interaction-base bg-surface-base px-3 py-1 text-body-regular-md text-primary ring-offset-[color:var(--background-color-surface-base)] transition-colors hover:bg-interaction-hover hover:text-primary",
            isOpen && "border-brand",
            disabled && "pointer-events-none opacity-50",
            className
          )}
        >
          <PopoverTrigger asChild>
            <button
              id={id}
              type="button"
              role="combobox"
              disabled={disabled}
              aria-label={triggerLabel}
              aria-controls={optionsId}
              aria-describedby={describedBy}
              aria-expanded={isOpen}
              aria-required={required || undefined}
              aria-invalid={invalid || undefined}
              className="absolute inset-0 rounded-md focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[var(--border-color-brand)] focus-visible:ring-offset-2"
            />
          </PopoverTrigger>
          <div
            className={cn(
              "pointer-events-none relative z-10 items-center gap-1 overflow-hidden text-body-regular-md",
              multiple
                ? "flex grow flex-wrap "
                : "inline-flex whitespace-nowrap"
            )}
          >
            {selectedContent}
          </div>
          <div className="pointer-events-none relative z-10 flex items-center self-stretch pl-1 text-secondary/60 hover:text-primary">
            {hasSelection ? (
              <button
                type="button"
                disabled={disabled}
                aria-label="Clear selection"
                className="pointer-events-auto flex items-center self-stretch focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[var(--border-color-brand)]"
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
        </div>
        <PopoverContent
          id={optionsId}
          className="w-[var(--radix-popover-trigger-width)] p-0"
          align="start"
        >
          <Command filter={filterOption}>
            {searchable ? (
              <div className="relative">
                <CommandInput
                  value={searchTerm}
                  onValueChange={(e) => setSearchTerm(e)}
                  ref={ref}
                  placeholder={inputPlaceholder ?? "Search..."}
                  className="h-9"
                />
                {searchTerm && (
                  <button
                    type="button"
                    aria-label="Clear search"
                    className="absolute inset-y-0 right-0 flex cursor-pointer items-center pr-3 text-secondary hover:text-primary"
                    onClick={() => setSearchTerm("")}
                  >
                    <XIcon className="size-4" aria-hidden="true" />
                  </button>
                )}
              </div>
            ) : null}

            <CommandList className="max-h-64">
              <CommandEmpty>
                {emptyPlaceholder ?? "No results found."}
              </CommandEmpty>
              <CommandGroup>
                {options?.map((option) => {
                  const isSelected =
                    Array.isArray(value) && value.includes(option.value);
                  return (
                    <CommandItem
                      key={option.value}
                      value={option.value}
                      keywords={[option.key, option.description ?? ""]}
                      onSelect={() => handleSelect(option.value)}
                    >
                      {multiple && (
                        <div
                          className={cn(
                            "mr-2 flex h-4 w-4 items-center justify-center rounded-sm border border-brand",
                            isSelected
                              ? "bg-interaction-primary-base text-accent-black"
                              : "opacity-50 [&_svg]:invisible"
                          )}
                        >
                          <CheckIcon />
                        </div>
                      )}
                      <span className="flex min-w-0 flex-col">
                        <span>{option.key}</span>
                        {option.description ? (
                          <span className="text-body-regular-sm text-secondary">
                            {option.description}
                          </span>
                        ) : null}
                      </span>
                      {!multiple && option.value === value && (
                        <CheckIcon
                          className={cn(
                            "ml-auto",
                            option.value === value ? "opacity-100" : "opacity-0"
                          )}
                        />
                      )}
                    </CommandItem>
                  );
                })}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
    );
  }
);

SelectBox.displayName = "SelectBox";

export { SelectBox };
