# NVIDIA Config Manager docs

This directory contains the Fern documentation site for NVIDIA Config Manager.

## Local preview

Run these commands from the repository root:

```sh
make docs-live
```

For one-off checks:

```sh
make openapi-check
make docs-lint
make docs-lint-fern
make docs-preview
```

## Editing

- Content pages live under `docs/**/*.mdx`.
- Navigation is defined in `docs/fern/docs.yml`.
- DCIM integrations follow [Contribute a DCIM Provider](development/contributing-dcim-provider.mdx); keep generic service documentation provider-neutral and put bundled Nautobot behavior in the Nautobot documentation.
- OpenAPI specs are generated into `docs/api-specs/` with `make openapi`.
- Installer TUI screenshots are generated into `docs/assets/images/installer/` with `make docs-screenshots`.
- DSX Air sim TUI screenshots are generated into `docs/assets/images/air-sim/` with `make docs-air-sim-screenshots`.
- Next.js UI screenshots are generated under `docs/assets/images/`, including `workflows/` and `pages/`, with `make docs-ui-screenshots`.

## Programmatic UI screenshots

The Next.js UI screenshots use `ui/playwright.docs.config.ts` and the
docs-only specs in `ui/tests/docs-screenshots/`. The specs start the UI, serve
mocked workflow API data, prepopulate workflow forms with stable URL
parameters, capture workflow page states, and write PNGs to
their matching directories under `docs/assets/images/`.

`pages.spec.ts` captures the Explore, Device configurations, and DHCP pages as
`explore.png`, `configs.png`, and `lease-dashboard.png`, and the pages of one device as
`device-files.png`, `device-file.png`, `device-file-history.png`, and
`device-file-comparison.png`, in both light and dark mode under
`docs/assets/images/pages/light/` and `docs/assets/images/pages/dark/`.
Page captures use a 1440 px browser viewport
and include navigation with the selected tab, the page heading, and all content.

`hyperreachReports.spec.ts` captures Connected Host Metadata results and the
cable-validation report, including intended interface labels and observed LLDP port
descriptions. Its sanitized fixtures cover matching metadata and differing naming
conventions; the cable report fixture includes the formatter's Excel download.

Live screenshots against `https://nvcm.air` are also possible when the browser
is launched through the DSX Air SOCKS tunnel, but those are less reproducible
because they depend on simulation state, credentials, and workflow timing.

Fern publishing in GitHub Actions uses a repository secret named `FERN_TOKEN`.
