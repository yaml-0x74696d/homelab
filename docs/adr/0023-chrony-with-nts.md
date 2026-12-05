# 23. chrony with NTS for time sync

Status: Accepted

Touches: role:chrony

## Context

- Debian's default `systemd-timesyncd` syncs from the Debian pool over plain NTP
- Plain NTP isn't authenticated: anyone on the path can feed a wrong time
- A wrong clock breaks TLS certificates, TOTP logins (Authentik, Vaultwarden) and the order of log lines across hosts

- Alternatives:
  - Keep timesyncd (why not: no NTS, only one source at a time)
  - chrony from the Debian pool (why not: the pool has no NTS)
  - The router as LAN time server (why not: plain NTP, one source, mediocre accuracy)
  - pve-3 as LAN time server for the guests (why not: one more thing to run, and it would still need a trusted upstream)
- Why: chrony with NTS gives authenticated time from several independent sources with no extra service

## Decision

- chrony on every VM and ctl-1 (`roles/chrony`, `playbooks/base.yml`, NixOS VMs: `nixos/base/time.nix`), sources only with `iburst nts`
- Servers (`chrony_servers` in `group_vars/all/base.yml`): `ptbtime1/2/3.ptb.de` (PTB, stratum 1) and `time.cloudflare.com`
- `makestep 1 3` steps the clock on the first updates after boot or a VM resume, `rtcsync` keeps the RTC in step
- The NixOS VMs keep the module's `rtcautotrim`, the Debian VMs use `rtcsync`
- LXCs use the host's clock, the PVE nodes keep their own chrony
- NTS needs outbound tcp/4460 for the key exchange, then udp/123

- Enforced by: `nts` on every server line (`roles/chrony/templates/chrony.conf.j2`) and `enableNTS` (`nixos/base/time.nix`). `chronyc -N authdata` shows `NTS` for every source

## Consequences

- Easier: a spoofed time source is rejected, not trusted
- Easier: four sources, chrony picks the best and drops outliers

- Harder: depends on a short, fixed server list instead of the pool

- Accepted: if all four servers are unreachable, the clock free-runs until they're back

- Related: [0014](0014-authentik-as-idp.md) (TOTP), [0022](0022-central-logging-relp.md) (log timestamps across hosts), [0050](0050-nixos-for-edge.md) (NixOS edge)
