# 71. WAN detection and containment for the NetBird VM

Status: Proposed

Touches: role:pve_firewall, role:netbird_server, role:netbird_agent, role:netbird_audit, app:grafana, host:netbird, host:pod-2, host:ctl-1, playbook:netbird-isolate.yml, playbook:netbird-peer-block.yml, playbook:netbird-evidence-preflight.yml, playbook:netbird-evidence.yml

## Context

- The NetBird VM (VM 250) is the one host the WAN reaches ([0003](0003-netbird-instead-of-port-forwards.md), [0051](0051-netbird-vm-on-rocky-linux-9.md)). CrowdSec and fail2ban only stop known or noisy attackers ([0052](0052-crowdsec-on-the-netbird-vm.md))
- Anything that runs on the VM can be switched off by whoever owns it. Detection that should survive root there has to live outside it
- The first version logged some of the VM's traffic but alerted on little of it. Most outcomes had no signal, alert or heartbeat, and there was no containment
- One admin, alerts go to ntfy on the phone

- Alternatives:
  - Agents and checks on VM 250 only (why not: root on the VM silences them)
  - A separate IDS box or SPAN port (why not: more hardware and rules than one admin can tune)
  - Outcome-based detection outside the VM, plus one-click containment (chosen)
  - Keep as is (why not: a LAN pivot, egress or a rogue peer would go unseen)
- Why: every outcome in the goals gets a signal, an alert and a heartbeat, and the parts that matter most sit where root on VM 250 can't reach them

## Decision

The setup:
- Proxmox firewall on VM 250 (`roles/pve_firewall`, `netbird.fw.j2`): LAN drops and IPv6 rejects logged, egress allowed only on `netbird_egress_ports` (443, 80, 4460, 123/udp), everything else out allowed but logged. IPv6 out is rejected and `/etc/gai.conf` prefers IPv4 (`netbird_server_prefer_ipv4`). Logs reach Loki through the node's rsyslog ([0043](0043-central-logging-and-loki.md))
- A tripwire on VM 250 (`roles/netbird_server`) probes the gateway on `netbird_tripwire_port` every `netbird_tripwire_interval`. The drop it causes is the heartbeat for the LAN alert
- pod-2, the routing peer (`roles/netbird_agent`): nft table `inet overlay_log` in prerouting logs overlay flows before masquerade and holds the peer block and cut-all sets. A timer hashes the network map
- ctl-1 (`roles/netbird_audit`): every audit event from the NetBird API, classed as login, change or tamper, with a heartbeat and the token's days left
- Grafana (`apps/grafana`): 16 rules in group `netbird`, 7 critical, 9 warning. Critical goes to ntfy at priority 5
- Containment, each a Semaphore template with an undo: `netbird-isolate.yml` (VM 250 only reachable from ctl-1, the admin hosts and `router_wg_cidr`), `netbird-peer-block.yml` (one peer or all routing at pod-2)
- Evidence: `netbird-evidence.yml` takes a RAM snapshot that stays on the VM's node, then exports the Loki streams to the log CT

How it runs:
1. An alert fires, the [runbook](../netbird-egress-runbook.md) maps it to a step. How the parts work and how to check them: [NetBird WAN detection](../netbird-wan-detection.md)
2. Block the peer, remove it in the dashboard, then isolate VM 250
3. Snapshot and logs, then rebuild and rotate

- Enforced by: the heartbeat alerts (tripwire, audit, overlay, map), `argument_specs` on every new role variable, `scripts/test_netbird_audit.py` and `scripts/test_netbird_evidence.py`

## Consequences

- Easier: a LAN pivot, egress, a rogue peer or an admin change each pages within minutes
- Easier: containment is one Semaphore run, and so is the undo
- Easier: the firewall, pod-2 and audit signals keep working with root on VM 250

- Harder: four new timers and a watcher to keep alive, each with its own quiet alert
- Harder: the private lists `netbird_known_peer_ips` and `netbird_audit_known_initiators` have to follow every new peer and admin
- Harder: a normal `deploy-pve-firewall.yml` run while isolated undoes the isolation

- Accepted: the RAM snapshot stays on the node, so it is lost if that node is
- Accepted: egress on the allowed ports and what happens in the VM's memory stay unseen
- Accepted: block and cut-all at pod-2 cover IPv4 only
- Accepted: IPv6 rejects only warn, and only off the quiet ports: CrowdSec and NetBird (Go) try IPv6 on 443 every 30 min
- Accepted: the catch-all lets unknown ports out and only alerts, 443 has to stay open anyway and a block would break a legitimate new port quietly
- Accepted: a peer change of my own pages `netbird network map changed` as critical, it is the only signal of a change made in NetBird's database without the API

- Related: [0003](0003-netbird-instead-of-port-forwards.md) (NetBird), [0022](0022-central-logging-relp.md) (RELP), [0040](0040-netbird-policy-as-code.md) (policy as code), [0043](0043-central-logging-and-loki.md) (Loki), [0051](0051-netbird-vm-on-rocky-linux-9.md) (NetBird VM), [0052](0052-crowdsec-on-the-netbird-vm.md) (CrowdSec)
