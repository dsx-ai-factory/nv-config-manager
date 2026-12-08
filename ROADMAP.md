# Roadmap

Ongoing work includes scaling, reliability, security fixes and improvements,
bug fixes, and compatibility updates alongside the major features below.

This roadmap describes current priorities. Target timeframes and feature scope
may change as requirements and priorities evolve.

## H1 2027

### Kata Containers support

- Update the Helm chart to support selecting Kata RuntimeClasses and
  configuring resource budgets.
- **Status:** Merged to `main`; awaiting release.
- Related pull requests:
  - [RuntimeClass support (#591)](https://github.com/dsx-ai-factory/nv-config-manager/pull/591)
  - [Optional resource budgets (#613)](https://github.com/dsx-ai-factory/nv-config-manager/pull/613)

### IPv6 support for DHCP and ZTP

- Add DHCPv6 address reservations and configuration management.
- Support IPv6 access to ZTP HTTP and SFTP services.
- Allow IPv4 and IPv6 services to operate alongside each other.
- **Status:** Merged to `main`; awaiting release.
- Related pull requests:
  - [INI configuration cleanup (#618)](https://github.com/dsx-ai-factory/nv-config-manager/pull/618)
  - [IPv6 application and chart support (#619)](https://github.com/dsx-ai-factory/nv-config-manager/pull/619)
  - [IPv6 Air simulation updates (#620)](https://github.com/dsx-ai-factory/nv-config-manager/pull/620)
  - [IPv6 CI and integration coverage (#621)](https://github.com/dsx-ai-factory/nv-config-manager/pull/621)

### Nautobot 3.x support

- Add compatibility with Nautobot 3.x as a DCIM source for network inventory
  and intended configuration data.
- **Status:** Planned.

### DHCP reservation quarantine and dashboard

- Isolate invalid reservations so healthy DHCP configuration updates can continue.
- Surface isolated invalid reservations in the DHCP dashboard.
- **Status:** Planned.

## Feedback and feature requests

Start a [GitHub Discussion](https://github.com/dsx-ai-factory/nv-config-manager/discussions)
for a new feature, describing your use case and requirements. Maintainers review
customer and community requests to inform future priorities.

Report bugs through [GitHub Issues](https://github.com/dsx-ai-factory/nv-config-manager/issues).
