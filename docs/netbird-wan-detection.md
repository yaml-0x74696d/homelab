# NetBird WAN detection

How the lab notices when the NetBird VM (VM 250), the one host the internet reaches, is misused, and how to check and fix the parts.
The decision and its trade-offs: [ADR 0071](adr/0071-netbird-wan-detection-and-containment.md). What to do when an alert fires: the [incident runbook](netbird-egress-runbook.md).

## The idea

Assume VM 250 can be taken over. Anything that runs on it can then be switched off, so the signals that matter come from outside it:

| Part | Runs on | Sees | Role |
|---|---|---|---|
| PVE firewall of VM 250 | the PVE node VM 250 runs on | every connection the VM opens | [`pve_firewall`](../ansible/roles/pve_firewall/README.md) |
| Tripwire | VM 250 | proves the firewall log still flows | [`netbird_server`](../ansible/roles/netbird_server/README.md) |
| Overlay log, peer block | pod-2 (routing peer) | every overlay flow into the LAN, with the real peer IP | [`netbird_agent`](../ansible/roles/netbird_agent/README.md) |
| Map watcher | pod-2 | changes to the peers and routes NetBird hands out | [`netbird_agent`](../ansible/roles/netbird_agent/README.md) |
| Audit watcher | ctl-1 | every change and login in NetBird's admin plane | [`netbird_audit`](../ansible/roles/netbird_audit/README.md) |
| Alert rules | Grafana on pod-2 | all of the above in Loki, 16 rules in group `netbird` | [`apps/grafana`](../ansible/apps/grafana) |

Logs travel the usual way: journal or file → rsyslog → RELP → log CT → Loki ([ADR 0043](adr/0043-central-logging-and-loki.md)).

## The firewall on VM 250

`ansible/roles/pve_firewall/templates/netbird.fw.j2`. Outbound rules, top to bottom, first match wins:

| Rule | Example | Result | Log level | Alert |
|---|---|---|---|---|
| allowed LAN paths (pod-2, DNS, Authentik on Traefik, RELP, PBS) | VM → `.200:443` | allowed | nolog, pod-2 at 6 | pod-2: critical |
| rest of the LAN | VM → `.200:80` | **dropped** | 4 (warning) | `lab-netbird-lan`, critical |
| ICMPv6 (NDP, MLD) | | allowed | nolog | |
| any other IPv6 | VM → `[2606:…]:443` | **rejected** | 4 (warning) | `lab-netbird-v6`, warning, only for ports off `netbird_egress_ports` |
| internet on `netbird_egress_ports` (443, 80, 4460 NTS, 123/udp) | VM → `1.1.1.1:443` | allowed | nolog | |
| internet on any other port (catch-all) | VM → `1.1.1.1:8080` | **allowed** | 5 (notice) | `lab-netbird-egress`, critical |

The log level is the contract between the firewall and the alerts: 4 = LAN drop or IPv6 reject, 5 = egress off the allowlist, 6 = to pod-2, 7 = while isolated (no alert).
Change a level in the template, change the rule in `rules.yaml.j2` with it.

Why the catch-all allows instead of drops:
- 443 has to stay open (certificates, CrowdSec, images), so an attacker gets data out there anyway. Blocking other ports adds little
- a legitimate new port (an update, a new service) would break quietly. The alert shows it instead
- once the catch-all has stayed quiet for weeks it can become `OUT DROP -log notice`, one line in the template, the alert then reports blocked attempts

IPv6: every new flow out is rejected. `/etc/gai.conf` on VM 250 sorts IPv4 first (`netbird_server_prefer_ipv4`), so programs using the system resolver don't try IPv6.
Go programs bring their own resolver and still try IPv6 first ([Go name resolution](https://pkg.go.dev/net#hdr-Name_Resolution)): CrowdSec's central API and NetBird's version check (`pkgs.netbird.io`) each every 30 min, both on 443.
So `lab-netbird-v6` leaves the quiet ports out, like the IPv4 rules: IPv6 to 443 is what IPv4 does unlogged anyway. IPv6 to any other port still warns. The rejects all stay in Loki.

## The tripwire

Every `netbird_tripwire_interval` (30min) VM 250 sends one TCP SYN to the gateway on `netbird_tripwire_port` (9). The firewall drops it at level 4 and logs it.
The LAN alert leaves exactly this destination and port out. `lab-netbird-tripwire` warns when no probe line arrived for 2.5 intervals (75 min): then the firewall log isn't reaching Loki, or the drop rule is gone.
The unit may only reach the gateway (`IPAddressAllow`), so even a changed script can't use it for anything else.

## pod-2: overlay log, peer block, map

`inet overlay_log`, an nft table in prerouting at priority -150: after conntrack, before NetBird's own handling and the masquerade, so it sees the real peer IP.
It sits in prerouting because NetBird inserts `iifname wt0 accept` at the top of every foreign input and forward chain, a rule there would never see the traffic.

- `nb_overlay` lines: one per new flow from the overlay, rate-limited (5/s)
- `nb_block` lines: dropped packets of a blocked peer or during cut-all, rate-limited. The drop itself isn't limited
- the table only drops what's in its two sets, both empty normally. `overlay-log.service` loads it at boot and the timer reloads it hourly, each load writes `loaded` (the heartbeat)
- the map watcher (`netbird-map.timer`, 5 min) hashes the peers and routes from `netbird status --json`. A new hash means pod-2's view changed

The map watcher is what notices a change made straight in NetBird's database by root on VM 250, which the audit API never shows.

## ctl-1: audit watcher

`netbird-audit.timer` polls `/api/events/audit` every minute with a read-only Auditor token (an encrypted systemd credential). Each new event becomes one JSON line:
`class` login or change, `initiator_known` true when the initiator is in `netbird_audit_known_initiators` (you and tofu).
History that goes backwards writes a `tamper` line, every poll ends with a `heartbeat` line carrying `token_days_left`.
ctl-1 stays allowed while VM 250 is isolated, so the audit trail keeps running during an incident.

## The alerts

`ansible/apps/grafana/config/provisioning/alerting/rules.yaml.j2`, group `netbird`, evaluated every 5 min, looking back 10 min (`alert_event_window_min`).
Critical goes to the contact point `ntfy-urgent`, the same ntfy topic at priority 5, which rings through silent mode. Warnings go to the normal one.

| Rule | Severity | Source | Fires on |
|---|---|---|---|
| `lab-netbird-lan` | critical | PVE firewall, level 4, IPv4 | VM 250 tried the LAN |
| `lab-netbird-routing-peer` | critical | PVE firewall, level 6 | VM 250 connected to pod-2 |
| `lab-netbird-egress` | critical | PVE firewall, level 5 | VM 250 used a port off the allowlist |
| `lab-netbird-traefik` | critical | Traefik access log on edge | VM 250 used a route other than `authentik@file` |
| `lab-netbird-overlay-peer` | critical | pod-2 `nb_overlay` | an overlay IP not in `netbird_known_peer_ips` |
| `lab-netbird-map-change` | critical | pod-2 map watcher | a second map hash in 20 min |
| `lab-netbird-audit-change` | critical | audit watcher | a change by an unknown initiator |
| `lab-netbird-audit-tamper` | critical | audit watcher | audit history went backwards |
| `lab-netbird-v6` | warning | PVE firewall, level 4, IPv6 | VM 250 tried IPv6 out on a port off `netbird_egress_ports` |
| `lab-netbird-audit-change-known` | warning | audit watcher | a change by you or tofu |
| `lab-netbird-audit-login` | warning | audit watcher | a login or session |
| `lab-netbird-audit-token` | warning | audit heartbeat | the Auditor token runs out in < 30 days |
| `lab-netbird-tripwire` | warning | PVE firewall | no probe line for 75 min |
| `lab-netbird-audit-quiet` | warning | audit heartbeat | no poll for 5 min |
| `lab-netbird-overlay-quiet` | warning | pod-2 `loaded` | no table load for 120 min |
| `lab-netbird-map-quiet` | warning | pod-2 map watcher | no map line for 15 min |

The two older rules in group `security` watch nginx on VM 250: `lab-netbird-wan-upstream` (critical, a WAN request got past the LAN-only block) and `lab-netbird-ingress-quiet` (warning, Gatus' LAN API check left no line).

Log lines keep rsyslog's prefix (`<time> <host> <program>: `), so the rules match substrings and `regexp`, never `| json`.

## Admin work that fires alerts

| You do | Fires | Severity |
|---|---|---|
| log in to the NetBird dashboard | `netbird login` | warning |
| add or remove a peer | known change + `map changed` | warning + **critical** |
| `tofu apply` on NetBird | known change, `map changed` when peers or routes change | warning (+ **critical**) |
| a new device, before it's in `netbird_known_peer_ips` | `unknown overlay peer` | **critical** |
| isolate VM 250 | `tripwire` after 75 min, `map quiet`, Prometheus and Gatus checks of VM 250 | warning |
| undo the isolation | `egress off the allowlist` once: the flush dropped the open WAN connections, NetBird's replies (`SPT=443`) look new | **critical** |
| `netbird-evidence` | `login on` the VM's node and the log CT's node, once each (one SSH connection per node) | login notify |

`map changed` stays critical on purpose: it is the only signal for a change made in NetBird's database without the API.

## Adding a device

1. Enroll it ([netbird.md](netbird.md#onboarding-a-device)). The map change pages, that's your own change
2. Copy its NetBird IP from the dashboard into `netbird_known_peer_ips` in `private.yml`
3. `ansible-playbook playbooks/deploy-app.yml -e app=grafana`

Until step 3, traffic from the device through pod-2 pages `unknown overlay peer`. Do step 3 before using it on the LAN, or silence that rule for the time.
A new admin who changes NetBird goes into `netbird_audit_known_initiators` (the user id from the dashboard's `/api/users`, F12 → Network), then `deploy-netbird-audit.yml` and the Grafana deploy.

## Adding an egress port

`lab-netbird-egress` fired and the destination is legitimate:
1. Find DST and DPT: `{host=~"pve-.*", program="pve_firewall_out"} |~ " 5 tap250i"` in Explore
2. Add the port to `netbird_egress_ports` in `group_vars/all/ports.yml` (the firewall and the IPv6 alert both read it)
3. The firewall deploy below, then `deploy-app.yml -e app=grafana`
4. `ansible-playbook playbooks/deploy-pve-firewall.yml --check --diff`, then without `--check`

Not legitimate: [runbook](netbird-egress-runbook.md#3-contain).

## Verify

After a rebuild or a change, from `ansible/` on the controller. The expected output is from the first rollout.

| Part | Command | Good |
|---|---|---|
| firewall rules live | `ssh root@pve-2 "iptables-save \| grep -c 'tap250i.*-OUT'"` | > 0 (28 at the time) |
| no unexpected traffic | `ssh root@pve-2 "grep -E '^250 [45] ' /var/log/pve-firewall.log \| grep -v ' DPT=9 ' \| tail"` | empty, or IPv6 lines right after a deploy |
| tripwire | `ssh netbird "sudo systemctl start netbird-tripwire.service; sudo journalctl -u netbird-tripwire -n 1"` | `probe to <gateway>:9 dropped` |
| tripwire logged | `ssh root@pve-2 "grep ' DPT=9 ' /var/log/pve-firewall.log \| tail -1"` | `250 4 tap250i0-OUT … DST=<gateway> … DPT=9 … SYN` |
| IPv4 first | `ssh netbird "getent ahosts packagecloud.io \| head -1"` | an IPv4 address |
| pod-2 tables | `ssh pod-2 "sudo nft list tables"` | `ip filter`, `ip6 filter`, `ip netbird`, `inet overlay_log` |
| overlay heartbeat | `ssh pod-2 "sudo journalctl -t overlay_log -n 1"` | `loaded` |
| map watcher | `ssh pod-2 "sudo systemctl start netbird-map.service; sudo journalctl -t netbird_map -n 1"` | `{"map_hash":"…","peers":2,"routes":2}` |
| overlay flow | open a LAN page on a phone on mobile data, then `{host="pod-2", program="kernel"} \|= "nb_overlay "` in Explore | `SRC=<the phone's overlay ip>` |
| audit watcher | `ssh -t ctl-1 "sudo systemctl start netbird-audit.service; sudo journalctl -t netbird_audit -n 1"` | `{"heartbeat":true,…,"token_days_left":…}` |
| alerts | Grafana → Alerting → search `state:firing` | empty |

Fire one alert end to end: `ssh netbird "timeout 3 bash -c 'exec 3<>/dev/tcp/<traefik ip>/80'"` (exit 124 = dropped) pages `netbird vm to the lan` within 5 min.

## Troubleshooting

**An alert never fires although the event happened**
- Look for the line in Explore first. No line: follow the path back (node file, rsyslog, log CT). A line but no alert: the rule's pattern no longer matches, compare it with the line
- Traefik: the rule expects the client IP at the start of the access line and the router as ` "authentik@file" `

**`lab-netbird-audit-quiet` or the ingress-quiet rule fire**
- `systemctl is-enabled netbird-audit.timer` on ctl-1. In the first version the timer was installed but not enabled, so the watcher only ran by hand
- the Auditor token: `token_days_left`, or a 401 in `journalctl -u netbird-audit`

**`lab-netbird-overlay-quiet`**
- `sudo systemctl status overlay-log.service` and `sudo nft list table inet overlay_log` on pod-2. Something that flushes the whole ruleset (`nftables.service`) removes the table until the next hourly load

**`lab-netbird-v6` fires**
- Something tried IPv6 on an unusual port: find it by DST and DPT. `getent hosts <dst>` on VM 250 names known hosts
- IPv6 rejects on 443 are normal (Go programs) and don't alert, see them with `|~ " 4 tap250i" |= "SRC=2a"` in Explore

**A peer block "doesn't log"**
- Test on mobile data: on the home Wi-Fi the phone reaches the LAN directly, not through pod-2
- `dmesg -T` shows wrong times (it counts from boot and drifts). Use `journalctl -k` or Loki for times
- Packets that arrive: `sudo tcpdump -ni wt0 host <peer ip>` on pod-2 sees them before nft drops them

**A new unit fails in `--check`**
- Units that don't exist yet can't be verified or enabled in check mode. The tasks ignore that in check mode only

**sudo asks for a password over ssh**
- Use `ssh -t` so sudo gets a terminal


## After updates

Some signals have no heartbeat of their own and break quietly when a format changes. Check them after the update named:

| After | Check | Good |
|---|---|---|
| NetBird on pod-2 | `ssh pod-2 "sudo nft list tables"` | `inet overlay_log` still there, its rules unchanged (checked against 0.83, runs with 0.85) |
| NetBird on pod-2 | map watcher, see [verify](#verify) | `routes` keeps its count (2 at the time). It counts the `networks` of each peer: if a new `netbird status --json` renames that field, the count drops to 0 and the line still arrives |
| Traefik or edge's logging | from VM 250: `curl -s -o /dev/null --resolve <authentik host>:443:<traefik ip> https://<authentik host>/`, then the same for any other route | the first stays quiet, the second pages `lab-netbird-traefik` within 5 min. Nothing else tells you the rule went blind: the access line must keep the client IP first and the router as ` "authentik@file" ` |
| Loki, Alloy or rsyslog | fire one alert end to end, see [verify](#verify) | the page arrives |
| CrowdSec or NetBird on VM 250 | the no-unexpected-traffic check in [verify](#verify) after a day | no level 5 lines. A new port: [adding an egress port](#adding-an-egress-port) |

## Deploying it

In this order, each with `--check --diff` first: `deploy-pve-firewall.yml`, `deploy-netbird.yml`, `deploy-netbird-agent.yml`, `deploy-netbird-audit.yml`, then `deploy-app.yml -e app=grafana` last, so no rule waits for a signal that isn't there yet.
Before the Grafana step the private lists in `private.yml` must be set: `netbird_known_peer_ips`, `netbird_audit_known_initiators`, `netbird_audit_token_expires`, `router_wg_cidr`.
`apps-converge` deploys Grafana from `main` every day, so the rules only stay once they're merged.

## Related

- [ADR 0071: WAN detection and containment for the NetBird VM](adr/0071-netbird-wan-detection-and-containment.md)
- [NetBird incident runbook](netbird-egress-runbook.md)
- [NetBird](netbird.md), [security](security.md), [ADR 0043: central logging and Loki](adr/0043-central-logging-and-loki.md), [ADR 0052: CrowdSec on the NetBird VM](adr/0052-crowdsec-on-the-netbird-vm.md)
- Roles: [`pve_firewall`](../ansible/roles/pve_firewall/README.md), [`netbird_server`](../ansible/roles/netbird_server/README.md), [`netbird_agent`](../ansible/roles/netbird_agent/README.md), [`netbird_audit`](../ansible/roles/netbird_audit/README.md)
