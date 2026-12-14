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

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AnimatedChevron } from "@nvidia/foundations-react-core/AnimatedChevron";
import { Button } from "@nvidia/foundations-react-core/Button";
import {
  DatePickerInput,
  DatePickerNativeFallback,
  DatePickerRoot,
  DatePickerTestIds,
} from "@nvidia/foundations-react-core/DatePicker";
import { Flex } from "@nvidia/foundations-react-core/Flex";
import { FormField } from "@nvidia/foundations-react-core/FormField";
import { InputShell } from "@nvidia/foundations-react-core/InputShell";
import { PopoverContent, PopoverRoot, PopoverTrigger } from "@nvidia/foundations-react-core/Popover";
import { TimeInput } from "@nvidia/foundations-react-core/TimeInput";

import { usePopoverPosition } from "@/hooks/usePopoverPosition";
import { DateFilterCalendar } from "@/components/data-table/date-filter-calendar";
import { cn } from "@/lib/utils";

const parseLocalDate = (value: string): Date | undefined => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return undefined;

  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(0);
  date.setFullYear(year, month - 1, day);
  date.setHours(0, 0, 0, 0);

  return date.getFullYear() === year && date.getMonth() === month - 1 && date.getDate() === day
    ? date
    : undefined;
};

const formatLocalDate = (date: Date): string => {
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${String(date.getFullYear()).padStart(4, "0")}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};

const formatSummary = (date: string, time: string, localize: boolean): string => {
  const day = parseLocalDate(date);
  const match = /^(\d{2}):(\d{2})/.exec(time);
  if (!localize || !day || !match) return `${date} ${time}`;

  day.setHours(Number(match[1]), Number(match[2]));
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(day);
};

interface DateTimeColumnFilterProps {
  label: "Start" | "End";
  date: string;
  time: string;
  onApply: (date: string, time: string) => void;
  fallbackTime: string;
}

export function DateTimeColumnFilter({
  label,
  date,
  time,
  onApply,
  fallbackTime,
}: DateTimeColumnFilterProps) {
  const [draft, setDraft] = useState({ date, time });
  const [editing, setEditing] = useState(false);
  const [invalidDate, setInvalidDate] = useState(false);
  const [incompleteDate, setIncompleteDate] = useState(false);
  const [pickerRevision, setPickerRevision] = useState(0);
  const selectedDate = useMemo(() => parseLocalDate(draft.date), [draft.date]);
  const hasDate = parseLocalDate(date) !== undefined;
  const hasDraftDate = selectedDate !== undefined;
  const [open, setOpen] = useState(false);
  const [timeZone, setTimeZone] = useState("");
  const triggerRef = useRef<HTMLButtonElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const nativeInputRef = useRef<HTMLInputElement>(null);
  const restoreFocusRef = useRef(false);
  const focusDateInputRef = useRef(false);
  const summaryId = useId();
  const timeZoneHintId = useId();
  const invalidDateId = useId();
  // Locale formatting is deferred until mount so server and client markup agree.
  const summary = hasDate ? formatSummary(date, time || fallbackTime, timeZone !== "") : "Any time";
  const popoverStyle = usePopoverPosition({
    open, triggerRef, contentRef, align: "start", constrainToViewport: true,
  });

  useEffect(() => {
    setTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone);
  }, []);

  useEffect(() => {
    setDraft({ date, time: time || (date ? fallbackTime : "") });
    setEditing(false);
    setInvalidDate(false);
    setIncompleteDate(false);
  }, [date, time, fallbackTime]);

  const handleOpenChange = (nextOpen: boolean) => {
    if (nextOpen) {
      setDraft({ date, time: time || (date ? fallbackTime : "") });
      setEditing(false);
      setInvalidDate(false);
      setIncompleteDate(false);
    }
    setOpen(nextOpen);
  };

  const updateDraftDate = (nextDate: string) => {
    setDraft((current) => ({ date: nextDate, time: nextDate ? current.time : "" }));
    setInvalidDate(false);
    setIncompleteDate(false);
    setEditing(true);
  };

  const closeFilter = () => {
    focusDateInputRef.current = false;
    restoreFocusRef.current = true;
    setOpen(false);
  };

  const cancelDraft = () => {
    focusDateInputRef.current = true;
    setDraft({ date, time: time || (date ? fallbackTime : "") });
    setInvalidDate(false);
    setIncompleteDate(false);
    setEditing(false);
    setPickerRevision((current) => current + 1);
  };

  const applyDraft = () => {
    if (!selectedDate || invalidDate || incompleteDate) return;

    onApply(draft.date, draft.time || fallbackTime);
    closeFilter();
  };

  useLayoutEffect(() => {
    if (open && focusDateInputRef.current) {
      focusDateInputRef.current = false;
      const input = inputRef.current?.getClientRects().length
        ? inputRef.current
        : nativeInputRef.current;
      input?.focus({ preventScroll: true });
      return;
    }
    if (open || !restoreFocusRef.current) return;

    restoreFocusRef.current = false;
    triggerRef.current?.focus({ preventScroll: true });
  }, [draft, open]);

  return (
    <PopoverRoot open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger asChild>
        <Button
          ref={triggerRef}
          kind="secondary"
          size="small"
          className={cn(
            "h-10 w-full min-w-0 justify-start gap-2 bg-surface-base text-left !font-normal text-body-regular-md",
            "data-[state=open]:bg-surface-base data-[state=open]:border-brand",
            !hasDate && "text-secondary",
          )}
          aria-label={`Filter ${label} Time`}
          aria-describedby={summaryId}
          title={`${label} Time: ${summary}`}
          onKeyDown={(event) => {
            if (event.key === "Escape" && open) {
              event.preventDefault();
              setOpen(false);
            }
          }}
        >
          <span className="min-w-0 flex-1 truncate">{summary}</span>
          <AnimatedChevron className="shrink-0" />
        </Button>
      </PopoverTrigger>
      <span id={summaryId} className="sr-only">{summary}</span>
      {open && (
        <PopoverContent
          ref={contentRef}
          style={popoverStyle}
          align="start"
          data-testid={DatePickerTestIds.DatePickerContent}
          aria-label={`${label} time filter`}
          className="nv-date-picker-content w-[min(18rem,calc(100vw-2rem))]"
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            const input = inputRef.current?.getClientRects().length
              ? inputRef.current
              : nativeInputRef.current;
            input?.focus({ preventScroll: true });
          }}
        >
          <Flex direction="col" gap="1" padding="3">
            <div className="grid grid-cols-2 gap-x-3 gap-y-1">
              <FormField slotLabel={`${label} date`} className="min-w-0 flex-1">
                <DatePickerRoot
                  key={`${pickerRevision}-${hasDraftDate ? "selected" : "empty"}`}
                  kind="single"
                  format="yyyy-MM-dd"
                  placeholder="YYYY-MM-DD"
                  value={selectedDate}
                  onValueChange={(value) => updateDraftDate(value ? formatLocalDate(value) : "")}
                >
                  <InputShell>
                    <DatePickerInput
                      ref={inputRef}
                      aria-label={`${label} date`}
                      aria-invalid={invalidDate || undefined}
                      aria-describedby={invalidDate ? invalidDateId : undefined}
                      onChangeCapture={(event) => {
                        const nextDate = event.currentTarget.value;
                        if (nextDate === "" || parseLocalDate(nextDate)) {
                          focusDateInputRef.current = document.activeElement === event.currentTarget;
                          updateDraftDate(nextDate);
                        } else {
                          setIncompleteDate(true);
                          setInvalidDate(nextDate.length >= 10);
                          setEditing(true);
                        }
                      }}
                      onBlur={(event) => {
                        // An alert would move the reset buttons between pointer down and click.
                        if (event.relatedTarget?.hasAttribute("data-resets-date-draft")) return;
                        const text = event.currentTarget.value;
                        setInvalidDate(text !== "" && !parseLocalDate(text));
                      }}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          event.preventDefault();
                          const text = event.currentTarget.value;
                          setInvalidDate(text !== "" && !parseLocalDate(text));
                        }
                      }}
                    />
                    <DatePickerNativeFallback ref={nativeInputRef} aria-label={`${label} date`} />
                  </InputShell>
                </DatePickerRoot>
              </FormField>
              <FormField
                slotLabel={`${label} time`}
                className="min-w-0 flex-1"
              >
                <TimeInput
                  aria-label={`${label} time`}
                  aria-describedby={timeZoneHintId}
                  value={draft.time}
                  onValueChange={(nextTime) => {
                    setDraft((current) => ({ ...current, time: nextTime }));
                    setEditing(true);
                  }}
                  step={60}
                />
              </FormField>
              {invalidDate && (
                <p id={invalidDateId} role="alert" className="col-span-2 text-body-regular-sm text-feedback-danger">
                  Enter a valid date as YYYY-MM-DD.
                </p>
              )}
              <p id={timeZoneHintId} className="col-span-2 text-body-regular-sm text-secondary">
                Local time{timeZone ? ` (${timeZone})` : ""}
              </p>
            </div>
            <DateFilterCalendar
              key={pickerRevision}
              value={selectedDate}
              onValueChange={(value) => updateDraftDate(value ? formatLocalDate(value) : "")}
            />
            <Flex align="center" justify="between" gap="2" className="mt-2">
              <Button
                kind="tertiary"
                size="small"
                disabled={!date && !time && !draft.date && !draft.time}
                aria-label={`Clear ${label.toLowerCase()} time filter`}
                data-resets-date-draft=""
                onClick={() => {
                  onApply("", "");
                  closeFilter();
                }}
              >
                Clear
              </Button>
              <Flex gap="2">
                {editing ? (
                  <>
                    <Button
                      kind="tertiary"
                      size="small"
                      data-testid={DatePickerTestIds.DatePickerCalendarCancelButton}
                      data-resets-date-draft=""
                      onClick={cancelDraft}
                    >
                      Cancel
                    </Button>
                    <Button
                      kind="primary"
                      size="small"
                      data-testid={DatePickerTestIds.DatePickerCalendarApplyButton}
                      disabled={!selectedDate || invalidDate || incompleteDate}
                      onClick={applyDraft}
                    >
                      Apply
                    </Button>
                  </>
                ) : (
                  <Button
                    kind="tertiary"
                    size="small"
                    data-testid={DatePickerTestIds.DatePickerCalendarTodayButton}
                    onClick={() => {
                      focusDateInputRef.current = true;
                      const now = new Date();
                      setDraft({
                        date: formatLocalDate(now),
                        time: `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`,
                      });
                      setInvalidDate(false);
                      setIncompleteDate(false);
                      setEditing(true);
                      setPickerRevision((current) => current + 1);
                    }}
                  >
                    Today
                  </Button>
                )}
              </Flex>
            </Flex>
          </Flex>
        </PopoverContent>
      )}
    </PopoverRoot>
  );
}
