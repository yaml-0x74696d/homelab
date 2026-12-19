# NetBird incident runbook

Use this when a `lab-netbird-*` alert fires, or when you think the NetBird VM (VM 250) is compromised.
How the parts and alerts work, how to verify and troubleshoot them: [NetBird WAN detection](netbird-wan-detection.md). Why: [ADR 0071](adr/0071-netbird-wan-detection-and-containment.md).

Before any containment, open a recovery session that doesn't depend on NetBird:
the router's WireGuard (fallback VPN) to ctl-0 or ctl-1, tested in the [drill](#drill).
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
| `lab-netbird-v6` | warning | VM 250 tried IPv6 out on an unusual port (rejected) | [IPv6 noise](#ipv6-noise) |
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

`ansible/playbooks/netbird-peer-block.yml`, survey `peer_ip` + `blocked: true`, `cut_all` left **empty**.
The survey fields that aren't used must stay empty, not `false`: a `false` in `cut_all` counts as a cut-all request and the run refuses both at once.
Drops everything from that overlay address at pod-2 before masquerade, and logs it as `nb_block` (rate-limited).
The play checks that the live table shows the change. If that check fails, run it again.

### Cut all VPN routing

Same template, survey `cut_all: true`, `peer_ip` and `blocked` left empty. Nothing from the overlay gets through pod-2 to the LAN.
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

Run `netbird-evidence-preflight` first, then `netbird-evidence`. Both are Semaphore templates with the inventory's SSH key selected:
the job needs Semaphore's SSH agent and doesn't run from a shell on the controller. Survey of `netbird-evidence`:

| Variable | Value |
|---|---|
| `incident_id` | lowercase letters, digits, hyphens, e.g. `netbird-2026-12-19` |
| `incident_start` | `YYYY-MM-DDTHH:MM:SSZ` UTC |
| `incident_end` | same format, exclusive |

The window must lie in the past: Loki only exports what has arrived.

What it does, RAM first ([RFC 3227 order of volatility](https://www.rfc-editor.org/rfc/rfc3227#section-2.1)):

1. Takes a snapshot with RAM of VM 250, description `incident <id>`. It stays on the VM's node.
2. Exports the firewall, ingress and audit streams from Loki to the evidence volume on the log CT while the snapshot runs.
3. Prints the log hashes and the receipt to the job output. Copy them into your notes.

A rerun with the same ID and window continues: a finished snapshot isn't taken again, a failed one is retried.
A stopped VM gets a `skipped` snapshot receipt, and its logs still export.

Review the snapshot within 72 hours, then delete it by hand (Proxmox UI → VM 250 → Snapshots). Keep the receipt.

## 5. After a breach

Assume everything VM 250 held is known to the attacker. Rebuild it, don't clean it.
An isolated VM can't be rebuilt in place (no packages, images or certificates), so the old one is stopped and kept, and a new one is built.

1. Contain (section 3) and collect evidence (section 4). Then stop the old VM: `qm stop 250` on its node. Keep its disk and snapshot for review,
   a `vzdump` of it to PBS is the copy that survives the rebuild
2. Rotate what doesn't need the VM, from the [rotation list](#rotation-list): new values into the vault and `private.yml` before the rebuild
3. Rebuild VM 250 like a first install ([bootstrap, section 4](bootstrap.md#4-the-netbird-vm-rocky-and-edge-nixos)). It has `prevent_destroy`
   ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md)): lift it for this one apply
4. `deploy-pve-firewall.yml` writes the normal rules for the new VM. That ends the isolation on purpose: the old VM is gone
5. NetBird itself: `tofu apply` in `tofu/` (groups, policies, fresh setup keys), a new Auditor token for ctl-1, `netbird_audit_reset: true` once,
   then `deploy-netbird-audit.yml` ([bootstrap, section 7b](bootstrap.md#7b-netbird))
6. Re-enroll pod-2 with the `routing` setup key (`deploy-netbird-agent.yml`), then the other devices one by one
7. Every device and user gets a new id and overlay IP: update `netbird_known_peer_ips` and `netbird_audit_known_initiators`, then the Grafana deploy
8. Undo the pod-2 blocks: `netbird-peer-block.yml` with `cut_all: false`, and `blocked: false` per blocked peer
9. Check every part: [verify](netbird-wan-detection.md#verify)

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

VM 250 rejects every new IPv6 flow out (ICMPv6 is allowed). CrowdSec and NetBird (Go) still try IPv6 first, on 443, every 30 min: those rejects stay in Loki and don't alert.
`lab-netbird-v6` only fires for IPv6 to a port off `netbird_egress_ports`: find it by DST and DPT. If it's harmless, turn IPv6 off for that program. Don't open IPv6.

## Not covered

Whatever happens inside VM 250's memory, traffic that only uses the allowed egress ports to the internet,
and an attacker with root on a Proxmox node.

## Drill

Twice a year and after changes to the isolation, from outside: a laptop on mobile data, NetBird **off**, the router's WireGuard on.
Each step has to pass before the next:

1. SSH to ctl-0 or ctl-1 and log in to Semaphore. Fails: fix the fallback first, don't isolate
2. `netbird-isolate` with `netbird_isolated: true`. Passes when the job ends with `isolated, connections flushed`
3. From ctl-0: `ssh netbird` works, on VM 250 `timeout 5 bash -c 'exec 3<>/dev/tcp/1.1.1.1/443'` and the same to the Traefik IP on 443 both time out (exit 124),
   NetBird clients show the management server unreachable, `{host=~"pve-.*", program="pve_firewall_out"} |~ " 7 tap250i"` shows drops
4. `netbird-isolate` with `netbird_isolated: false`. Passes when both connections from step 3 open again and a NetBird client reconnects.
   Expect one `lab-netbird-egress` page right after: the flush dropped the open WAN connections, so NetBird's next replies (`SPT=443` to a client's high port) look new and hit the catch-all
5. `deploy-pve-firewall.yml --check --diff` shows no change for `250.fw`: the undo restored exactly the normal rules
6. Add a line to the log below, with anything that didn't pass

Drill log:

| Date | From | Result |
|---|---|---|
| 2026-12-19 | LAN (ctl-0) | steps 2-5 passed: isolated in 9 s, 85 level-7 drops, no alert, undo identical. The audit watcher kept running |
| 2026-12-19 | mobile data, router WireGuard, then ctl-1 | passed: SSH to VM 250 through ctl-1, `curl 1.1.1.1` timed out (rc 28) and logged at level 7, NetBird back after the undo |
