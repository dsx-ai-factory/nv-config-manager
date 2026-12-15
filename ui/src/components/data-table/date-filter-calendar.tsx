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
import {
  type DatePickerCalendarDropdownProps,
  DatePickerTestIds,
} from "@nvidia/foundations-react-core/DatePicker";
import { Dropdown } from "@nvidia/foundations-react-core/Dropdown";
import { Check } from "lucide-react";
import { DayPicker, useDayPicker, type DayButtonProps, type DropdownProps } from "react-day-picker";

import { usePopoverPosition } from "@/hooks/usePopoverPosition";

function PositionedCalendarDropdown({ kind, ...props }: DatePickerCalendarDropdownProps) {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const contentRef = useRef<HTMLMenuElement>(null);
  const style = usePopoverPosition({
    open,
    triggerRef,
    contentRef,
    align: kind === "month" ? "start" : "end",
    constrainToViewport: true,
  });
  const handleOpenAutoFocus = (event: Event) => {
    event.preventDefault();
    const menu = contentRef.current;
    if (!menu) return;
    const selected = menu.querySelector<HTMLElement>('[data-state="checked"]');
    (selected ?? menu).focus({ preventScroll: true });
    if (!selected) return;

    // Scroll only the menu; scrollIntoView also moves the page behind it.
    const menuBounds = menu.getBoundingClientRect();
    const selectedBounds = selected.getBoundingClientRect();
    if (selectedBounds.top < menuBounds.top) {
      menu.scrollTop -= menuBounds.top - selectedBounds.top;
    } else if (selectedBounds.bottom > menuBounds.bottom) {
      menu.scrollTop += selectedBounds.bottom - menuBounds.bottom;
    }
  };
  const contentAttributes = {
    ref: contentRef,
    style,
    className: "nv-date-picker-calendar-dropdown",
    "data-visible": open ? "true" : "false",
    onOpenAutoFocus: handleOpenAutoFocus,
  };

  return (
    <Dropdown
      {...props}
      ref={triggerRef}
      open={open}
      onOpenChange={setOpen}
      modal
      align={kind === "month" ? "start" : "end"}
      data-testid={DatePickerTestIds.DatePickerCalendarDropdown}
      onCloseAutoFocus={(event) => {
        event.preventDefault();
        const menu = contentRef.current;
        const active = menu?.ownerDocument.activeElement;
        if (menu && (active === menu.ownerDocument.body || (active && menu.contains(active)))) {
          triggerRef.current?.focus({ preventScroll: true });
        }
      }}
      attributes={{ DropdownContent: contentAttributes }}
    />
  );
}

function CalendarDropdown({
  kind,
  options,
  value,
  className,
  disabled,
  "aria-label": ariaLabel,
}: DropdownProps & { kind: "month" | "year" }) {
  const { months, goToMonth } = useDayPicker();
  const selectedValue = typeof value === "string" || typeof value === "number"
    ? Number(value)
    : undefined;

  return (
    <PositionedCalendarDropdown
      kind={kind}
      className={className}
      disabled={disabled}
      aria-label={ariaLabel}
      items={options?.map((option) => ({
        children: option.label,
        filterValue: String(option.value),
        disabled: option.disabled,
        attributes: {
          DropdownItem: {
            "data-state": option.value === selectedValue ? "checked" : "unchecked",
          },
        },
        slotStart: (
          <span className="size-3.5">
            {option.value === selectedValue && <Check aria-hidden="true" size={14} />}
          </span>
        ),
      })) ?? []}
      onItemSelect={(_event, item) => {
        const selectedOption = options?.find(
          (option) => String(option.value) === item.filterValue && !option.disabled
        );
        if (!selectedOption || !months[0]) return;

        const nextMonth = new Date(months[0].date);
        nextMonth.setDate(1);
        if (kind === "month") nextMonth.setMonth(selectedOption.value);
        else nextMonth.setFullYear(selectedOption.value);
        goToMonth(nextMonth);
      }}
    >
      {options?.find((option) => option.value === selectedValue)?.label}
    </PositionedCalendarDropdown>
  );
}

function CalendarMonthsDropdown(props: DropdownProps) {
  return <CalendarDropdown {...props} kind="month" />;
}

function CalendarYearsDropdown(props: DropdownProps) {
  return <CalendarDropdown {...props} kind="year" />;
}

function CalendarDayButton({
  day: _day,
  modifiers,
  disabled,
  className: _className,
  onClick,
  onKeyDown,
  ...props
}: DayButtonProps) {
  const ref = useRef<HTMLButtonElement>(null);

  // DayPicker moves keyboard focus by setting this modifier on the next day.
  useEffect(() => {
    if (modifiers.focused) ref.current?.focus();
  }, [modifiers.focused]);

  return (
    <button
      {...props}
      ref={ref}
      type="button"
      data-testid={DatePickerTestIds.DatePickerCalendarDay}
      disabled={modifiers.disabled || disabled}
      aria-disabled={modifiers.outside || undefined}
      className={[
        "nv-date-picker-calendar-day",
        modifiers.disabled && "nv-date-picker-calendar-day--disabled",
        modifiers.outside && "nv-date-picker-calendar-day--outside",
        modifiers.selected && "nv-date-picker-calendar-day--selected",
      ].filter(Boolean).join(" ")}
      onClick={modifiers.outside ? undefined : onClick}
      onKeyDown={(event) => {
        // Outside days can receive arrow-key focus but cannot be selected.
        if (modifiers.outside && (event.key === "Enter" || event.key === " ")) {
          event.preventDefault();
          event.stopPropagation();
          return;
        }
        onKeyDown?.(event);
      }}
    />
  );
}

const calendarClassNames = {
  root: "nv-date-picker-calendar",
  today: "nv-date-picker-calendar-day--today",
  caption_label: "nv-date-picker-calendar-caption-label",
  weekdays: "nv-date-picker-calendar-weekdays",
  weeks: "nv-date-picker-calendar-weeks",
  week: "nv-date-picker-calendar-week",
  dropdowns: "nv-date-picker-calendar-dropdown-container",
  day: "nv-date-picker-calendar-cell",
  outside: "nv-date-picker-calendar-day--outside",
  disabled: "nv-date-picker-calendar-day--disabled",
  selected: "nv-date-picker-calendar-day--selected",
  months: "nv-date-picker-calendar-months",
  month: "nv-date-picker-calendar-month pt-0",
  month_grid: "nv-date-picker-calendar-month-grid",
  month_caption: "nv-date-picker-calendar-caption h-10 pt-0",
  button_previous: "nv-date-picker-calendar-prev-button",
  button_next: "nv-date-picker-calendar-next-button",
  weekday: "nv-date-picker-calendar-weekday",
};

const calendarComponents = {
  DayButton: CalendarDayButton,
  MonthsDropdown: CalendarMonthsDropdown,
  YearsDropdown: CalendarYearsDropdown,
};

export interface DateFilterCalendarProps {
  value: Date | undefined;
  onValueChange: (value: Date | undefined) => void;
}

/** Shares the filter's draft selection without the vendor calendar's private draft/footer. */
export function DateFilterCalendar({ value, onValueChange }: DateFilterCalendarProps) {
  const [visibleMonth, setVisibleMonth] = useState(() => value ?? new Date());
  const [endMonth] = useState(() => {
    const date = new Date();
    date.setFullYear(date.getFullYear() + 5);
    return date;
  });
  const selectedTimestamp = value?.getTime();

  useEffect(() => {
    if (selectedTimestamp !== undefined) setVisibleMonth(new Date(selectedTimestamp));
  }, [selectedTimestamp]);

  return (
    <DayPicker
      data-testid={DatePickerTestIds.DatePickerCalendar}
      mode="single"
      required={false}
      selected={value}
      onSelect={onValueChange}
      month={visibleMonth}
      onMonthChange={setVisibleMonth}
      endMonth={endMonth}
      autoFocus={false}
      numberOfMonths={1}
      navLayout="around"
      hideNavigation
      showOutsideDays
      captionLayout="dropdown"
      classNames={calendarClassNames}
      components={calendarComponents}
    />
  );
}
