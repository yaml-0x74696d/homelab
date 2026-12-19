# netbird_agent

- Installs a NetBird peer on a LAN host and keeps IP forwarding on for the LAN route
- The role only enrolls the box. Making it route is done in `tofu/netbird.tf` (Network `lan`, router, masquerade)
- Logs new flows from the overlay, blocks single peers or the whole overlay on demand, and logs a hash of the network map

## Runs on

- The `netbird_agent` inventory group: pod-2, the routing peer that's always on
- Members stay in their main group (pod_vms / proxmox) for the connection settings

## How it works

1. If `/usr/bin/netbird` is missing, the role adds the official apt repo (deb822, key in `/etc/apt/keyrings/netbird.asc`) and installs it
2. If NetBird was already installed by hand, the repo step is skipped, because its own repo with `Signed-By` would clash
3. The `netbird` daemon is enabled and started
4. `net.ipv4.ip_forward=1` is saved as a sysctl, so it survives a reboot (NetBird also sets it at runtime)
5. If `/etc/netbird/config.json` is missing and a setup key is given, it runs `netbird up --management-url … --setup-key-file …` (`no_log`). The key goes in a 0600 temp file that is removed after, so it is not in argv
6. After enrollment the daemon reconnects on its own
7. The overlay log table, its state file and the map watcher go in, see below
8. Routes, DNS and ACLs are managed in `tofu/netbird.tf`

## Overlay log

- Own nft table `inet overlay_log`, chain `prerouting` at priority -150 (after conntrack, before NetBird's DNAT)
- Why prerouting: NetBird (v0.83.2, `client/firewall/nftables/chains_linux.go`, `acceptExternalChainsRules`) inserts `iifname wt0 accept` at the top of every foreign `filter` chain on the input and forward hooks. Prerouting chains are left alone, so this table sees every packet from the overlay, to the LAN and to pod-2 itself
- Rules, in order:
  1. source in `@blocked_peers`: log `nb_block ` (limited), drop
  2. source in `@cut_ranges` (holds the overlay CIDR while cut-all is on): log `nb_block ` (limited), drop
  3. new flow: log `nb_overlay ` at level info (limited)
- Only matches packets coming in on `netbird_agent_iface`. Needs NetBird's kernel or userspace WireGuard with a real `wt0`; in netstack mode there is no interface and nothing is logged
- IPv4 only. The overlay has no IPv6 unless a group is put into NetBird's `IPv6EnabledGroups`
- `overlay-log.service` (oneshot) loads it at boot and `overlay-log.timer` re-applies it every `netbird_agent_overlay_log_interval`. Never `nftables.service`: its `flush ruleset` would wipe NetBird's and ufw's tables
- One `nft -f` transaction: `destroy table`, the table, then the state file's elements. Nothing else in the ruleset is touched
- The template is checked with `nft -c -f` before it lands
- State: `netbird_agent_state_file`, `{"blocked": [...], "cut_all": false}`. A deploy creates it empty and never overwrites it

## Peer block and cut-all

`playbooks/netbird-peer-block.yml` (Semaphore survey), undo is the same run with `false`:

- `peer_ip` + `blocked: true|false`: one peer in or out of `@blocked_peers`
- `cut_all: true|false`: drop every overlay source, VPN routing and pod-2's own services (dns-relay) included

`overlay-log.py` checks the IP is inside `netbird_agent_overlay_cidr`, test-loads the new table with `nft -c`, writes the state and starts `overlay-log.service`. The run shows the new state and `nft list table inet overlay_log`. In check mode it validates and prints, writes nothing.

Blocking at pod-2 doesn't remove the peer from NetBird: the peer still reaches other peers its policies allow. Removing it is done by hand in the dashboard.

## Map watcher

`netbird-map.timer` runs `netbird status --json` every `netbird_agent_map_interval` and keeps, per peer and for pod-2 itself, only the public key, overlay IPv4/IPv6 and routes (`networks`). No connection state, latency, handshakes or names. Sorted, hashed (sha256), one line. Any change of a peer, its IP or a route changes the hash. A daemon that isn't `Connected` logs no line, so the absent alert fires instead.

## Log lines and Loki labels

pod-2 sends its journal over RELP (roles/rsyslog, imjournal). The collector writes one file per host and program (`server.conf.j2`, `%programname%`), Alloy turns the path into `host` and `program` (`alloy.alloy.j2`). `host` is the inventory name looked up from the sender's IP.

| What | Labels | Line |
|---|---|---|
| new overlay flow | `{host="pod-2", program="kernel"}` | `nb_overlay IN=wt0 OUT= MAC= SRC=<peer ip> DST=… LEN=… … PROTO=… SPT=… DPT=…` |
| blocked packet | `{host="pod-2", program="kernel"}` | `nb_block IN=wt0 OUT= MAC= SRC=<peer ip> DST=… …` |
| table loaded | `{host="pod-2", program="overlay_log"}` | `loaded` |
| network map | `{host="pod-2", program="netbird_map"}` | `{"map_hash":"<sha256>","peers":N,"routes":M}` |

The prefix starts the message. `OUT=` is always empty (prerouting is before the route lookup), so LAN and pod-2 destinations only differ by `DST=`.

## Enrollment

- Peers join with setup keys, not SSO. The IdP isn't reachable from the internet, so a fresh peer couldn't log in
- The key is stored as `vault_netbird_setup_key`. Keys are one-off and short-lived: how to get one and how to re-enroll pod-2 is in [docs/netbird.md](../../../docs/netbird.md) (Administration, "Re-enrolling pod-2")
- With an empty key, the role only installs NetBird and you enroll by hand

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `netbird_agent_mgmt_url` | `https://nb.{{ domain }}` | The management server |
| `netbird_agent_setup_key` | `vault_netbird_setup_key \| default('')` | One-off setup key, from `tofu output -json netbird_setup_keys`; empty = install only, enroll by hand |
| `netbird_agent_enable_forwarding` | `true` | Routing peer forwards LAN traffic; NetBird sets this too, we persist it |
| `netbird_agent_iface` | `wt0` | NetBird's WireGuard interface, the overlay log only matches packets coming in on it |
| `netbird_agent_overlay_cidr` | `netbird_overlay_cidr` | NetBird peer range; block and cut-all only take addresses inside it |
| `netbird_agent_log_rate` | `5` | `nb_overlay` kernel log lines per second (new flows over it go unlogged, not dropped) |
| `netbird_agent_log_burst` | `20` | Packets over the rate before the `nb_overlay` limit starts |
| `netbird_agent_block_log_rate` | `5` | `nb_block` kernel log lines per second; the drop itself has no limit |
| `netbird_agent_overlay_log_interval` | `1h` | systemd interval to re-apply the table, in case something wiped it |
| `netbird_agent_nft_file` | `/etc/overlay-log.nft` | The overlay_log table file overlay-log.py loads |
| `netbird_agent_state_file` | `/var/lib/overlay-log/state.json` | Blocked peers + cut-all as JSON, written by `netbird-peer-block.yml`, never overwritten by a deploy |
| `netbird_agent_map_interval` | `5min` | systemd interval between `netbird_map` lines; the absent alert waits twice this |
| `netbird_agent_map_timeout` | `30` | Seconds allowed for `netbird status --json` |
| `netbird_agent_peer_ip` | `""` | Overlay IPv4 of the peer to block or unblock; empty with cut-all |
| `netbird_agent_peer_blocked` | `""` | `true` = block the peer, `false` = unblock; empty with cut-all |
| `netbird_agent_cut_all` | `""` | `true` = drop every overlay source, `false` = undo; empty with a peer change |
<!-- settings:end -->

## Notes

- dns-relay (CoreDNS, port 1053) shares pod-2 with the agent and answers the VPN clients ([ADR 0003](../../../docs/adr/0003-netbird-instead-of-port-forwards.md), [ADR 0010](../../../docs/adr/0010-lan-dns-on-a-service-ip.md))
- NetBird's DNS management stays off for pod-2's group, so NetBird never takes port 53 on its routing peer
- Don't run NetBird and the router's WireGuard at the same time. Both route the LAN CIDR, the routes collide and NetBird's routing and DNS break
- The routing peer must resolve `nb.{{ domain }}` to the NetBird VM (local DNS override)

## Related

- [NetBird WAN detection](../../../docs/netbird-wan-detection.md): how this part fits the detection, verify and troubleshooting, and the [incident runbook](../../../docs/netbird-egress-runbook.md)
- [ADR 0071: WAN detection and containment for the NetBird VM](../../../docs/adr/0071-netbird-wan-detection-and-containment.md)
- [ADR 0003: NetBird instead of port forwards](../../../docs/adr/0003-netbird-instead-of-port-forwards.md)
- [ADR 0010: LAN DNS behind a service IP](../../../docs/adr/0010-lan-dns-on-a-service-ip.md)
- Control plane: `roles/netbird_server` (separate Rocky Linux 9 VM), firewall: `pve_firewall` role
- Playbooks: `deploy-netbird-agent.yml`, `netbird-peer-block.yml`
