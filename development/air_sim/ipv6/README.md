# DHCPv6 and dual-stack serving in Air

Use a dedicated simulation. Factory Cumulus DHCPv6/ZTP remains outside this test;
manually enable the client after the server is ready. This fixture tests both
IPv4 DORA and DHCPv6 Solicit/Advertise/Request/Reply using synthetic reservations
stored in Nautobot, then exercises a real switch client.

## Cluster and service configuration

Set `ipv6_enabled: true` in the Air simulation YAML before creating it. The
bootstrap creates a dual-stack Kind cluster, enables IPv6 forwarding, adds
`fd00:6e76:636d:1::2/64` to the internal OOB interface, and provisions the MetalLB
pool `fd00:6e76:636d:18::ff00/120`. Keep the internal interface's link-local IPv6
address: the setup script must flush IPv4 addresses only.

Build the application and Kea images from this checkout and load them into the
simulation's Kind cluster. Deploy the normal installer configuration, then layer
`values-ipv6.yaml` **after** the generated values and size profile in the Helm
upgrade. These addresses are specific to a fresh lab using Docker's
`172.18.0.0/16` network; adjust the overlay if the Docker network differs.

| Service | IPv4 | IPv6 |
| --- | --- | --- |
| DHCP: `dhcp-service` / `dhcp-service-v6` | 172.18.255.202 | fd00:6e76:636d:18::ff02 |
| ZTP: `ztp-service` / `ztp-service-v6` | 172.18.255.201 | fd00:6e76:636d:18::ff01 |

The cluster and the LB provider must support both address families. The chart
keeps IPv4 defaults; `networkDhcp.dhcp6.enabled` opts into UDP 547, Kea6,
configuration refresh/sync, and health checks for both families. Each Kea pod
binds unicast to its own IPv6 address from `status.podIPs`; the shared Redis
payload contains no pod-specific addresses. IPv6 reconciliation has its own
verified hash, heartbeat, and metrics port (9092).

Each family has its own Service, VIP, provider configuration, and source ranges.
Set one address per `staticIP`; DHCPv6 uses `networkDhcp.dhcp6.ingress`, and
IPv6 ZTP uses `networkZtp.ipv6.ingress`. Both use local traffic routing to
preserve client IPs. For AWS annotations and family-specific DNS, see the
[AWS NLB IPv6 guide](../../../docs/dhcp/index.mdx#aws-nlb-ipv6-configuration).

## Seed the synthetic Nautobot record

Run on `oob-mgmt-server`, from the checkout. Bootstrap data must have loaded.
The schema field on Nautobot's ConfigContext model is `config_context_schema`.

```bash
kubectl exec -i -n nv-config-manager deploy/nv-config-manager-nautobot -c nautobot -- \
  nautobot-server nbshell --quiet-load \
  --command "$(cat development/air_sim/ipv6/seed_nautobot.py)" \
  < development/air_sim/ipv6/nautobot-static-data.json
kubectl rollout restart deploy/nv-config-manager-dhcp-refresh -n nv-config-manager
kubectl rollout status deploy/nv-config-manager-dhcp-refresh -n nv-config-manager
```

Wait for both configuration-sync containers to report `in-sync` and for the DHCP
pod to become Ready. A successful health check alone does not prove a lease can
be acquired: always run the wire probes below.

## Load balancers and lease exchanges

Verify each Service has only its assigned family in `status.loadBalancer.ingress`.
These commands run on `oob-mgmt-server`. Stop any test DHCPv6 relay before using
the synthetic probe, because both bind UDP 547. The probes require root and use
only the synthetic fixture identifiers. Each probe binds the configured local
relay/link address so packet captures can verify source preservation.

```bash
kubectl get svc -n nv-config-manager \
  nv-config-manager-dhcp-service nv-config-manager-dhcp-service-v6 \
  nv-config-manager-ztp-service nv-config-manager-ztp-service-v6
curl -4 --fail http://172.18.255.201/healthcheck
curl -6 --fail 'http://[fd00:6e76:636d:18::ff01]/healthcheck'
sudo python3 development/air_sim/ipv6/dhcpv4_probe.py --server 172.18.255.202
sudo python3 development/air_sim/ipv6/dhcpv6_probe.py \
  --server fd00:6e76:636d:18::ff02 --link-address fd00:6e76:636d:1::2 \
  --duid 00:03:00:01:02:00:00:00:06:01 --expected-ip fd00:6e76:636d:1::101
```

Expected addresses are `10.100.1.101` and `fd00:6e76:636d:1::101`.
The DHCPv6 probe acts as a relay and checks the actual Advertise/Reply; it does
not configure an interface. The switch test below proves interface acquisition.

For HTTP artifact retrieval, use a temporary writer pod to put a disposable file and an initialized
`manifest.json` on the ZTP image PVC (the serving containers mount it read-only).
Place the file under
`/mnt/images/ipv6-test/1.0/probe.txt` and fetch
`/v1/files/ipv6-test/1.0/probe.txt` through both ZTP LB addresses. Compare the
returned bytes. This validates server-side serving without invoking factory ZTP.

## Manually enable a switch client

Connect the switch's `swp1` directly to the server's internal `eth1`. Bring the
switch interface up, enable IPv6, and keep its link-local address. On the server,
run an ISC DHCPv6 relay after completing the synthetic probe. Replace
`<kind-bridge>` with the interface shown by `ip -6 route get` for the DHCP LB.

```bash
sudo dhcrelay -6 -d -pf /run/nvcm-ipv6-relay.pid \
  -l fd00:6e76:636d:1::2%eth1 \
  -u fd00:6e76:636d:18::ff02%<kind-bridge>
```

On the Cumulus test switch, configure the client through NVUE. Use console or
link-local SSH access for this lab so changes to global addressing cannot drop
your management connection. Clear the earlier standalone test client first if
resuming an older lab; do not run two DHCPv6 clients on the interface.

The test interface must have no conflicting static address configuration. The
5.16.1 Air image rejects the combination of a static IPv4 address and a DHCPv6
client on the same interface. In this disposable lab, remove that static address
through NVUE before applying (use `nv unset interface swp1 ipv4 address` if it is
present). Inspect `nv config diff` before applying.

```bash
nv set interface swp1 link state up
nv set interface swp1 ipv4 dhcp-client state disabled
nv set interface swp1 ipv6 state enabled
nv set interface swp1 ipv6 dhcp-client state enabled
nv set interface swp1 ipv6 dhcp-client set-hostname disabled
nv config diff
nv config apply
nv show interface swp1 ipv6 dhcp-client
nv show interface swp1 ipv6 address
```

NVUE starts and manages the client; do not replace it with a manually invoked
`dhclient`. Read its native DUID from the `default-duid` entry in
`/var/lib/dhcp/dhclient6.swp1.leases` (root access required). Convert the escaped
bytes to colon-separated hex and replace the switch reservation's `duid` in
`nautobot-static-data.json` with that value, then re-run the seed and refresh
steps above. The checked-in DUID is an example from this lab, not a stable
identifier for every new simulation. Do not edit the switch's client DUID to
match the fixture. If reusing this fixture, clear any old test lease for
`fd00:6e76:636d:1::102` that belongs to the previous synthetic DUID through the
DHCP API before requesting the address again.

The fixture reserves `fd00:6e76:636d:1::102` for the switch. To force a fresh
exchange after the updated reservation has synced, disable and re-enable the
client through NVUE, applying each change:

```bash
nv set interface swp1 ipv6 dhcp-client state disabled
nv config apply
nv set interface swp1 ipv6 dhcp-client state enabled
nv config apply
nv show interface swp1 ipv6 address
ip -6 addr show swp1
```

This flow was validated on the available Cumulus VX 5.16.1 image. As of Cumulus
5.19, ZTP over DHCP is not supported over IPv6; DHCPv6 can still allocate switch
addresses outside bringup. See the public
[DHCP guide](../../../docs/dhcp/index.mdx#enable-dhcpv6-and-dual-stack-services).

Require the expected **dynamic** IPv6 address on the switch, a matching Kea6
lease, and relay logs containing Solicit, Advertise, Request, and Reply. DHCPv6
does not supply a default router; route/RA configuration is a separate step.

## Cleanup

Disable the test client with `nv set interface swp1 ipv6 dhcp-client state disabled`
and `nv config apply`. Stop the dedicated relay using its recorded PID file. Delete the
`ipv6-air-static-dhcp` ConfigContext, refresh both DHCP configurations, remove the
disposable artifact, and delete the dedicated simulation when no longer needed.
Keep Air cloud-init objects scoped by simulation ID so creating a new lab cannot
modify another simulation's template.

Cloud-init UserConfigs remain available while their simulation exists so the lab
can be rebuilt. Explicit helper teardown removes scoped configs. When a lab is
deleted or expires through Air, its creator-marked configs are pruned on a later
helper launch by the same creator after Air confirms the owning simulation no
longer exists. Cleanup runs only when creating a new simulation, is best effort,
and preserves unmarked templates, other creators' configs, and live simulations.
Older unmarked per-simulation templates require explicit owner cleanup.


## Verify client IP preservation

Check all four external Services have `ipFamilyPolicy: SingleStack`, the expected
`ipFamilies`, and `externalTrafficPolicy: Local`. Confirm the IPv4 DHCP Service
exposes UDP 67 only and the IPv6 DHCP Service exposes UDP 547 only.

For each family, capture traffic at the selected application pod while running
the DHCP probes and HTTP/SFTP downloads from the switch or relay. The packet
source must equal the actual device address (or relay address for relayed DHCP),
not a node or load-balancer address. For ZTP, verify a registered device can
retrieve its own artifact and a different unregistered source is rejected.
Inspect DNS independently: A answers must target the IPv4 VIP, and AAAA answers
the IPv6 VIP. Successful downloads or lease allocation alone do not prove source
preservation. Repeat after failover to another Ready pod/node.


The server bootstrap removes the legacy broad destination masquerade rule and
admits only the OOB-to-Kind VIP pool's device ports through Docker bridge
isolation. It retains Docker's normal outbound masquerade rules. For retained
labs, apply the updated setup script's forwarding section before checking source
addresses; do not use SNAT to make the probes pass.

An SSH session on Cumulus can inherit the management VRF. Run device traffic
checks in the default VRF, where `swp1` and its DHCPv6 address live:

```bash
sudo ip vrf exec default curl --noproxy '*' --fail \
  'http://[fd00:6e76:636d:18::ff01]/v1/files/ipv6-test/1.0/probe.txt'
```

Ensure that VRF has a route to `fd00:6e76:636d:18::/64` through the lab server.
A link-local next hop on `swp1` also works with the client's DHCPv6 `/128` address.
Use the same VRF for SFTP and compare the backend's peer address with the actual
switch address. Restore any temporary test addresses or routes afterward.
