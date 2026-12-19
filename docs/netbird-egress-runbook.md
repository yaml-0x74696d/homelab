# NetBird incident runbook

Use this when a `lab-netbird-*` alert fires, or when you think the NetBird VM (VM 250) is compromised.
How the parts and alerts work, how to verify and troubleshoot them: [NetBird WAN detection](netbird-wan-detection.md). Why: [ADR 0071](adr/0071-netbird-wan-detection-and-containment.md).

Before any containment, open a recovery session that doesn't depend on NetBird:
the router's WireGuard (fallback VPN) to ctl-0 or ctl-1.
The router can push a notification on each WireGuard login (O7). Turn that on in its UI.

## 1. Which alert, how bad

Critical alerts go to ntfy at priority 5 (urgent), warnings at the default priority.
[ntfy priority](https://docs.ntfy.sh/publish/#message-priority)

| Alert | Severity | Means | Go to |
|---|---|---|---|
| `lab-netbird-lan` | critical | VM 250 tried a LAN address that isn't allowed (IPv4) | [contain](#3-contain) |
| `lab-netbird-routing-peer` | critical | VM 250 opened a connection to pod-2 | [contain](#3-contain) |
| `lab-netbird-egress` | critical | VM 250 went out on a port off the allowlist | [contain](#3-contain) |
| `lab-netbird-traefik` | critical | VM 250 reached Traefik beyond Authentik | [contain](#3-contain) |
| `lab-netbird-overlay-peer` | critical | an overlay address not in `netbird_known_peer_ips` came through pod-2 | [block the peer](#block-one-peer) |
| `lab-netbird-map-change` | critical | pod-2's network map (peers, routes) changed | check the audit log, then decide |
| `lab-netbird-audit-change` | critical | a NetBird change by an initiator not in `netbird_audit_known_initiators` | check the audit log, then decide |
| `lab-netbird-audit-tamper` | critical | audit history went backwards or IDs vanished | treat the server as compromised |
| `lab-netbird-v6` | warning | VM 250 tried IPv6 out (rejected) | [IPv6 noise](#ipv6-noise) |
| `lab-netbird-audit-change-known` | warning | a change by a known initiator | confirm it was you |
| `lab-netbird-audit-login` | warning | a login or session | confirm it was you |
| `lab-netbird-audit-token` | warning | the auditor PAT expires in < 30 days | [rotate it](#rotation-list) |
| `lab-netbird-tripwire`, `-audit-quiet`, `-overlay-quiet`, `-map-quiet` | warning | a pipe went quiet | [silent pipes](#silent-pipes) |

## 2. Confirm the event

Grafana → Explore → Loki → Code, absolute time range around the alert.

```logql
{host=~"pve-.*", program="pve_firewall_out"}
```

Firewall log levels (`roles/pve_firewall`): 4 = LAN drop + IPv6 reject, 5 = egress off the allowlist, 6 = to pod-2, 7 = while isolated.
The tripwire probe (gateway, `netbird_tripwire_port`, every `netbird_tripwire_interval`) is normal, the alerts leave it out.

Related streams:

```logql
{host="ctl-1", program="netbird_audit"} |= `"backfill":false`
{host="pod-2", program="kernel"} |~ `nb_overlay |nb_block `
{host="pod-2", program="netbird_map"}
{host="netbird", program="netbird_ingress"}
```

Write down time + zone, host, level, SRC, DST and ports. An ACCEPT on a SYN means the attempt was allowed, not that it worked.
[Proxmox firewall logging](https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html#pve_firewall_logging)

## 3. Contain

Order matters: the dashboard needs Authentik, which an isolated VM can't reach.

1. **Block the peer** at pod-2 (below), if one peer is involved.
2. **Remove the peer** in the NetBird dashboard (Peers → delete), and its setup key if it came from one.
3. **Isolate VM 250** (below).
4. **Evidence:** snapshot first, then logs ([section 4](#4-evidence)).

Each step is a Semaphore template, made by hand ([bootstrap](bootstrap.md)). Undo = the same template with `false`.

### Block one peer

`ansible/playbooks/netbird-peer-block.yml`, survey `peer_ip` + `blocked: true`.
Drops everything from that overlay address at pod-2 before masquerade, and logs it as `nb_block` (rate-limited).
The play checks that the live table shows the change. If that check fails, run it again.

### Cut all VPN routing

Same template, survey `cut_all: true`. Nothing from the overlay gets through pod-2 to the LAN.
Use it when you can't tell which peer, or the server itself is in doubt. IPv4 only.

### Isolate VM 250

`ansible/playbooks/netbird-isolate.yml`, survey `netbird_isolated: true`.

- Lets in only SSH + 443 from ctl-1, the admin hosts and the router WireGuard range (`router_wg_cidr`). Out only RELP to the log CT.
- Flushes the VM's tracked connections, so nothing already open keeps running.
- If the new rules don't compile or apply, the play puts the old file back and stops.
- NetBird stops working for everyone while isolated. That's the point.
- **A normal `deploy-pve-firewall.yml` run undoes the isolation.** Don't run it until you undo on purpose.
- While isolated these warn, silence them for the incident: `lab-netbird-tripwire` (the probe drops at level 7 after 75 min), `lab-netbird-map-quiet`,
  and the Prometheus and Gatus checks of VM 250 (scrapes from pod-2 are dropped too). The audit watcher keeps running, ctl-1 stays allowed.
  [Grafana silences](https://grafana.com/docs/grafana/latest/alerting/configure-notifications/create-silence/)

## 4. Evidence

Semaphore template for `ansible/playbooks/netbird-evidence.yml`, survey:

| Variable | Value |
|---|---|
| `incident_id` | lowercase letters, digits, hyphens, e.g. `netbird-2026-12-19` |
| `incident_start` | `YYYY-MM-DDTHH:MM:SSZ` UTC |
| `incident_end` | same format, exclusive |

What it does, RAM first ([RFC 3227 order of volatility](https://www.rfc-editor.org/rfc/rfc3227#section-2.1)):

1. Takes a snapshot with RAM of VM 250, description `incident <id>`. It stays on the VM's node.
2. Exports the firewall, ingress and audit streams from Loki to the evidence volume on the log CT while the snapshot runs.
3. Prints the log hashes and the receipt to the job output. Copy them into your notes.

A rerun with the same ID and window continues: a finished snapshot isn't taken again, a failed one is retried.
A stopped VM gets a `skipped` snapshot receipt, and its logs still export.

Review the snapshot within 72 hours, then delete it by hand (Proxmox UI → VM 250 → Snapshots). Keep the receipt.

## 5. After a breach

Assume everything VM 250 held is known to the attacker. Rebuild it, don't clean it:

1. Keep it isolated. Leave the snapshot for review.
2. Rebuild from tofu + ansible ([netbird](netbird.md)), then set `netbird_audit_reset: true` once so the watcher backfills the new database.
3. Rotate everything on the list below.
4. Re-add peers one by one, and update `netbird_known_peer_ips`.
5. Undo the isolation, then undo the peer blocks.

### Rotation list

- NetBird: setup keys, the auditor PAT (and `netbird_audit_token_expires`), relay secret, datastore key, session cookie key, owner password
- Authentik: the NetBird OIDC client secret. Log yourself out everywhere
- the Cloudflare DNS token (`cloudflare.ini` on the VM, for certificates)
- the VM's SSH host keys
- WireGuard keys of every peer that was online

## Silent pipes

More checks and their expected output: [verify](netbird-wan-detection.md#verify), [troubleshooting](netbird-wan-detection.md#troubleshooting).

| Alert | Check |
|---|---|
| `lab-netbird-tripwire` | `systemctl status netbird-tripwire.timer` on VM 250, then rsyslog on the node VM 250 runs on |
| `lab-netbird-audit-quiet` | `systemctl is-enabled netbird-audit.timer` and `journalctl -u netbird-audit.service` on ctl-1 (`ssh -t` for sudo), the PAT, the NetBird API |
| `lab-netbird-overlay-quiet` | `systemctl status overlay-log.service` on pod-2, `nft list table inet overlay_log` |
| `lab-netbird-map-quiet` | `journalctl -u netbird-map.service` on pod-2, `netbird status` |

## IPv6 noise

VM 250 rejects every new IPv6 flow out (ICMPv6 is allowed). `/etc/gai.conf` sorts IPv4 first (`netbird_server_prefer_ipv4`), so normal lookups don't try IPv6.
A reject is then something that picked IPv6 on its own: find it by DST and port. If it's harmless, turn IPv6 off for that service. Don't open IPv6.

## Not covered

Whatever happens inside VM 250's memory, traffic that only uses the allowed egress ports to the internet,
and an attacker with root on a Proxmox node.
