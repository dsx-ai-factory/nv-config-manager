# Roadmap

NVIDIA Config Manager is mature, stable, and actively supported. Ongoing work
includes scaling, reliability, security fixes and improvements, bug fixes, and
compatibility updates alongside the major features below. Additional major
features will be driven primarily by customer and community needs.

This roadmap describes current priorities. Timeframes and target releases may
change as requirements and priorities evolve.

## H1 2027

### Planned features

The following major features are targeted for version 1.5.0:

- **Kata Containers support** — merged to `main`; awaiting release. See
  [RuntimeClass support (#591)](https://github.com/dsx-ai-factory/nv-config-manager/pull/591)
  and the [resource-budget follow-up (#613)](https://github.com/dsx-ai-factory/nv-config-manager/pull/613).
- **IPv6 support** — planned.
- **Nautobot 3.x support** — planned.

## Tracking progress

Feature entries link to tracking issues, merged pull requests, or commits where
available. Work merged to `main` is marked as awaiting release until it ships.

When features ship, move their entries from "Planned features" into a subsection
named for the released version under the corresponding timeframe (for example,
`### 1.5.0` under `## H1 2027`) and link to its release notes. Keep any remaining
planned features separate and update their targets as needed. Release notes in
[CHANGELOG.md](CHANGELOG.md) describe the complete contents of each release.

## Feedback and feature requests

Start a [GitHub Discussion](https://github.com/dsx-ai-factory/nv-config-manager/discussions)
for a new feature, describing your use case and requirements. Maintainers review
customer and community requests to inform future priorities.

Report bugs through [GitHub Issues](https://github.com/dsx-ai-factory/nv-config-manager/issues).
