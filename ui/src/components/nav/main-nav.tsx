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
import { HorizontalNav } from "@nvidia/foundations-react-core/HorizontalNav";
import { ChevronDown, Menu } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { siteConfig } from "@/config/site";
import { cn } from "@/lib/utils";
import type { NavItem } from "@/types/nav.types";
import { ResourceLink, useResources } from "./resources";

const routeClassName = cn(
  "h-[42px] px-3 hover:bg-surface-sunken",
  "[--border-color-interaction-selected:var(--color-brand)]",
  "min-[50rem]:h-[55px] min-[50rem]:px-1 lg:px-1.5 xl:px-3 [--nav-padding-x:6px]",
  "max-[50rem]:rounded-[4px] max-[50rem]:data-active:bg-[var(--app-accent-subtle)]",
  "max-[50rem]:before:hidden max-[50rem]:after:hidden",
);

function ResourceGroups({
  resources,
  message,
  onSelect,
}: ReturnType<typeof useResources> & { onSelect: () => void }) {
  if (!resources) {
    return <p role="status" className="p-2 text-secondary">{message}</p>;
  }

  const groups = [
    { title: "API documentation", links: resources.documentation },
    { title: "Monitoring", links: resources.monitoring },
    { title: "Infrastructure", links: resources.infrastructure },
  ];
  return groups.map(
    ({ title, links }) =>
      links.length > 0 && (
        <section key={title} className="border-base py-density-md not-first:border-t">
          <h2 className="mx-density-md my-density-xs text-label-semibold-sm text-secondary">
            {title}
          </h2>
          {links.map((resource) => (
            <ResourceLink key={resource.name} resource={resource} compact onClick={onSelect} />
          ))}
        </section>
      ),
  );
}

export function MainNav({ items }: { items: NavItem[] }) {
  const pathname = usePathname();
  const resourceState = useResources();
  const activeHref = items.find(
    ({ href, activePaths }) =>
      href &&
      [href, ...(activePaths ?? [])].some(
        (path) => pathname === path || pathname.startsWith(`${path}/`),
      ),
  )?.href;
  const [mobileOpen, setMobileOpen] = useState(false);
  const [resourcesOpen, setResourcesOpen] = useState(false);
  const nav = useRef<HTMLElement>(null);
  const primaryNav = useRef<HTMLDivElement>(null);
  const resources = useRef<HTMLDivElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const resourcesButton = useRef<HTMLButtonElement>(null);

  function closeNavigation() {
    setMobileOpen(false);
    setResourcesOpen(false);
  }

  function handleResourceSelect() {
    const trigger = mobileOpen ? menuButton.current : resourcesButton.current;
    closeNavigation();
    trigger?.focus({ preventScroll: true });
  }

  useEffect(() => {
    const navigation = nav.current;
    const desktop = window.matchMedia("(min-width: 50rem)");
    let wasDesktop = desktop.matches;

    function onBreakpointChange(event: MediaQueryListEvent | FocusEvent) {
      if (desktop.matches === wasDesktop) return;
      if (event instanceof FocusEvent && event.relatedTarget) return;
      wasDesktop = desktop.matches;
      const focused = event instanceof FocusEvent ? event.target : document.activeElement;
      closeNavigation();
      if (!(focused instanceof Node)) return;
      if (desktop.matches) {
        const inResourceList =
          focused !== resourcesButton.current && resources.current?.contains(focused);
        if (focused === menuButton.current || inResourceList) {
          resourcesButton.current?.focus();
        }
      } else if (primaryNav.current?.contains(focused)) {
        menuButton.current?.focus();
      }
    }

    desktop.addEventListener("change", onBreakpointChange);
    navigation?.addEventListener("focusout", onBreakpointChange);
    return () => {
      desktop.removeEventListener("change", onBreakpointChange);
      navigation?.removeEventListener("focusout", onBreakpointChange);
    };
  }, []);

  useEffect(() => {
    if (!mobileOpen && !resourcesOpen) return;
    function dismiss(event: Event) {
      if (!(event.target instanceof Node)) return;
      if (!nav.current?.contains(event.target)) closeNavigation();
      else if (!resources.current?.contains(event.target)) setResourcesOpen(false);
    }
    function onEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (resourcesOpen) {
        setResourcesOpen(false);
        resourcesButton.current?.focus();
      } else {
        closeNavigation();
        menuButton.current?.focus();
      }
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("focusin", dismiss);
    document.addEventListener("keydown", onEscape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("focusin", dismiss);
      document.removeEventListener("keydown", onEscape);
    };
  }, [mobileOpen, resourcesOpen]);

  return (
    <nav
      ref={nav}
      aria-label="Main navigation"
      className="flex min-w-0 flex-1 items-center gap-2 lg:gap-8"
    >
      <button
        type="button"
        ref={menuButton}
        aria-label="Toggle navigation"
        aria-controls="primary-navigation"
        aria-expanded={mobileOpen}
        onClick={() => setMobileOpen(!mobileOpen)}
        className="flex size-[34px] shrink-0 items-center justify-center rounded-[4px] text-secondary hover:bg-surface-sunken aria-expanded:bg-surface-sunken min-[50rem]:hidden"
      >
        <Menu size={18} aria-hidden="true" />
      </button>
      <Link
        href="/"
        className="flex min-w-0 items-center text-body-bold-md max-[360px]:text-body-bold-sm sm:text-body-bold-lg sm:leading-[26px]"
        aria-label={siteConfig.name}
        onClick={closeNavigation}
      >
        <span>{siteConfig.name}</span>
      </Link>
      <div
        ref={primaryNav}
        id="primary-navigation"
        className={cn(
          "flex-1 min-[50rem]:flex min-[50rem]:items-center",
          "max-[50rem]:absolute max-[50rem]:inset-x-0 max-[50rem]:top-full",
          "max-[50rem]:max-h-[calc(100dvh-56px)] max-[50rem]:overflow-y-auto",
          "max-[50rem]:border-y max-[50rem]:border-base max-[50rem]:bg-surface-base",
          "max-[50rem]:px-3 max-[50rem]:py-2 max-[50rem]:shadow-lg",
          !mobileOpen && "hidden",
        )}
      >
        {/* The outer nav provides a single landmark for the routes and Resources. */}
        <HorizontalNav
          role="presentation"
          value={activeHref ?? ""}
          className={cn(
            "min-w-0 max-[50rem]:[&_.nv-tabs-scroll-container]:grid",
            "max-[50rem]:[&_.nv-tabs-scroll-container]:grid-cols-2",
            "[&_.nv-tabs-scroll-container]:gap-[5px] min-[50rem]:[&_.nv-tabs-scroll-container]:gap-0.5 xl:[&_.nv-tabs-scroll-container]:gap-2",
          )}
          items={items.flatMap(({ href, title, disabled }) => {
            if (!href) return [];
            return [{ value: href, href, children: title, disabled, className: routeClassName }];
          })}
          renderLink={({ href, children }) => (
            <Link href={href} onClick={closeNavigation}>
              {children}
            </Link>
          )}
        />
        <div ref={resources} className="relative ml-auto">
          <button
            ref={resourcesButton}
            type="button"
            aria-expanded={resourcesOpen}
            aria-controls="resource-links"
            onClick={() => setResourcesOpen(!resourcesOpen)}
            className="flex w-full items-center justify-between gap-1.5 rounded-[4px] px-3 py-3 text-label-regular-md text-secondary hover:bg-surface-sunken hover:text-primary aria-expanded:bg-surface-sunken aria-expanded:text-primary min-[50rem]:px-2 min-[50rem]:py-2"
          >
            Resources
            <ChevronDown
              size={14}
              aria-hidden="true"
              className={resourcesOpen ? "rotate-180" : ""}
            />
          </button>
          <div
            id="resource-links"
            tabIndex={-1}
            hidden={!resourcesOpen}
            className={cn(
              "max-h-[45vh] overflow-y-auto rounded-[6px] border border-base bg-surface-base px-2 py-1",
              "min-[50rem]:absolute min-[50rem]:right-0 min-[50rem]:top-[calc(100%+6px)]",
              "min-[50rem]:max-h-[calc(100dvh-64px)] min-[50rem]:w-[238px] min-[50rem]:shadow-lg",
            )}
          >
            {resourcesOpen && <ResourceGroups {...resourceState} onSelect={handleResourceSelect} />}
          </div>
        </div>
      </div>
    </nav>
  );
}
