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

/**
 * `ui:field: "apiOptions"`: an API-backed scalar or multiple selection (multiple when
 * the property is an array). The `location` field is the same picker with a typed
 * option identity and a `typeField` sibling.
 *
 * - Options load from `source`; required dependencies hold the request, empty optional
 *   ones are omitted, and SWR keys by URL so stale responses are never shown.
 * - With `clear_on_change`, a dependency change clears the value, unless the field's
 *   own prefill is pending.
 * - A pending prefill waits until no dependency owner is pending, then matches its raw
 *   URL values against the loaded options exactly once: a match is written with
 *   `setFields(..., "prefill")`; a miss, a load error, or an empty required dependency
 *   settles the owner.
 */
import * as React from "react";
import {
  ariaDescribedByIds,
  descriptionId,
  getUiOptions,
  type FieldProps,
} from "@rjsf/utils";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { LoadingSpinner } from "@/components/ui/loading-spinner";
import useOptionSource from "@/hooks/useOptionSource";
import {
  dependencyFields,
  dependencySignature,
  normalizeDependencyValue,
  type OptionSourceItem,
  type OptionSourceState,
} from "@/lib/option-source";
import type { OptionSource } from "@/types/workflow-catalog.types";

import { contextOf, type ShellFormContext } from "../context";
import { corePrefillParams, optionQueryValues } from "../prefill";
import type { FormData, Owner } from "../state";
import type { ApiOptionsOptions } from "../ui-schema";
import {
  fieldDescription,
  fieldLabel,
  isEmptyValue,
  isLoading,
  matchOptions,
  Picker,
  usePublishOptionSelection,
  useSignatureChange,
} from "./shared";

interface SourceFieldProps {
  field: FieldProps;
  source: OptionSource;
  /** Location fields: the sibling property that receives the selected row's type. */
  typeField?: string;
  /** Whole URL parameters the field's prefill reads, in precedence order. */
  prefillParams: string[];
  /** Legacy delimiter accepted inside each query parameter for a multi-select. */
  querySeparator?: string;
  presentation?: "select" | "grouped-checkboxes";
  selectAll?: boolean;
  showDescriptions?: boolean;
  waitingText?: string;
  disableWhenNoMatches?: boolean;
  metaText?: { key: "matching_device_count"; label: string };
  prune?: boolean;
}

/** A location's Site and Module may share an id, so its option key carries the type. */
const keyOf = (value: unknown, type: unknown, typed: boolean): string =>
  typed
    ? JSON.stringify([String(value), type == null ? null : String(type)])
    : String(value);

interface GroupedOptionsProps {
  id: string;
  label: string;
  description?: string;
  loaded: OptionSourceState;
  selected: string[];
  disabled: boolean;
  invalid: boolean;
  selectAll: boolean;
  showDescriptions: boolean;
  waitingText?: string;
  metaText?: { key: "matching_device_count"; label: string };
  onChange(keys: string[]): void;
}

interface GroupedOptionProps extends Pick<
  GroupedOptionsProps,
  "selected" | "disabled" | "invalid" | "showDescriptions" | "onChange"
> {
  item: OptionSourceItem;
  optionId: string;
  describedBy: string;
}

const GroupedOption = ({
  item,
  optionId,
  describedBy,
  selected,
  disabled,
  invalid,
  showDescriptions,
  onChange,
}: GroupedOptionProps) => {
  const key = String(item.value);
  return (
    <div className="flex items-start gap-2">
      <Checkbox
        id={optionId}
        checked={selected.includes(key)}
        disabled={disabled}
        aria-describedby={describedBy}
        aria-invalid={invalid || undefined}
        onCheckedChange={(checked) =>
          onChange(
            checked === true
              ? [...new Set([...selected, key])]
              : selected.filter((value) => value !== key)
          )
        }
      />
      <div className="flex flex-col gap-1">
        <Label htmlFor={optionId}>{item.label}</Label>
        {showDescriptions && item.description ? (
          <p className="text-body-regular-md text-secondary">{item.description}</p>
        ) : null}
      </div>
    </div>
  );
};

interface GroupedOptionsContentProps extends Pick<
  GroupedOptionsProps,
  "id" | "label" | "loaded" | "waitingText" | "selected" | "disabled" | "invalid" |
  "showDescriptions" | "onChange"
> {
  describedBy: string;
}

const GroupedOptionsContent = ({
  id,
  label,
  loaded,
  waitingText,
  describedBy,
  ...optionProps
}: GroupedOptionsContentProps) => {
  if (isLoading(loaded)) {
    return (
      <div className="flex items-center gap-2 text-body-regular-md text-secondary">
        <LoadingSpinner /> Loading {label}...
      </div>
    );
  }
  if (loaded.missingDependencies.length > 0) {
    return waitingText ? (
      <div className="flex flex-col gap-2 rounded-md border p-3 border-base">
        <p id={`${id}__waiting`} className="text-body-regular-md text-secondary">
          {waitingText}
        </p>
      </div>
    ) : null;
  }
  if (loaded.status === "error") {
    return (
      <p className="text-body-regular-md text-feedback-danger">Could not load {label} options.</p>
    );
  }
  if (loaded.status === "empty") {
    return <p className="text-body-regular-md text-secondary">No {label} found.</p>;
  }

  const groups = new Map<string, OptionSourceItem[]>();
  for (const item of loaded.options) {
    const group = item.group ?? "";
    groups.set(group, [...(groups.get(group) ?? []), item]);
  }
  return [...groups.entries()].map(([group, items], groupIndex) => (
    <fieldset
      key={group || "ungrouped"}
      className="flex flex-col gap-2 rounded-md border p-3 border-base"
    >
      {group ? (
        <legend className="px-1 text-label-semibold-sm">{group}</legend>
      ) : null}
      {items.map((item, itemIndex) => (
        <GroupedOption
          key={String(item.value)}
          item={item}
          optionId={`${id}-${groupIndex}-${itemIndex}`}
          describedBy={describedBy}
          {...optionProps}
        />
      ))}
    </fieldset>
  ));
};

const GroupedOptions = ({
  id,
  label,
  description,
  loaded,
  selected,
  disabled,
  invalid,
  selectAll,
  showDescriptions,
  waitingText,
  metaText,
  onChange,
}: GroupedOptionsProps) => {
  const allKeys = [
    ...new Set(loaded.options.map((item) => String(item.value))),
  ];
  const count = metaText ? loaded.meta?.[metaText.key] : undefined;
  const waiting = loaded.missingDependencies.length > 0;
  const labelId = `${id}__label`;
  const waitingId = `${id}__waiting`;
  const describedBy = [
    ariaDescribedByIds(id),
    waiting && waitingText ? waitingId : undefined,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div
      className="flex flex-col gap-3"
      id={id}
      role="group"
      aria-labelledby={labelId}
      aria-describedby={describedBy}
    >
      <div className="flex items-center justify-between gap-4">
        <Label id={labelId}>
          {label}
        </Label>
        {selectAll && allKeys.length > 0 ? (
          <div className="flex gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={disabled || selected.length === allKeys.length}
              onClick={() => onChange(allKeys)}
            >
              Select all
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={disabled || selected.length === 0}
              onClick={() => onChange([])}
            >
              Clear
            </Button>
          </div>
        ) : null}
      </div>

      <GroupedOptionsContent
        id={id}
        label={label}
        loaded={loaded}
        waitingText={waitingText}
        describedBy={describedBy}
        selected={selected}
        disabled={disabled}
        invalid={invalid}
        showDescriptions={showDescriptions}
        onChange={onChange}
      />

      {description ? (
        <p id={descriptionId(id)} className="text-body-regular-md text-secondary">
          {description}
        </p>
      ) : null}
      {typeof count === "number" ? (
        <p className="text-body-regular-md text-secondary">
          {metaText?.label}: {count}
        </p>
      ) : null}
      {(loaded.meta?.warnings ?? []).map((warning) => (
        <p key={warning} className="text-body-regular-md text-feedback-warning">
          {warning}
        </p>
      ))}
    </div>
  );
};

const hasPendingDependencies = (
  source: OptionSource,
  owner: Owner,
  { layout, pending, formData, optionSelections }: ShellFormContext
): boolean =>
  dependencyFields(source).some((dependency) => {
    const dependencyOwner = layout.owners[dependency];
    return (
      dependencyOwner !== undefined &&
      dependencyOwner !== owner &&
      pending.has(dependencyOwner)
    );
  }) ||
  Object.values(source.depends_on ?? {}).some((dependency) => {
    if (dependency.option_key === undefined) return false;
    const values = normalizeDependencyValue(formData[dependency.field]);
    const selected = optionSelections[dependency.field]?.values;
    return (
      values.length > 0 &&
      (selected === undefined ||
        values.length !== selected.length ||
        values.some((value, index) => value !== selected[index]))
    );
  });

const selectedOptionKeys = (
  value: unknown,
  type: unknown,
  typed: boolean,
  multiple: boolean
): string | string[] => {
  if (multiple) {
    return (Array.isArray(value) ? value : []).map((item) =>
      keyOf(item, undefined, false)
    );
  }
  return isEmptyValue(value) ? "" : keyOf(value, type, typed);
};

interface SourceOptionsFeedbackProps {
  loaded: OptionSourceState;
  label: string;
  hasNoMatchingDevices: boolean;
  matchingDeviceCount: number | undefined;
  metaText: SourceFieldProps["metaText"];
}

const SourceOptionsFeedback = ({
  loaded,
  label,
  hasNoMatchingDevices,
  matchingDeviceCount,
  metaText,
}: SourceOptionsFeedbackProps) => (
  <>
    {loaded.status === "empty" && !hasNoMatchingDevices ? (
      <p className="text-body-regular-md text-secondary">No {label} found.</p>
    ) : null}
    {typeof matchingDeviceCount === "number" ? (
      <p
        className={
          matchingDeviceCount > 0
            ? "text-body-regular-md text-feedback-success"
            : "text-body-regular-md text-feedback-warning"
        }
      >
        {matchingDeviceCount > 0
          ? `✓ Found ${matchingDeviceCount} matching device${
              matchingDeviceCount === 1 ? "" : "s"
            }`
          : "⚠ No devices found matching the selected criteria"}
      </p>
    ) : metaText && typeof loaded.meta?.[metaText.key] === "number" ? (
      <p className="text-body-regular-md text-secondary">
        {metaText.label}: {loaded.meta[metaText.key]}
      </p>
    ) : null}
    {(loaded.meta?.warnings ?? []).map((warning) => (
      <p key={warning} className="text-body-regular-md text-feedback-warning">
        {warning}
      </p>
    ))}
  </>
);

export const SourceOptionsField = ({
  field,
  source,
  typeField,
  prefillParams,
  querySeparator,
  presentation = "select",
  selectAll = false,
  showDescriptions = false,
  waitingText,
  disableWhenNoMatches = false,
  metaText,
  prune = false,
}: SourceFieldProps) => {
  const {
    name,
    schema,
    disabled,
    readonly,
    registry,
    required,
    rawErrors,
    fieldPathId,
  } = field;
  const context = contextOf(registry.formContext);
  const {
    formData,
    pending,
    optionSelections,
    setFields,
    setOptionSelection,
    settle,
    query,
  } = context;
  const owner: Owner = `field:${name}`;
  const multiple = schema.type === "array";
  const typed = typeField !== undefined;
  const label = fieldLabel(field);

  const loaded = useOptionSource(source, formData, {
    selections: optionSelections,
  });
  const ownPending = pending.has(owner);
  const dependencyPending = hasPendingDependencies(source, owner, context);

  const patchFor = React.useCallback(
    (selected: readonly OptionSourceItem[]): FormData => {
      // A cleared list is `[]`, not absent: a form-only `minItems` then still applies
      // (e.g. "at least one Device Status"), and the payload omits an empty optional
      // list whose default is empty.
      if (multiple) {
        return {
          [name]: [...new Set(selected.map((item) => String(item.value)))],
        };
      }
      const [item] = selected;
      const patch: FormData = {
        [name]: item === undefined ? undefined : String(item.value),
      };
      if (typeField !== undefined) {
        patch[typeField] = item?.type == null ? undefined : String(item.type);
      }
      return patch;
    },
    [multiple, name, typeField]
  );

  React.useEffect(() => {
    if (!ownPending || dependencyPending || isLoading(loaded)) return;
    const matched =
      loaded.status === "success"
        ? matchOptions(
            optionQueryValues(query, prefillParams, multiple, querySeparator),
            loaded.options,
            multiple
          )
        : [];
    if (matched.length > 0) setFields(owner, patchFor(matched), "prefill");
    else settle(owner);
  }, [
    ownPending,
    dependencyPending,
    loaded,
    query,
    prefillParams,
    querySeparator,
    multiple,
    owner,
    patchFor,
    setFields,
    settle,
  ]);

  const value = formData[name];
  const type = typeField !== undefined ? formData[typeField] : undefined;
  usePublishOptionSelection(
    name,
    value,
    loaded.options,
    source.type_key,
    type,
    setOptionSelection
  );
  useSignatureChange(
    dependencySignature(source, formData, optionSelections),
    () => {
      if (ownPending || !source.clear_on_change) return;
      if (isEmptyValue(value) && isEmptyValue(type)) return;
      setFields(owner, patchFor([]), "user");
    }
  );

  React.useEffect(() => {
    if (
      !prune ||
      ownPending ||
      dependencyPending ||
      loaded.missingDependencies.length === 0 ||
      (isEmptyValue(value) && isEmptyValue(type))
    ) {
      return;
    }
    setFields(owner, patchFor([]), "user");
  }, [
    prune,
    ownPending,
    dependencyPending,
    loaded.missingDependencies.length,
    value,
    type,
    owner,
    patchFor,
    setFields,
  ]);

  React.useEffect(() => {
    if (
      !prune ||
      ownPending ||
      dependencyPending ||
      (loaded.status !== "success" && loaded.status !== "empty")
    ) {
      return;
    }
    const current = multiple
      ? (Array.isArray(value) ? value : []).map(String)
      : isEmptyValue(value)
      ? []
      : [keyOf(value, type, typed)];
    const available = new Set(
      loaded.options.map((item) => keyOf(item.value, item.type, typed))
    );
    const retained = loaded.options.filter((item) =>
      current.includes(keyOf(item.value, item.type, typed))
    );
    if (current.some((key) => !available.has(key))) {
      setFields(owner, patchFor(retained), "user");
    }
  }, [
    prune,
    ownPending,
    dependencyPending,
    loaded,
    multiple,
    value,
    type,
    typed,
    owner,
    patchFor,
    setFields,
  ]);

  const items = loaded.options;
  const selected = selectedOptionKeys(value, type, typed, multiple);
  const waiting = loaded.missingDependencies.length > 0;
  const hasNoMatchingDevices =
    disableWhenNoMatches && loaded.meta?.matching_device_count === 0;
  const matchingDeviceCount = disableWhenNoMatches
    ? loaded.meta?.matching_device_count
    : undefined;
  const pickerDisabled =
    Boolean(disabled || readonly) ||
    ownPending ||
    dependencyPending ||
    waiting ||
    isLoading(loaded) ||
    hasNoMatchingDevices;

  return presentation === "grouped-checkboxes" ? (
    <GroupedOptions
      id={fieldPathId.$id}
      label={label}
      description={fieldDescription(field)}
      loaded={loaded}
      selected={Array.isArray(selected) ? selected : selected ? [selected] : []}
      disabled={pickerDisabled}
      invalid={Boolean(rawErrors?.length)}
      selectAll={selectAll}
      showDescriptions={showDescriptions}
      waitingText={waitingText}
      metaText={metaText}
      onChange={(keys) =>
        setFields(
          owner,
          patchFor(
            items.filter((item) =>
              keys.includes(keyOf(item.value, item.type, typed))
            )
          ),
          "user"
        )
      }
    />
  ) : (
    <div className="flex flex-col gap-2">
      <Picker
        id={fieldPathId.$id}
        label={label}
        required={required}
        description={fieldDescription(field)}
        options={items.map((item) => ({
          key: item.label,
          value: keyOf(item.value, item.type, typed),
          ...(showDescriptions && item.description
            ? { description: item.description }
            : {}),
        }))}
        value={selected}
        multiple={multiple}
        disabled={pickerDisabled}
        busy={loaded.status === "loading" || ownPending}
        invalid={Boolean(rawErrors?.length)}
        error={
          loaded.status === "error"
            ? `Could not load ${label} options.`
            : undefined
        }
        placeholder={
          getUiOptions(field.uiSchema).placeholder as string | undefined
        }
        onChange={(keys) =>
          setFields(
            owner,
            patchFor(
              items.filter((item) =>
                keys.includes(keyOf(item.value, item.type, typed))
              )
            ),
            "user"
          )
        }
      />
      <SourceOptionsFeedback
        loaded={loaded}
        label={label}
        hasNoMatchingDevices={hasNoMatchingDevices}
        matchingDeviceCount={matchingDeviceCount}
        metaText={metaText}
      />
    </div>
  );
};

export const ApiOptionsField = (props: FieldProps) => {
  const options = getUiOptions(props.uiSchema) as unknown as ApiOptionsOptions;
  const prefillParams = React.useMemo(
    () =>
      corePrefillParams(
        "apiOptions",
        props.name,
        options as unknown as Record<string, unknown>
      ),
    // `options` is rebuilt every render; its inputs are the field's ui_schema and name.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [props.uiSchema, props.name]
  );
  return (
    <SourceOptionsField
      field={props}
      source={options.source as OptionSource}
      prefillParams={prefillParams}
      querySeparator={options.querySeparator}
      presentation={options.presentation}
      selectAll={options.selectAll}
      showDescriptions={options.showDescriptions}
      waitingText={options.waitingText}
      disableWhenNoMatches={options.disableWhenNoMatches}
      metaText={options.metaText}
      prune
    />
  );
};
