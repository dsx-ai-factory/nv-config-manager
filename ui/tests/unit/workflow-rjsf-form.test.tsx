// @vitest-environment jsdom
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
 * The controlled RJSF shell and its core fields in jsdom, against a fake workflow API
 * whose responses tests can hold back and release to force orderings. User edits are
 * driven through the form context, the way core fields write.
 */
import * as React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { FormProps } from "@rjsf/core";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FormUnavailable } from "@/components/forms/workflow/form-load-error";
import type { ShellFormContext } from "@/components/forms/workflow-rjsf/context";
import { validateVariantRowsValues } from "@/components/forms/workflow-rjsf/fields/variant-rows-field";
import { RJSF_DEFAULT_STATE_BEHAVIOR } from "@/components/forms/workflow-rjsf/state";
import type {
  DeviceFilter,
  DeviceOptions,
  VariantRowsFieldOptions,
} from "@/components/forms/workflow-rjsf/ui-schema";
import { WorkflowRjsfForm } from "@/components/forms/workflow-rjsf/workflow-rjsf-form";
import { WORKFLOW_FORM_FIXTURES } from "@/mocks/data/workflowForms";
import type {
  WorkflowCatalogEntry,
  WorkflowFormResponse,
} from "@/types/workflow-catalog.types";

// Record every <Form> render's props: the form context drives user edits, and the
// props show what RJSF was given.
const rendered = vi.hoisted(() => ({ props: [] as FormProps[] }));
vi.mock("@rjsf/core", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@rjsf/core")>();
  const { createElement, forwardRef } = await import("react");
  const Form = forwardRef<unknown, FormProps>((props, ref) => {
    rendered.props.push(props);
    return createElement(actual.default, { ...props, ref } as never);
  });
  return { ...actual, default: Form };
});

const API = "http://api.test";

// Radix primitives measure themselves; jsdom has no ResizeObserver.
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
Element.prototype.scrollIntoView ??= vi.fn();

/** Labels with exactly this text. */
const labels = (text: string) =>
  screen.queryAllByText(text, { exact: true, selector: "label" });

const labelledControl = (text: string): HTMLElement => {
  const id = labels(text)[0]?.getAttribute("for");
  const control = id ? document.getElementById(id) : null;
  if (!control)
    throw new Error(`No control is associated with the ${text} label`);
  return control;
};

const lastProps = () => rendered.props[rendered.props.length - 1];
const context = () => lastProps().formContext as ShellFormContext;
const formData = () => lastProps().formData as Record<string, unknown>;
const pending = () => [...context().pending].sort();

const DEVICES: Record<
  string,
  Array<{ id: string; name: string; platform?: string }>
> = {
  "": [{ id: "d9", name: "unfiltered-9", platform: "cumulus-linux" }],
  PDX01: [
    { id: "d1", name: "pdx-1", platform: "cumulus-linux" },
    { id: "d2", name: "pdx-2", platform: "nv-os" },
  ],
  RNO1: [{ id: "d3", name: "rno-3", platform: "arista-eos" }],
};

type Route = (
  url: URL,
  init?: RequestInit
) => { status: number; body: unknown } | undefined;

let requests: URL[];
let posts: Array<{ url: URL; body: unknown }>;
let held: Array<{ url: URL; release: () => void }>;
let holdIf: (url: URL) => boolean;
let override: Route;

const defaultRoute = (url: URL): { status: number; body: unknown } => {
  const path = url.pathname;
  const ok = (body: unknown) => ({ status: 200, body });
  if (path === "/api/config") return ok({ workflowApiUrl: API });
  if (path === "/v1/parameter/location") {
    return ok([
      { id: "PDX01", name: "PDX01", location_type: "Site" },
      { id: "RNO1", name: "RNO1", location_type: "Site" },
      { id: "42", name: "Pod 42", location_type: "Module" },
    ]);
  }
  if (path === "/v1/parameter/tenant")
    return ok([{ name: "TenantA" }, { name: "TenantB" }]);
  if (path === "/v1/parameter/status")
    return ok([{ name: "Active" }, { name: "Planned" }]);
  if (path === "/v1/parameter/device") {
    if (url.searchParams.get("role") === "UFM")
      return ok([{ id: "ufm1", name: "ufm-1" }]);
    return ok(DEVICES[url.searchParams.get("site") ?? ""] ?? []);
  }
  if (path === "/v1/parameter/overlay")
    return ok([{ name: `ov-${url.searchParams.get("location")}` }]);
  if (path === "/v1/parameter/namespace-tag")
    return ok([{ name: "spectrumx" }, { name: "ns1" }]);
  if (/^\/v1\/parameter\/device\/[^/]+\/interfaces$/.test(path))
    return ok([{ name: "eth0" }]);
  if (path.startsWith("/v1/workflow/")) return ok({ id: "run-1" });
  return { status: 404, body: { detail: "not found" } };
};

const fakeFetch = (input: RequestInfo | URL, init?: RequestInit) => {
  const url = new URL(String(input), "http://localhost");
  requests.push(url);
  if (init?.method === "post")
    posts.push({ url, body: JSON.parse(String(init.body)) });
  const respond = () => {
    const { status, body } = override(url, init) ?? defaultRoute(url);
    return { ok: status < 400, status, json: async () => body };
  };
  if (holdIf(url)) {
    return new Promise((resolve) =>
      held.push({ url, release: () => resolve(respond()) })
    );
  }
  return Promise.resolve(respond());
};

/** Release held responses matching `match`, in arrival order, and let effects run. */
const release = async (match: (url: URL) => boolean = () => true) => {
  const due = held.filter(({ url }) => match(url));
  held = held.filter((entry) => !due.includes(entry));
  holdIf = () => false;
  for (const { release: send } of due) await act(async () => send());
};

const deviceRequests = () =>
  requests.filter((url) => url.pathname === "/v1/parameter/device");
const diagnosticsCommandRequests = () =>
  requests.filter(
    (url) =>
      url.pathname ===
      "/v1/workflow/diagnostics/form-options/diagnostic-commands"
  );
const param = (url: URL, name: string) => url.searchParams.getAll(name);

beforeEach(() => {
  rendered.props = [];
  requests = [];
  posts = [];
  held = [];
  holdIf = () => false;
  override = () => undefined;
  vi.stubGlobal("fetch", vi.fn(fakeFetch));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const entry = (name: string): WorkflowCatalogEntry =>
  ({
    name,
    display_name: name,
    description: `Runs ${name}.`,
    endpoint: `/${name.toLowerCase()}`,
    read_roles: ["all"],
    execute_roles: ["all"],
  } as WorkflowCatalogEntry);

const renderForm = async (
  form: WorkflowFormResponse,
  search = "",
  name = "TestWorkflow"
) => {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <WorkflowRjsfForm
        entry={entry(name)}
        form={structuredClone(form)}
        searchParams={new URLSearchParams(search)}
      />
    </SWRConfig>
  );
  await act(async () => {});
};

it("forwards a permission lock to RJSF and closes an already open widget", async () => {
  const form = structuredClone(WORKFLOW_FORM_FIXTURES.BackupWorkflow);
  const frame = (disabled: boolean) => <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
    <WorkflowRjsfForm entry={entry("BackupWorkflow")} form={form} searchParams={null} disabled={disabled} />
  </SWRConfig>;
  const { rerender } = render(frame(false));
  await act(async () => {});
  const picker = screen.getByRole("combobox", { name: /^Site:/ });
  fireEvent.click(picker);
  expect(screen.getByRole("listbox")).toBeTruthy();
  rerender(frame(true));
  expect(lastProps().disabled).toBe(true);
  expect((picker as HTMLButtonElement).disabled).toBe(true);
  await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
});

const submitButton = () =>
  screen.getByRole("button", { name: /submit|create pkey/i });

const FILTER_SOURCES = {
  site: {
    endpoint: "/v1/parameter/location",
    label_key: "name",
    value_key: "id",
    type_key: "location_type",
    params: { location_type: ["Site", "Module"] },
  },
  tenant: {
    endpoint: "/v1/parameter/tenant",
    label_key: "name",
    value_key: "name",
    params: { managed_only: true },
  },
  status: {
    endpoint: "/v1/parameter/status",
    label_key: "name",
    value_key: "name",
    params: { content_type: "dcim.device" },
  },
} satisfies DeviceOptions["filterSources"];

const sourcesFor = (filters: DeviceFilter[]): DeviceOptions["filterSources"] =>
  Object.fromEntries(filters.map((filter) => [filter, FILTER_SOURCES[filter]]));

const device = (
  filters: DeviceFilter[],
  extra: Record<string, unknown> = {}
) => ({
  "ui:field": "device",
  "ui:options": {
    source: {
      endpoint: "/v1/parameter/device",
      label_key: "name",
      value_key: "id",
      params: { managed_only: true },
    },
    filters,
    filterSources: sourcesFor(filters),
    siteRequired: true,
    ...extra,
  },
});

describe("initial state and RJSF agreement", () => {
  it("renders with schema defaults and passes the shared default-state behavior", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.DeployWorkflow);

    expect(screen.getByRole("main").contains(screen.getByRole("heading", { level: 1 }))).toBe(true);
    expect(rendered.props[0].formData).toEqual({ commit_confirm: true });
    expect(formData()).toEqual({ commit_confirm: true });
    for (const props of rendered.props) {
      expect(props.experimental_defaultFormStateBehavior).toBe(
        RJSF_DEFAULT_STATE_BEHAVIOR
      );
    }
  });

  it("starts Diagnostics ticketless and offers Jira explicitly", async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.DiagnosticsWorkflow,
      "",
      "DiagnosticsWorkflow"
    );

    const platform = labelledControl("Ticketing Platform");
    expect(platform.getAttribute("aria-label")).toBe(
      "Ticketing Platform: Select a Ticketing Platform..."
    );
    expect(formData()).not.toHaveProperty("ticketing_platform");

    fireEvent.click(platform);
    fireEvent.click(await screen.findByRole("option", { name: "Jira" }));

    await waitFor(() => expect(formData().ticketing_platform).toBe("jira"));
    expect(platform.getAttribute("aria-label")).toBe(
      "Ticketing Platform: Jira. Open options"
    );
  });

  it("omits API schema descriptions while preserving explicit UI help", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.DeployWorkflow);
    expect(WORKFLOW_FORM_FIXTURES.DeployWorkflow.schema).not.toHaveProperty(
      "properties.commit_confirm.description"
    );
    expect(
      screen.queryByText(/Whether to use commit-confirmed mode/)
    ).toBeNull();
    expect(
      screen.getByText(/Rollback if device becomes unreachable/)
    ).toBeTruthy();
    cleanup();

    await renderForm(WORKFLOW_FORM_FIXTURES.BackupWorkflow);
    expect(
      screen.queryByText("Identifier of the network device to back up.")
    ).toBeNull();
  });

  it("renders destructive help below its field without changing ordinary help", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.ReprovisionWorkflow);

    const warning = screen.getByRole("alert");
    expect(warning.textContent).toBe(
      "This workflow is destructive. It will replace all existing configuration on " +
        "the device with the intended configuration."
    );
    expect(warning.className).toContain("border-feedback-danger");
    expect(warning.className).toContain("bg-feedback-danger");
    expect(warning.className).toContain("text-feedback-danger");
    expect(warning.parentElement?.textContent).toContain("Device");

    cleanup();
    await renderForm(WORKFLOW_FORM_FIXTURES.DeployWorkflow);
    expect(screen.queryByRole("alert")).toBeNull();
    const help = screen.getByText(/Rollback if device becomes unreachable/);
    expect(help.tagName).toBe("P");
    expect(help.className).toContain("text-body-regular-md");
    expect(help.className).toContain("text-secondary");
    const label = screen.getByText("Use commit-confirm", {
      selector: "label",
    });
    expect(help.parentElement).toBe(label.parentElement);
  });

  it.each([
    ["info", "border-feedback-info", "bg-feedback-info", "text-primary"],
    ["success", "border-feedback-success", "bg-feedback-success", "text-primary"],
    ["warning", "border-feedback-warning", "bg-feedback-warning", "text-feedback-warning"],
    ["destructive", "border-feedback-danger", "bg-feedback-danger", "text-feedback-danger"],
  ])("renders the %s help variant", async (variant, border, background, text) => {
    const form = structuredClone(WORKFLOW_FORM_FIXTURES.DeployWorkflow);
    const help = form.ui_schema.commit_confirm as Record<string, unknown>;
    help["ui:helpVariant"] = variant;
    form.requires.push("theme.help-variant.v1");

    await renderForm(form);

    const alert = screen.getByRole("alert");
    expect(alert.className).toContain(border);
    expect(alert.className).toContain(background);
    expect(alert.className).toContain(text);
  });

  it("starts a required minItems list as an empty list", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.SpXOverlayTenantChangeWorkflow);
    expect(formData().port_names).toEqual([]);
  });

  it("uses ui:submitButtonOptions for the submit label", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.IBPKeyCreationWorkflow);
    expect(screen.getByRole("button", { name: "Create PKey" })).toBeTruthy();
  });

  it("marks required controls without adding a visible marker", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.IBPKeyCreationWorkflow);
    expect(labels("UFM Host")[0].textContent).toBe("UFM Host");
    const host = screen.getByRole("textbox", { name: "UFM Host" });
    expect(host.getAttribute("aria-required")).toBe("true");
    const pkey = screen.getByRole("textbox", { name: "PKey (optional)" });
    expect(pkey.hasAttribute("aria-required")).toBe(false);
  });

  it("associates picker labels and required state with their buttons", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.BackupWorkflow);

    const devicePicker = labelledControl("Device");
    expect(devicePicker.tagName).toBe("BUTTON");
    expect(devicePicker.getAttribute("role")).toBe("combobox");
    expect(devicePicker.getAttribute("aria-label")).toMatch(/^Device:/);
    expect(devicePicker.getAttribute("aria-required")).toBe("true");
    expect(devicePicker.getAttribute("aria-haspopup")).toBe("listbox");
    expect(labels("Device")[0].textContent).toBe("Device");
    expect(devicePicker.getAttribute("aria-describedby")).not.toContain(
      `${devicePicker.id}__label`
    );
    expect(
      document.getElementById(`${devicePicker.id}__description`)?.textContent
    ).toBeUndefined();

    const sitePicker = labelledControl("Site");
    fireEvent.click(sitePicker);
    await waitFor(() => {
      const controlled = document.getElementById(
        sitePicker.getAttribute("aria-controls") ?? ""
      );
      expect(controlled?.getAttribute("role")).toBe("listbox");
    });
  });

  it("keeps enum labels stable and exposes their validation state", async () => {
    const form: WorkflowFormResponse = {
      schema: {
        type: "object",
        properties: {
          mode: { type: "string", enum: ["fast", "safe"], title: "Mode" },
        },
        required: ["mode"],
      },
      ui_schema: {},
      ui_schema_version: 1,
      requires: [],
    };
    await renderForm(form);

    const mode = labelledControl("Mode");
    expect(mode.getAttribute("aria-label")).toBe("Mode: Select a Mode...");
    expect(mode.getAttribute("aria-required")).toBe("true");
    expect(mode.hasAttribute("aria-invalid")).toBe(false);

    fireEvent.click(submitButton());
    await waitFor(() => expect(mode.getAttribute("aria-invalid")).toBe("true"));
    expect(mode.getAttribute("aria-describedby")).toContain(
      `${mode.id}__error`
    );
  });
});

describe("exclusive input modes", () => {
  const mac = "00:11:22:33:44:55";

  it("disables the inactive Port LLDP mode and re-enables it after clearing", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.PortLLDPInfoWorkflow);
    const interfaceInput = screen.getByRole("textbox", { name: "Interface" });
    const macInput = screen.getByRole("textbox", { name: "MAC Address" });

    expect((interfaceInput as HTMLInputElement).disabled).toBe(false);
    expect((macInput as HTMLInputElement).disabled).toBe(false);

    await act(async () => {
      context().setFilters(
        "implicit:device_id",
        { site: { id: "PDX01", type: "Site" } },
        "user"
      );
    });
    await waitFor(() =>
      expect((macInput as HTMLInputElement).disabled).toBe(true)
    );

    await act(async () => {
      context().setFilters("implicit:device_id", { site: undefined }, "user");
    });
    await waitFor(() =>
      expect((macInput as HTMLInputElement).disabled).toBe(false)
    );

    fireEvent.change(macInput, { target: { value: mac } });
    await waitFor(() =>
      expect((interfaceInput as HTMLInputElement).disabled).toBe(true)
    );
    expect(
      (lastProps().uiSchema?.device_id as { "ui:disabled"?: boolean })[
        "ui:disabled"
      ]
    ).toBe(true);

    fireEvent.change(macInput, { target: { value: "" } });
    await waitFor(() =>
      expect((interfaceInput as HTMLInputElement).disabled).toBe(false)
    );

    fireEvent.change(interfaceInput, { target: { value: "swp1" } });
    await waitFor(() =>
      expect((macInput as HTMLInputElement).disabled).toBe(true)
    );
  });
});

describe("device filter scopes", () => {
  it("renders a missing Site error beneath the Site picker", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.BackupWorkflow);
    await waitFor(() =>
      expect((submitButton() as HTMLButtonElement).disabled).toBe(false)
    );

    fireEvent.click(submitButton());
    expect(await screen.findByText("Site is required")).toBeTruthy();

    const sitePicker = labelledControl("Site");
    const devicePicker = labelledControl("Device");
    expect(sitePicker.getAttribute("aria-describedby")).toContain(
      `${sitePicker.id}__error`
    );
    expect(
      document.getElementById(`${sitePicker.id}__error`)?.textContent
    ).toBe("Site is required");
    expect(
      document.getElementById(`${devicePicker.id}__error`)?.textContent
    ).toBe("Device is required");
  });

  it("requires a Site before Diagnostics loads devices", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.DiagnosticsWorkflow);

    const sitePicker = labelledControl("Site");
    expect(labels("Site")[0].textContent).toBe("Site");
    const commands = screen.getByRole("group", { name: "Commands" });
    const waitingText = screen.getByText(
      "Select devices above to see available commands."
    );
    expect(waitingText.id).toBe(`${commands.id}__waiting`);
    expect(commands.getAttribute("aria-describedby")?.split(" ")).toContain(
      waitingText.id
    );
    expect(sitePicker.getAttribute("aria-required")).toBe("true");
    expect(deviceRequests()).toEqual([]);

    await act(async () =>
      context().setFilters(
        "implicit:device_ids",
        { site: { id: "PDX01", type: "Site" } },
        "user"
      )
    );

    await waitFor(() => expect(deviceRequests()).toHaveLength(1));
    expect(param(deviceRequests()[0], "site")).toEqual(["PDX01"]);
    expect(param(deviceRequests()[0], "site_type")).toEqual(["Site"]);
  });

  it("derives Diagnostics command platforms from the loaded Site devices", async () => {
    override = (url) =>
      url.pathname ===
      "/v1/workflow/diagnostics/form-options/diagnostic-commands"
        ? { status: 200, body: { items: [], meta: {} } }
        : undefined;
    await renderForm(WORKFLOW_FORM_FIXTURES.DiagnosticsWorkflow);

    await act(async () =>
      context().setFilters(
        "implicit:device_ids",
        { site: { id: "PDX01", type: "Site" } },
        "user"
      )
    );
    await waitFor(() => expect(deviceRequests()).toHaveLength(1));

    await act(async () =>
      context().setFields(
        "field:device_ids",
        { device_ids: ["d1", "d2"] },
        "user"
      )
    );

    await waitFor(() =>
      expect(context().optionSelections.device_ids).toEqual({
        values: ["d1", "d2"],
        properties: { platform: ["cumulus-linux", "nv-os"] },
      })
    );
    await waitFor(() => expect(diagnosticsCommandRequests()).toHaveLength(1));
    expect(
      screen.queryByText("Select devices above to see available commands.")
    ).toBeNull();
    expect(
      screen.queryByText("Select the required fields to load Commands.")
    ).toBeNull();
    expect(param(diagnosticsCommandRequests()[0], "platform")).toEqual([
      "cumulus-linux",
      "nv-os",
    ]);
    expect(deviceRequests()).toHaveLength(1);
  });

  it("loads filter controls from the sources in the form contract", async () => {
    const form: WorkflowFormResponse = {
      schema: {
        type: "object",
        properties: {
          device_id: { type: "string", title: "Device" },
        },
      },
      ui_schema: {
        device_id: device(["tenant"], {
          filterScope: "implicit:device_id",
          filterSources: {
            tenant: {
              endpoint: "/v1/parameter/custom-tenant",
              label_key: "name",
              value_key: "name",
              params: { audience: "device-filter" },
            },
          },
        }),
      },
      ui_schema_version: 1,
      requires: ["core-field.device.v1"],
    };
    override = (url) =>
      url.pathname === "/v1/parameter/custom-tenant"
        ? { status: 200, body: [{ name: "TenantA" }] }
        : undefined;

    await renderForm(form);

    await waitFor(() =>
      expect(
        requests.some((url) => url.pathname === "/v1/parameter/custom-tenant")
      ).toBe(true)
    );
    const request = requests.find(
      (url) => url.pathname === "/v1/parameter/custom-tenant"
    );
    expect(request && param(request, "audience")).toEqual(["device-filter"]);
    expect(
      requests.some((url) => url.pathname === "/v1/parameter/tenant")
    ).toBe(false);
  });

  it("keeps a scope pending while one requested filter is still loading, then loads devices", async () => {
    holdIf = (url) => url.pathname === "/v1/parameter/tenant";
    await renderForm(
      WORKFLOW_FORM_FIXTURES.BackupWorkflow,
      "site=PDX01&tenant=TenantA&device-id=d2"
    );

    await waitFor(() =>
      expect(
        requests.some((url) => url.pathname === "/v1/parameter/location")
      ).toBe(true)
    );
    expect(pending()).toEqual(["field:device_id", "scope:implicit:device_id"]);
    expect(deviceRequests()).toEqual([]);
    expect((submitButton() as HTMLButtonElement).disabled).toBe(true);

    await release();

    await waitFor(() => expect(formData().device_id).toBe("d2"));
    expect(pending()).toEqual([]);
    expect(context().filters["implicit:device_id"]).toEqual({
      site: { id: "PDX01", type: "Site" },
      tenant: ["TenantA"],
      status: [],
    });
    const [request] = deviceRequests();
    expect(param(request, "site")).toEqual(["PDX01"]);
    expect(param(request, "site_type")).toEqual(["Site"]);
    expect(param(request, "tenant")).toEqual(["TenantA"]);
    expect((submitButton() as HTMLButtonElement).disabled).toBe(false);
  });

  it("renders a shared scope once and settles its filters before its devices", async () => {
    const form: WorkflowFormResponse = {
      schema: {
        type: "object",
        properties: {
          ufm_device_id: { type: "string", title: "UFM" },
          switch_device_ids: {
            type: "array",
            items: { type: "string" },
            minItems: 1,
            title: "Switches",
          },
        },
        required: ["ufm_device_id", "switch_device_ids"],
      },
      ui_schema: {
        "ui:order": ["ufm_device_id", "switch_device_ids"],
        ufm_device_id: {
          "ui:field": "device",
          "ui:options": {
            source: {
              endpoint: "/v1/parameter/device",
              label_key: "name",
              value_key: "id",
              params: { role: "UFM" },
            },
            filters: ["site", "tenant"],
            filterSources: sourcesFor(["site", "tenant"]),
            siteRequired: true,
            filterScope: "fabric",
          },
        },
        switch_device_ids: device(["site", "tenant"], {
          filterScope: "fabric",
          queryParam: "device-id",
        }),
      },
      ui_schema_version: 1,
      requires: ["core-field.device.v1"],
    };
    holdIf = (url) => url.pathname === "/v1/parameter/tenant";
    await renderForm(
      form,
      "site=PDX01&tenant=TenantA&device-id=d1&device-id=d2&device-id=zzz"
    );

    expect(labels("Site")).toHaveLength(1);
    expect(labels("Tenant (optional)")).toHaveLength(1);
    expect(deviceRequests()).toEqual([]);

    await release();

    await waitFor(() =>
      expect(formData().switch_device_ids).toEqual(["d1", "d2"])
    );
    expect(pending()).toEqual([]);
    const ufm = deviceRequests().find((url) => param(url, "role")[0] === "UFM");
    const switches = deviceRequests().find(
      (url) => param(url, "managed_only")[0] === "true"
    );
    for (const url of [ufm, switches]) {
      expect(url && param(url, "site")).toEqual(["PDX01"]);
      expect(url && param(url, "tenant")).toEqual(["TenantA"]);
    }
    expect(formData()).not.toHaveProperty("site");
    expect(formData()).not.toHaveProperty("tenant");
  });

  it("does not settle a device against an optional Site that is still pending", async () => {
    const form: WorkflowFormResponse = {
      schema: {
        type: "object",
        properties: {
          device_ids: {
            type: "array",
            items: { type: "string" },
            title: "Devices",
          },
        },
        required: ["device_ids"],
      },
      ui_schema: {
        device_ids: device(["site", "tenant"], {
          siteRequired: false,
          filterScope: "implicit:device_ids",
          queryParam: "device-id",
        }),
      },
      ui_schema_version: 1,
      requires: ["core-field.device.v1"],
    };
    holdIf = (url) => url.pathname === "/v1/parameter/location";
    await renderForm(form, "site=PDX01&device-id=d1");

    // The unfiltered list (without d1) loads while the Site prefill is still pending.
    await waitFor(() => expect(deviceRequests()).toHaveLength(1));
    await act(async () => {});
    expect(param(deviceRequests()[0], "site")).toEqual([]);
    expect(pending()).toEqual([
      "field:device_ids",
      "scope:implicit:device_ids",
    ]);

    await release();

    await waitFor(() => expect(formData().device_ids).toEqual(["d1"]));
    expect(pending()).toEqual([]);
  });

  it("clears the device when a filter changes, and keeps filters out of the payload", async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.BackupWorkflow,
      "site=PDX01&device-id=d1"
    );
    await waitFor(() => expect(formData().device_id).toBe("d1"));

    await act(async () =>
      context().setFilters("implicit:device_id", { status: ["Active"] }, "user")
    );
    await waitFor(() => expect(formData()).not.toHaveProperty("device_id"));

    await act(async () =>
      context().setFields("field:device_id", { device_id: "d2" }, "user")
    );
    fireEvent.click(submitButton());
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url.pathname).toBe("/v1/workflow/testworkflow");
    expect(posts[0].body).toEqual({ device_id: "d2", trigger: "API" });
  });
});

describe("location and siteField", () => {
  it("prefills SpX tenant change from ?site=&device-id= through the location field", async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayTenantChangeWorkflow,
      "site=PDX01&device-id=d1"
    );

    await waitFor(() => expect(formData().device_id).toBe("d1"));
    expect(formData()).toMatchObject({ site: "PDX01", site_type: "Site" });
    expect(pending()).toEqual([]);
    // Site comes from the location field: the device renders no Site control of its own.
    expect(labels("Site")).toHaveLength(1);
    const [request] = deviceRequests();
    expect(param(request, "site")).toEqual(["PDX01"]);
    expect(param(request, "site_type")).toEqual(["Site"]);
  });

  it("drops a pending device prefill absent from the options of a newly chosen Site", async () => {
    holdIf = (url) => url.pathname === "/v1/parameter/device";
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayTenantChangeWorkflow,
      "site=PDX01&device-id=d1"
    );
    await waitFor(() => expect(deviceRequests()).toHaveLength(1));
    expect(formData().site).toBe("PDX01");

    await act(async () =>
      context().setFields(
        "field:site",
        { site: "RNO1", site_type: "Site" },
        "user"
      )
    );
    await waitFor(() => expect(deviceRequests()).toHaveLength(2));
    // The stale PDX01 response (which has d1) arrives first, then RNO1's.
    await release();

    await waitFor(() => expect(pending()).toEqual([]));
    expect(formData()).not.toHaveProperty("device_id");
    expect(
      rendered.props.some((props) => props.formData?.device_id === "d1")
    ).toBe(false);
  });

  it("requires another namespace when a site change prunes the selected tag", async () => {
    override = (url) =>
      url.pathname === "/v1/parameter/namespace-tag" &&
      url.searchParams.get("location") === "RNO1"
        ? { status: 200, body: [{ name: "ns1" }] }
        : undefined;
    await renderForm(WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow);
    await waitFor(() => expect(formData().namespace_tag).toBe("spectrumx"));

    await act(async () =>
      context().setFields(
        "field:site",
        { site: "RNO1", site_type: "Site" },
        "user"
      )
    );
    await waitFor(() => expect(formData()).not.toHaveProperty("namespace_tag"));

    fireEvent.click(submitButton());
    expect(await screen.findByText("Namespace Tag is required")).toBeTruthy();
    expect(posts).toEqual([]);
  });

  it("never requests dependent options with a mismatched location id and type", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow);
    await act(async () =>
      context().setFields(
        "field:site",
        { site: "PDX01", site_type: "Site" },
        "user"
      )
    );
    await act(async () =>
      context().setFields(
        "field:site",
        { site: "42", site_type: "Module" },
        "user"
      )
    );
    await act(async () =>
      context().setFields(
        "field:site",
        { site: undefined, site_type: undefined },
        "user"
      )
    );
    await act(async () => {});

    const pairs = requests
      .filter(
        (url) =>
          url.pathname === "/v1/parameter/overlay" ||
          url.pathname === "/v1/parameter/namespace-tag"
      )
      .map(
        (url) =>
          `${param(url, "location")[0] ?? ""}/${
            param(url, "location_type")[0] ?? ""
          }`
      );
    expect(new Set(pairs)).toEqual(new Set(["PDX01/Site", "42/Module", "/"]));
    expect(formData()).not.toHaveProperty("site_type");
  });

  it("settles a required dependency that settles empty, and a missed location", async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayTenantChangeWorkflow,
      "site=NOPE&device-id=d1"
    );
    await waitFor(() => expect(pending()).toEqual([]));
    expect(formData()).not.toHaveProperty("site");
    expect(formData()).not.toHaveProperty("device_id");
    expect(deviceRequests()).toEqual([]);
  });
});

describe("apiOptions prefill", () => {
  it("waits for selected-option metadata before prefilling a dependent field", async () => {
    override = (url) =>
      url.pathname ===
      "/v1/workflow/diagnostics/form-options/diagnostic-commands"
        ? {
            status: 200,
            body: {
              items: [{ label: "show version", value: "show version" }],
              meta: {},
            },
          }
        : undefined;

    await renderForm(
      WORKFLOW_FORM_FIXTURES.DiagnosticsWorkflow,
      "site=PDX01&device-id=d1&commands=show%20version",
      "DiagnosticsWorkflow"
    );

    await waitFor(() => expect(pending()).toEqual([]));
    expect(formData().device_ids).toEqual(["d1"]);
    expect(formData().commands).toEqual(["show version"]);
    expect(diagnosticsCommandRequests()).toHaveLength(1);
    expect(param(diagnosticsCommandRequests()[0], "platform")).toEqual([
      "cumulus-linux",
    ]);
  });

  it("matches a value (or an already-shipped alias) once its dependencies settle", async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow,
      "site=PDX01&overlay_id=ov-PDX01&namespace=ns1"
    );
    await waitFor(() => expect(pending()).toEqual([]));
    expect(formData()).toMatchObject({
      site: "PDX01",
      site_type: "Site",
      overlay_id: "ov-PDX01",
      namespace_tag: "ns1",
    });
  });

  it("settles a value absent from the options without writing it", async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow,
      "site=PDX01&overlay_id=nope"
    );
    await waitFor(() => expect(pending()).toEqual([]));
    expect(formData()).not.toHaveProperty("overlay_id");
  });

  it("settles when its options fail to load", async () => {
    override = (url) =>
      url.pathname === "/v1/parameter/overlay"
        ? { status: 500, body: {} }
        : undefined;
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow,
      "site=PDX01&overlay_id=ov-PDX01"
    );
    await waitFor(() => expect(pending()).toEqual([]));
    expect(formData()).not.toHaveProperty("overlay_id");
    expect(screen.getByText(/Could not load Overlay ID options/)).toBeTruthy();
  });

  it("ignores a prefill that arrives after the user picked a value", async () => {
    override = (url) =>
      url.pathname === "/v1/parameter/overlay"
        ? { status: 200, body: [{ name: "ov-PDX01" }, { name: "mine" }] }
        : undefined;
    holdIf = (url) => url.pathname === "/v1/parameter/overlay";
    await renderForm(
      WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow,
      "site=PDX01&overlay_id=ov-PDX01"
    );
    await waitFor(() => expect(held).toHaveLength(1));

    await act(async () =>
      context().setFields("field:overlay_id", { overlay_id: "mine" }, "user")
    );
    await release();

    expect(formData().overlay_id).toBe("mine");
    expect(pending()).toEqual([]);
  });
});

describe("setFields ownership through the context", () => {
  it("throws on a key outside the owner's property and declared sibling", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.SpXOverlayTenantChangeWorkflow);
    expect(() =>
      context().setFields("field:device_id", { site: "PDX01" }, "user")
    ).toThrow(/may not write/);
    expect(() =>
      context().setFields("field:site", { overlay_id: "x" }, "user")
    ).toThrow(/may not write/);
  });
});

describe("submission errors", () => {
  const ready = async () => {
    await renderForm(
      WORKFLOW_FORM_FIXTURES.BackupWorkflow,
      "site=PDX01&device-id=d1"
    );
    await waitFor(() => expect(formData().device_id).toBe("d1"));
  };

  it("disables Cancel during submission and restores navigation after a failure", async () => {
    const cancelLink = () => screen.getByRole("link", { name: "Cancel" });
    await ready();
    expect(cancelLink().getAttribute("href")).toBe("/workflows");

    holdIf = (url) => url.pathname === "/v1/workflow/testworkflow";
    override = (_url, init) =>
      init?.method === "post"
        ? { status: 500, body: { error: "Workflow could not start" } }
        : undefined;
    fireEvent.click(submitButton());
    await waitFor(() => expect(held).toHaveLength(1));
    const cancel = screen.getByRole("button", {
      name: "Cancel",
    }) as HTMLButtonElement;
    expect(cancel.disabled).toBe(true);
    expect(cancel.type).toBe("button");
    expect(screen.queryByRole("link", { name: "Cancel" })).toBeNull();

    await release();
    expect(cancelLink().getAttribute("href")).toBe("/workflows");
  });

  it("shows a 422 field error inline and clears it when the field changes", async () => {
    override = (url, init) =>
      init?.method === "post"
        ? {
            status: 422,
            body: {
              detail: [
                {
                  loc: ["body", "device_id"],
                  msg: "Device is offline",
                  type: "x",
                },
              ],
            },
          }
        : undefined;
    await ready();

    fireEvent.click(submitButton());
    expect(await screen.findByText("Device is offline")).toBeTruthy();
    const devicePicker = labelledControl("Device");
    expect(devicePicker.getAttribute("aria-invalid")).toBe("true");
    expect(devicePicker.getAttribute("aria-describedby")).toContain(
      `${devicePicker.id}__error`
    );
    expect(
      document.getElementById(`${devicePicker.id}__error`)?.textContent
    ).toContain("Device is offline");

    await act(async () =>
      context().setFields("field:device_id", { device_id: "d2" }, "user")
    );
    await waitFor(() =>
      expect(screen.queryByText("Device is offline")).toBeNull()
    );
    expect(devicePicker.getAttribute("aria-invalid")).toBeNull();
    expect(document.getElementById(`${devicePicker.id}__error`)).toBeNull();
  });

  it("supports a legacy string 422 detail as a form-level error", async () => {
    override = (url, init) =>
      init?.method === "post"
        ? { status: 422, body: { detail: "Cannot canonicalize input" } }
        : undefined;
    await ready();

    fireEvent.click(submitButton());
    expect(await screen.findByText("Cannot canonicalize input")).toBeTruthy();
    expect(screen.getByTestId("form-errors")).toBeTruthy();
    expect(screen.queryByText("The workflow input is invalid")).toBeNull();
  });

  it("validates on submit and live afterwards with '<label> is required'", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.SpXOverlayTenantChangeWorkflow);
    expect(screen.queryByText("Site is required")).toBeNull();

    fireEvent.click(submitButton());
    expect(await screen.findByText("Site is required")).toBeTruthy();
    expect(screen.getByText("Ports is required")).toBeTruthy();
    expect(posts).toEqual([]);

    await act(async () =>
      context().setFields(
        "field:site",
        { site: "PDX01", site_type: "Site" },
        "user"
      )
    );
    await waitFor(() =>
      expect(screen.queryByText("Site is required")).toBeNull()
    );
  });

  it("does not reapply a default after a required apiOptions field is cleared", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.SpXOverlayDeletionWorkflow);
    fireEvent.click(
      await screen.findByRole("button", { name: "Clear selection" })
    );
    await waitFor(() => expect(formData()).not.toHaveProperty("namespace_tag"));

    fireEvent.click(submitButton());

    expect(await screen.findByText("Namespace Tag is required")).toBeTruthy();
    expect(posts).toEqual([]);
  });
});

describe("variant rows", () => {
  it("labels native mode radios and keeps per-mode drafts out of the inactive payload", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.IBPKeyMemberAddWorkflow);
    const group = screen.getByRole("radiogroup", { name: "Input method" });
    const interfaces = screen.getByRole("radio", { name: "By Interfaces" }) as HTMLInputElement;
    const guids = screen.getByRole("radio", { name: "By GUIDs" }) as HTMLInputElement;
    expect(group.getAttribute("aria-labelledby")).toBe(labels("Input method")[0].id);
    expect(interfaces.tagName).toBe("INPUT");
    expect(interfaces.type).toBe("radio");
    expect(interfaces.name).toBeTruthy();
    expect(interfaces.name).toBe(guids.name);
    expect(interfaces.checked).toBe(true);
    expect(guids.checked).toBe(false);
    expect(interfaces.required || guids.required).toBe(false);

    fireEvent.change(screen.getByRole("textbox", { name: "UFM Host" }), { target: { value: "ufm-1.lab" } });
    fireEvent.change(screen.getByRole("textbox", { name: "PKey" }), { target: { value: "0x8001" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Device 1" }), { target: { value: "hca01" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Interface 1" }), { target: { value: "mlx5_0" } });
    const membership = () => screen.getByRole("combobox", { name: "Membership Type for row 1" });
    fireEvent.keyDown(membership(), { key: "l" });
    expect(membership().textContent).toBe("limited");
    fireEvent.click(guids);
    fireEvent.change(screen.getByRole("textbox", { name: "GUID 1" }), { target: { value: "0x0011223344556677" } });
    fireEvent.keyDown(membership(), { key: "f" });
    fireEvent.click(interfaces);
    expect((screen.getByRole("textbox", { name: "Device 1" }) as HTMLInputElement).value).toBe("hca01");
    expect(membership().textContent).toBe("limited");
    fireEvent.click(guids);
    expect((screen.getByRole("textbox", { name: "GUID 1" }) as HTMLInputElement).value).toBe("0x0011223344556677");
    expect(membership().textContent).toBe("full");
    fireEvent.click(screen.getByRole("button", { name: "Add Members" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ host: "ufm-1.lab", pkey: "0x8001", guids: ["0x0011223344556677"], guid_memberships: ["full"] });
  });

  it.each(["ui:disabled", "ui:readonly"])("locks native variant controls for %s", async (setting) => {
    const form = structuredClone(WORKFLOW_FORM_FIXTURES.IBPKeyMemberAddWorkflow);
    form.ui_schema.interfaces = { ...(form.ui_schema.interfaces as object), [setting]: true };
    await renderForm(form);
    const interfaces = screen.getByRole("radio", { name: "By Interfaces" }) as HTMLInputElement;
    const guids = screen.getByRole("radio", { name: "By GUIDs" }) as HTMLInputElement;
    expect(interfaces.disabled && guids.disabled).toBe(true);
    expect((screen.getByRole("combobox", { name: "Membership Type for row 1" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(guids);
    expect(interfaces.checked).toBe(true);
    expect(guids.checked).toBe(false);
    expect(screen.queryByRole("textbox", { name: "GUID 1" })).toBeNull();
  });

  it("leaves missing native row selections to schema validation", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.IBPKeyMemberAddWorkflow);
    fireEvent.change(screen.getByRole("textbox", { name: "Device 1" }), { target: { value: "hca01" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Interface 1" }), { target: { value: "mlx5_0" } });
    const membership = screen.getByRole("combobox", { name: "Membership Type for row 1" });
    expect(membership.hasAttribute("required")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Add Members" }));
    await waitFor(() => expect(membership.getAttribute("aria-invalid")).toBe("true"));
    expect(await screen.findByText("Membership Type is required in row 1.")).toBeTruthy();
    expect(membership.getAttribute("aria-describedby")).toContain("__error");
    expect(posts).toEqual([]);
  });

  const config: VariantRowsFieldOptions = {
    ownedProperties: ["interfaces"],
    modes: [
      {
        id: "interfaces",
        label: "By Interfaces",
        columns: [
          {
            arrayProperty: "interfaces",
            itemProperty: "device",
            label: "Device",
            kind: "text",
            required: true,
          },
          {
            arrayProperty: "interfaces",
            itemProperty: "interface",
            label: "Interface",
            kind: "text",
            required: true,
          },
        ],
      },
    ],
    minimumRows: 1,
  };

  it("retains rendered row numbers when blank rows are skipped during validation", () => {
    expect(
      validateVariantRowsValues(config, {
        interfaces: [
          { device: "", interface: "" },
          { device: "leaf-1", interface: "" },
        ],
      })
    ).toEqual(["Interface is required in row 2."]);
  });

  it("reports an invalid variant-row pattern instead of throwing", () => {
    const invalid = structuredClone(config);
    invalid.modes[0].columns[0].pattern = "(?P<device>.+)";
    const data = {
      interfaces: [{ device: "leaf-1", interface: "mlx5_0" }],
    };

    expect(() => validateVariantRowsValues(invalid, data)).not.toThrow();
    expect(validateVariantRowsValues(invalid, data)).toContain(
      "Device has an invalid validation pattern."
    );
  });

  it("associates field validation errors with the variant-row group", async () => {
    await renderForm(WORKFLOW_FORM_FIXTURES.IBPKeyMemberAddWorkflow);
    const group = screen.getByRole("group", { name: "Interfaces" });
    const device = screen.getByRole("textbox", { name: "Device 1" });
    expect(device.hasAttribute("aria-invalid")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Add Members" }));

    await waitFor(() =>
      expect(device.getAttribute("aria-invalid")).toBe("true")
    );
    expect(group.getAttribute("aria-describedby")).toContain(
      `${group.id}__error`
    );
    expect(device.getAttribute("aria-describedby")).toContain(
      `${group.id}__error`
    );
    expect(
      document.getElementById(`${group.id}__error`)?.textContent
    ).toContain("At least 1 row is required.");
  });
});

describe("form-only minItems on an optional list", () => {
  // Like Device Status on the site workflows: a model default, and a form-only
  // `minItems: 1` that asks for at least one status.
  const statusForm: WorkflowFormResponse = {
    schema: {
      type: "object",
      properties: {
        status: {
          type: "array",
          items: { type: "string" },
          default: ["Active"],
          minItems: 1,
          title: "Status",
        },
      },
    },
    ui_schema: {
      status: {
        "ui:field": "apiOptions",
        "ui:title": "Device Status",
        "ui:options": {
          source: {
            endpoint: "/v1/parameter/status",
            label_key: "name",
            value_key: "name",
          },
        },
      },
    },
    ui_schema_version: 1,
    requires: ["core-field.api-options.v1"],
  };

  it("keeps a cleared list as [] so 'at least one' blocks the submission", async () => {
    await renderForm(statusForm);
    fireEvent.click(
      await screen.findByRole("button", { name: "Remove Active" })
    );
    await waitFor(() => expect(formData().status).toEqual([]));

    fireEvent.click(submitButton());
    expect(
      await screen.findByText("At least 1 Device Status is required")
    ).toBeTruthy();
    const picker = labelledControl("Device Status");
    expect(picker.getAttribute("aria-invalid")).toBe("true");
    expect(picker.getAttribute("aria-describedby")).toContain(
      `${picker.id}__error`
    );
    expect(posts).toEqual([]);
  });

  it("shares selections across groups and selects or clears each value once", async () => {
    const groupedStatusForm = structuredClone(statusForm);
    const statusUi = groupedStatusForm.ui_schema.status as {
      "ui:options": Record<string, unknown>;
    };
    statusUi["ui:options"] = {
      presentation: "grouped-checkboxes",
      selectAll: true,
      showDescriptions: true,
      metaText: { key: "matching_device_count", label: "Matching devices" },
      source: {
        endpoint: "/v1/parameter/status",
        response: "options-v1",
        label_key: "label",
        value_key: "value",
      },
    };
    override = (url) =>
      url.pathname === "/v1/parameter/status"
        ? {
            status: 200,
            body: {
              items: [
                {
                  value: "Active",
                  label: "Active",
                  group: "Current",
                  description: "In use",
                },
                { value: "Active", label: "Active", group: "All statuses" },
                { value: "Planned", label: "Planned", group: "All statuses" },
              ],
              meta: {
                matching_device_count: 2,
                warnings: ["Check device status"],
              },
            },
          }
        : undefined;
    await renderForm(groupedStatusForm);

    const active = await screen.findAllByRole("checkbox", { name: "Active" });
    expect(active).toHaveLength(2);
    expect(screen.getByRole("group", { name: "Current" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "All statuses" })).toBeTruthy();
    expect(screen.getByText("In use")).toBeTruthy();
    expect(screen.getByText("Matching devices: 2")).toBeTruthy();
    expect(screen.getByText("Check device status")).toBeTruthy();

    fireEvent.click(active[0]);
    await waitFor(() => expect(formData().status).toEqual([]));
    for (const checkbox of active) {
      expect((checkbox as HTMLInputElement).checked).toBe(false);
    }

    fireEvent.click(active[1]);
    await waitFor(() => expect(formData().status).toEqual(["Active"]));
    for (const checkbox of active) {
      expect((checkbox as HTMLInputElement).checked).toBe(true);
    }

    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    await waitFor(() => expect(formData().status).toEqual(["Active", "Planned"]));
    for (const checkbox of screen.getAllByRole("checkbox")) {
      expect((checkbox as HTMLInputElement).checked).toBe(true);
    }
    const selectAll = screen.getByRole("button", { name: "Select all" });
    expect((selectAll as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(formData().status).toEqual([]));
  });

  it("associates grouped checkboxes with their label and validation error", async () => {
    const groupedStatusForm = structuredClone(statusForm);
    const statusUi = groupedStatusForm.ui_schema.status as {
      "ui:options": Record<string, unknown>;
    };
    statusUi["ui:options"] = {
      ...statusUi["ui:options"],
      presentation: "grouped-checkboxes",
    };
    await renderForm(groupedStatusForm);

    const active = await screen.findByRole("checkbox", { name: "Active" });
    fireEvent.click(active);
    await waitFor(() => expect(formData().status).toEqual([]));
    fireEvent.click(submitButton());

    expect(
      await screen.findByText("At least 1 Device Status is required")
    ).toBeTruthy();
    const group = screen.getByRole("group", { name: "Device Status" });
    expect(group.getAttribute("aria-describedby")).toContain(
      `${group.id}__error`
    );
    expect(active.getAttribute("aria-invalid")).toBe("true");
    expect(active.getAttribute("aria-describedby")).toContain(
      `${group.id}__error`
    );
  });
});

describe("launcher load errors", () => {
  it("shows an unavailable plugin form's generic diagnostic with Return to Workflows and no Try again", () => {
    render(
      <FormUnavailable
        title="New Acme workflow"
        error={{
          kind: "unavailable",
          message: "The form failed validation.",
          diagnostic:
            "This workflow form is unavailable because its plugin failed form validation.",
        }}
        onRetry={() => {}}
      />
    );
    expect(
      screen.getByText(
        "This workflow form is unavailable because its plugin failed form validation."
      )
    ).toBeTruthy();
    expect(screen.getByText("Return to Workflows")).toBeTruthy();
    expect(screen.queryByText("Try again")).toBeNull();
  });

  it("offers Try again only for transient failures", () => {
    render(
      <FormUnavailable
        title="New Acme workflow"
        error={{ kind: "http_error", status: 500, message: "HTTP 500" }}
        onRetry={() => {}}
      />
    );
    expect(screen.getByText("Try again")).toBeTruthy();
    cleanup();

    render(
      <FormUnavailable
        title="New Acme workflow"
        error={{ kind: "unsupported", message: "Upgrade the UI." }}
        onRetry={() => {}}
      />
    );
    expect(screen.getByText("This form needs a newer UI")).toBeTruthy();
    expect(screen.queryByText("Try again")).toBeNull();
  });
});
