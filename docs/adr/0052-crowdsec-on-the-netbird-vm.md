# 52. CrowdSec on the NetBird VM

Status: Accepted

Touches: role:crowdsec, host:netbird

## Context

- The NetBird VM is the one host the WAN reaches. nginx already answers everything but the gRPC paths and `/relay` with `return 444`, and fail2ban bans repeat offenders ([0051](0051-netbird-vm-on-rocky-linux-9.md))
- CrowdSec adds a community blocklist: addresses other installations saw attacking, dropped before they reach nginx
- Local detection on this VM mostly repeats what the 444 jail already does

- Alternatives:
  - Nothing beyond fail2ban (why not: no list of known attackers, every scanner gets its first hits in)
  - Blocklist only, no local engine (why not: the bouncer needs the engine's local API to get the list)
  - CrowdSec with local scenarios enforced from day one (why not: a false positive on the gRPC paths would lock out a peer, and the scenarios are untested on this traffic)
  - CrowdSec with the blocklist enforced and local scenarios simulated (chosen)
- Why: the blocklist is the real gain, local scenarios only log what they would ban until I have watched them for a week

## Decision

The setup:
- `roles/crowdsec`: the vendor repo, the engine and the nftables bouncer, collections `crowdsecurity/nginx` and `crowdsecurity/linux`, nginx logs through `acquis.d`
- The bouncer hooks into `input`, bans last 4 hours (`profiles.yaml`)
- Global simulation is on, so local scenarios only log. The blocklist decisions are still enforced
- The allowlists cover `lan_cidr`, `100.64.0.0/10` and the gateway, and a parser whitelist covers the WAN gRPC paths and `/relay`
- The console is off (`cscli console disable --all`)
- Metrics are served on `crowdsec_metrics_port`, scraped by Prometheus. Gatus checks that the engine is up and that parsed lines keep rising
- fail2ban stays next to it for `nginx-lan-only` and ssh
- The simulation ends with `cscli simulation disable --global` after a week of clean logs. A ban is lifted with `cscli decisions delete --ip`

- Enforced by: `argument_specs` on the role variables, the gatus checks `crowdsec up` and `crowdsec parsing`, the Grafana dashboard `lab-crowdsec`

## Consequences

- Easier: known scanners are dropped in the firewall before nginx sees them
- Easier: bans and decisions are one command each (`cscli`)

- Harder: one more service and repo on the one VM the WAN reaches, with its own updates
- Harder: a bad allowlist could ban a real peer, which is why the LAN and VPN ranges are listed

- Accepted: the community API receives the attacker address, scenario and time of what the engine sees. The console is off, nothing else is shared
- Accepted: if the engine or bouncer stops, bans stay as loaded and no new list arrives, so the VM fails open
- Accepted: local detection mostly duplicates the 444 jail, it is kept for the logs and the metrics
- Accepted: the vendor repo is a third-party source for packages, signed by its key

- Related: [0003](0003-netbird-instead-of-port-forwards.md) (NetBird), [0009](0009-aide-with-manual-accept.md) (AIDE), [0051](0051-netbird-vm-on-rocky-linux-9.md) (NetBird VM), [0071](0071-netbird-wan-detection-and-containment.md) (WAN detection)
