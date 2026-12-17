# pve_firewall

- Writes the cluster, host and guest firewall rules from the shared variables
- Scope: the NetBird VM, the log LXC, the IoT gateway LXC, the squid LXC, the build VM, the HAOS VM and the management access to the PVE hosts. The pod VMs and the storage LXC stay unfiltered
- Done with Ansible, not OpenTofu, because bpg/proxmox can't manage the host-level firewall options

## Runs on

- proxmox (`playbooks/deploy-pve-firewall.yml`, `gather_facts: false`)
- The cluster-wide files are written once (`run_once`), `host.fw` once per node

## How it works

1. Touches each target file first, because `/etc/pve` is pmxcfs and `copy` can't create files there
2. `cluster.fw` (once): master switch, default policy, ipsets, the `pve-mgmt` group
3. One file each for the NetBird VM, the log LXC, the IoT gateway LXC, the squid LXC, the build VM and the HAOS VM (once)
4. `enable: 0` for every guest in `pve_firewall_open_guests`
5. `host.fw` on every node
6. `pve-firewall compile` checks the result

## Files it manages

| File | What |
|---|---|
| `/etc/pve/firewall/cluster.fw` | Master switch, default policy, ipsets, the `pve-mgmt` group |
| `/etc/pve/firewall/<netbird vmid>.fw` | The NetBird VM's allow list and egress rules (one file per VMID in `pve_firewall_netbird_vmids`) |
| `/etc/pve/firewall/<log vmid>.fw` | The log LXC: RELP only from known hosts, Loki only from Grafana's and Gatus' host |
| `/etc/pve/firewall/<iot vmid>.fw` | The IoT gateway LXC: inbound as its ufw, egress limited |
| `/etc/pve/firewall/<squid vmid>.fw` | The squid LXC: the proxy port from its clients, 80/443 out |
| `/etc/pve/firewall/<build vmid>.fw` | The build VM: SSH from ctl-1 and the admins, out to its LAN targets and squid |
| `/etc/pve/firewall/<haos vmid>.fw` | The HAOS VM: HA's port from Traefik and Homepage, admins direct |
| `/etc/pve/firewall/<vmid>.fw` | `enable: 0` for each guest that stays open |
| `/etc/pve/nodes/<node>/host.fw` | Host lockdown, uses `GROUP pve-mgmt` |

## Cluster

- Incoming is dropped by default (`policy_in: DROP`), outgoing is allowed (`policy_out: ACCEPT`)
- ipsets:
  - `pve_ssh`: the admin hosts
  - `pve_ui`: the admins, the Homepage widget and Gatus
  - `pve_nodes`: the nodes themselves (corosync, migration)
- The `pve-mgmt` group allows SSH from `pve_ssh`, the web UI from `pve_ui`, the PBS port and ICMP from the LAN, and everything between the nodes

## NetBird VM

- In: 443 (the gRPC paths and the relay websocket), STUN on 3478/UDP, SSH + ICMP from the LAN only, node-exporter and the CrowdSec metrics from Prometheus' host only
- Out: everything to the routing peers, logged (`-log info`, the host's pve-firewall.log) while we check the VM needs it
- Out: DNS + HTTPS to `pve_firewall_netbird_dns_https`, DNS to the gateway, RELP to the log LXC, the PBS port on pve-3 (the backup client)
- The same file is written for every VMID in `pve_firewall_netbird_vmids` (a restored old VM goes in there too, [cutover](../netbird_server/README.md#cutover))
- A VM that runs the old NixOS NetBird also gets coturn's ports: TCP 3478, 5349 (TCP + UDP) and the relay range (`pve_firewall_netbird_coturn_vmids`, empty by default). The Rocky VM does not
- Out: the rest of the LAN is dropped, the internet is open

## Log LXC

- In: RELP (`log_relp_port`) from `pve_firewall_log_sources` only, Loki (`loki_port`) from Grafana's and Gatus' host only, node-exporter from Prometheus' host, SSH + ICMP from the LAN
- Out: open. With `squid_clients.log.lock` (`group_vars/all/squid.yml`): `policy_out: DROP` and the proxy port on the squid LXC only, no DNS

## IoT gateway LXC

- Inbound the same as the ufw inside (`playbooks/deploy-iot.yml`), so a root shell in the CT can't open anything. Both read `mqtt_lan_clients` and `prometheus_ip`. ufw's default `before.rules` additionally answer ping (and take mDNS/UPnP multicast) from anywhere
- Covers the LAN leg (`net0`) only. The IoT net is the CT's WiFi card (`wlan0`, moved in by `deploy-iot.yml`), not a Proxmox NIC, so only the ufw inside filters it ([ADR 0029](../../../docs/adr/0029-wifi-card-in-the-gateway.md))
- `ipfilter: 1`: the NIC only sends from its own configured IP
- In from the LAN: `mqtt_port` from Home Assistant's host, `mqtt_exporter_port` and node-exporter from Prometheus' host, SSH + ICMP
- Out (`policy_out: DROP`): DNS to the router (the CT's resolver), RELP to the log LXC, HTTP/HTTPS to the internet (apt, ntfy). The rest of the LAN is dropped. No NTP, the CT uses the host's clock
- ufw inside only filters inbound, its outbound stays allow; the egress limit is this file
- With `squid_clients.iot.lock`: out is RELP to the log LXC and the proxy port on the squid LXC only, no DNS, no 80/443. Squid resolves the names

## Squid LXC

- In: the proxy port (`squid_port`) from every host in `squid_clients` and from the Gatus probe host, node-exporter from Prometheus' host, SSH + ICMP from the LAN
- Out (`policy_out: DROP`): DNS to the router, RELP to the log LXC (the CT's own syslog, the access log stays local), the LAN dropped, then TCP 80 + 443 to anywhere
- Locked clients get no DNS on purpose: apt and `curl -x` hand squid the host name

## Build VM

- In: SSH from the whole LAN (key-only, NetBird clients arrive masqueraded as a routing peer), the lab registry from the `build_extra_routes` nets and their gateways, Syncthing from ctl-1, node-exporter from Prometheus' host, ICMP from the LAN
- Out (`policy_out: DROP`): SSH to the LAN (ansible, `nixos-rebuild`), the PVE API on every node and the NetBird VM's HTTPS (tofu), Syncthing to ctl-1, RELP to the log LXC, the proxy port on the squid LXC, and everything to the lab nets in `build_extra_routes` (the k8s kit)
- Until `squid_clients.build.lock`: also DNS to the router and 80/443 to the internet, the rest of the LAN dropped. Locked, it reaches the internet through squid only
- `ipfilter: 1`: the NIC only sends from its own configured IP

## HAOS VM

- In (`policy_in: DROP`): HA's port from `pve_firewall_haos_callers` (Traefik, Homepage's status dot), HA's port and the Observer (4357) from the admin hosts, ping from the LAN
- So `ha.<domain>` is the way in, and nothing on the LAN reaches the Supervisor or the add-on ports
- Out stays open: MQTT to the gateway, the router integration, updates
- LAN devices that fetch media from HA directly (Cast, TTS) are dropped too, they'd need a rule

## Rollout

Every guest's network card has `firewall=1`, so turning on the master switch drops traffic to all of them at once. That's why it goes in stages:

1. Pre-flight: list the guests with the firewall bit (`qm config` / `pct config` piped to `grep firewall=1`). Every one except NetBird, the log, IoT and squid LXCs, the build VM and HAOS goes into `pve_firewall_open_guests`
2. Stage 0: both switches off, files written, check the compiled ruleset
3. Stage 1: master switch on, so only NetBird, the log, IoT and squid LXCs, the build VM and HAOS are filtered
4. Stage 2: host lockdown on one node, test SSH and `:8006` from an admin device, then the other nodes
5. Stage 3: set both defaults to true, or a plain re-run turns them off again

- Locked out? On the node's console run `pve-firewall stop`, or set `enable: 0` in the file

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pve_firewall_cluster_enabled` | `true` | Master switch. On means the NetBird VM, the log, IoT and squid LXCs, the build VM and the HAOS VM are filtered |
| `pve_firewall_host_enabled` | `false` | Host management lockdown, the layer that can lock you out |
| `pve_firewall_lan_cidr` | `lan_cidr` | The LAN |
| `pve_firewall_gateway_ip` | `gateway_ip` | The router, DNS fallback for the NetBird VM |
| `pve_firewall_routing_peers` | see `defaults/main.yml` | Hosts the NetBird VM may reach fully, default the `netbird_agent` group |
| `pve_firewall_netbird_dns_https` | `[app_sources.edge, dns_ip] + ingress_extra_sources` | LAN hosts the NetBird VM may reach on DNS and HTTPS only |
| `pve_firewall_ssh_hosts` | `admin_hosts` | May SSH to the nodes |
| `pve_firewall_ui_hosts` | see `defaults/main.yml` | Who may open the web UI (8006), default `admin_hosts` + `admin_ui_hosts` + pod-1 + pod-2 |
| `pve_firewall_node_ips` | `['{{ pve1_ip }}', '{{ pve2_ip }}', '{{ pve3_ip }}']` | The nodes, for corosync and migration |
| `pve_firewall_netbird_vmids` | `['{{ vmids.netbird }}']` | The NetBird VM, plus a restored old VM while one exists, each gets the same rules |
| `pve_firewall_netbird_coturn_vmids` | `[]` | VMIDs running the old NixOS NetBird, which keep coturn's TURN ports (a rollback) |
| `pve_firewall_netbird_coturn_tls_port` | `5349` | coturn's TURN over TLS port, TCP and UDP, for the VMIDs above only |
| `pve_firewall_netbird_coturn_relay_range` | `49160:49200` | coturn's UDP relay range, for the VMIDs above only |
| `pve_firewall_netbird_stun_port` | `netbird_stun_port` | The server's built-in STUN, UDP |
| `pve_firewall_netbird_crowdsec_port` | `crowdsec_metrics_port` | CrowdSec's Prometheus endpoint, from Prometheus only |
| `pve_firewall_netbird_pbs_ip` | `pve3_ip` | The PBS host, target of the backup client |
| `pve_firewall_netbird_pbs_port` | `pbs_port` | PBS port |
| `pve_firewall_log_vmid` | `vmids.log` | The log LXC |
| `pve_firewall_log_ip` | `log_ip` | The log LXC, target of the NetBird VM's RELP rule |
| `pve_firewall_log_port` | `log_relp_port` | RELP port |
| `pve_firewall_log_sources` | see `defaults/main.yml` | Hosts that may send RELP to the log LXC, default pod-1/2/3, storage, iot, squid, build, netbird, edge, ctl-1, the pve nodes |
| `pve_firewall_loki_port` | `loki_port` | Loki's HTTP port on the log LXC |
| `pve_firewall_loki_sources` | `[grafana_ip, gatus_ip] \| unique` | Hosts that may reach Loki, Grafana's and Gatus' host (`grafana_ip`, `gatus_ip`), so the rule follows them when an app moves |
| `pve_firewall_prometheus_ip` | `prometheus_ip` | May scrape the log and IoT LXCs |
| `pve_firewall_iot_vmid` | `vmids.iot` | The IoT gateway LXC |
| `pve_firewall_iot_mqtt_clients` | `mqtt_lan_clients` | May reach the broker from the LAN |
| `pve_firewall_squid_vmid` | `vmids.squid` | The squid LXC |
| `pve_firewall_squid_ip` | `squid_ip` | The squid LXC's address, the target of a locked client's egress rule |
| `pve_firewall_squid_port` | `squid_port` | The proxy port |
| `pve_firewall_squid_clients` | `squid_clients.keys() \| list` | Inventory hosts that may reach the proxy port (the keys of squid_clients) |
| `pve_firewall_squid_probe_host` | `squid_probe_host` | Inventory host of the Gatus probe, may reach the proxy port too |
| `pve_firewall_iot_locked` | see `defaults/main.yml` | The IoT LXC gets out through squid only |
| `pve_firewall_log_locked` | see `defaults/main.yml` | The log LXC gets out through squid only |
| `pve_firewall_build_vmid` | `vmids.build` | The build VM |
| `pve_firewall_build_ip` | `build_ip` | The build VM's address, the only source its NIC may send from (`ipfilter`) |
| `pve_firewall_build_locked` | see `defaults/main.yml` | The build VM gets out through squid only, besides its LAN targets |
| `pve_firewall_build_ssh_sources` | `[{c: lan, ip: '{{ lan_cidr }}'}]` | May SSH to the build VM ({ip, c}), default the whole LAN. NetBird clients arrive masqueraded as a routing peer |
| `pve_firewall_build_syncthing_peer` | `ctl1_ip` | The build VM's only Syncthing peer (ctl-1), both ways |
| `pve_firewall_build_extra_nets` | see `defaults/main.yml` | Lab nets the build VM routes to (`build_extra_routes` in private.yml), all ports out |
| `pve_firewall_build_registry_sources` | see `defaults/main.yml` | May pull from build's lab registry, default the `build_extra_routes` nets and their gateways |
| `pve_firewall_build_registry_port` | `build_registry_port` | The lab registry's port on build, `build_registry_port` |
| `pve_firewall_build_netbird_ip` | `netbird_ip` | The NetBird VM, target of tofu's NetBird provider |
| `pve_firewall_build_netbird_port` | `443` | Port of NetBird's API on that VM (nginx) |
| `pve_firewall_build_dns_port` | `53` | DNS to the router, only while the build VM isn't locked |
| `pve_firewall_build_web_ports` | `[80, 443]` | TCP ports to the internet, only while the build VM isn't locked |
| `pve_firewall_haos_vmid` | `vmids.haos` | The HAOS VM |
| `pve_firewall_haos_port` | `apps['homeassistant'].port` | HA's web port |
| `pve_firewall_haos_callers` | see `defaults/main.yml` | May reach HA's port, default `app_sources.edge` and Homepage's host |
| `pve_firewall_haos_observer_port` | `4357` | The Supervisor's health page, admins only |
| `pve_firewall_haos_admins` | `admin_hosts \| rejectattr('ip', 'eq', build_ip) \| list` | Reach HA directly and the observer, default `admin_hosts` without the build VM |
| `pve_firewall_open_guests` | see `defaults/main.yml` | VMIDs that stay unfiltered, default edge, pod-1/2/3, storage, sandbox |
<!-- settings:end -->

## Notes

- The switches must match what's live, a re-run flips them
- `/etc/pve` is pmxcfs: copy can't create files there and there's no atomic rename. So the role creates the file first, then templates it with `unsafe_writes`
- pmxcfs sets fixed file modes and doesn't allow chmod, hence the `noqa` on the mode
- The NetBird egress follows `app_sources.edge`, `dns_ip` and the `netbird_agent` group. Any other LAN target needs a new OUT rule

## Related

- [ADR 0003: NetBird instead of port forwards](../../../docs/adr/0003-netbird-instead-of-port-forwards.md)
- `netbird_agent` role (defines the routing peers), `roles/netbird_server` and `apps/netbird` (the VM itself)
