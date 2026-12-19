# 43. Central logging with rsyslog over RELP, and Loki for searching it

Status: Accepted

Touches: role:rsyslog, role:journald, service:log-server, service:loki, role:loki, role:netbird_audit

Supersedes [0022](0022-central-logging-relp.md). The RELP decision is unchanged, Loki, the PVE nodes and RFC 3339 are new.

## Context

- Every guest kept its logs in its own journal only. A dead or compromised host takes its history with it, and the NetBird VM, the one most likely to be attacked, can have its local logs wiped
- I want complete logs, good enough for an audit trail (who logged in when), not only for troubleshooting
- The log LXC holds every host's logs as text files. Finding "who logged in where, and who failed" means `grep` over a dozen directories, and nothing alerts on them
- Some security logs never reached the LXC: fail2ban wrote its bans into a file that rsyslog doesn't read, and the PVE nodes didn't forward at all
- The remote files had no year or time zone (`RSYSLOG_TraditionalFileFormat`), which a log database can't place after an outage

- Alternatives for collecting:
  - Persistent journal per host, no central copy (why not: logs die with the host)
  - journald's `systemd-journal-remote` (why not: few tools read it, no per-host text files, weak queueing)
  - rsyslog over plain TCP (why not: messages in flight are lost when the connection drops)
  - rsyslog over TLS (why not: no real gain on the LAN, the server sorts by source ip anyway; needs a CA and cert rotation)
  - rsyslog over RELP (chosen, as in 0022): RELP only drops a message from the client queue once the server has saved it
- Alternatives for searching (0022 rejected Loki as one more stack, that no longer holds):
  - `grep` only (why not: no overview, no alerts)
  - Loki as a Podman app next to Grafana, Alloy alone on the log LXC (why not: logs cross the network, a Loki outage leaves holes in the index, one more thing on a VM that anything can reach)
  - Everything in the log LXC, Grafana and Prometheus too (why not: a web UI with admin rights on the audit copy, and a full disk there stops rsyslog)
  - The Loki ruler with an Alertmanager (why not: two more services and a bridge to ntfy for four rules)
  - Loki and Alloy as packages on the log LXC, alerts in Grafana (chosen)
- Why: Loki next to its only data source loses nothing the LXC doesn't lose anyway, and the audit box gains one reader and one firewalled port

## Decision

Central logging (`roles/journald`, `roles/rsyslog`, `playbooks/base.yml`) and the NixOS VMs (`nixos/base/logging.nix`), shared values in `group_vars/all/base.yml`:
- journald keeps the journal in RAM only (`Storage=volatile`, `RuntimeMaxUse` 100M) with rate limits
- rsyslog reads it with `imjournal` and writes local files: `/var/log/messages`, `secure`, `cron`, `maillog`, `boot.log`, rotated weekly, 4 kept
- The first start of rsyslog begins at the end of the journal (`IgnorePreviousMessages`), not at its oldest entry
- Everything is forwarded with `omrelp` to the log LXC, through a disk-assisted queue (`resumeRetryCount=-1`, `saveOnShutdown`), so messages wait while the server is down and survive a reboot
- The NixOS VMs take the journal over the syslog socket (the NixOS module's `imuxsock`) and write `messages`, `secure`, `boot.log`
- New: the PVE nodes forward the same way (`base.yml`, `rsyslog` only). They keep their persistent, capped journal (`playbooks/journald.yml`) and are allowed in `log.fw`
- New: fail2ban logs to the journal everywhere it is set up (`lxc_base`, `vm_base`, `pve_fail2ban`), so its bans are forwarded

The log LXC (CT 301, `.151`, pve-3):
- Separate from the app VMs, so a dead VM's last logs survive. While pve-3 is off, the senders queue on disk and catch up
- Takes RELP on `log_relp_port` (20514) and writes `/var/log/remote/<host>/<program>.log`, one directory per host
- The host name comes from the sender's ip through a lookup table built from the inventory, not from what the message claims
- New: the files are RFC 3339 (`RSYSLOG_FileFormat`), so a line carries year, zone and microseconds
- Keeps 90 days, daily rotation, compressed
- The PVE firewall (`log.fw`) lets RELP in only from the known hosts. The NetBird VM may only reach the log LXC on `log_relp_port` (`netbird.fw`)
- `prevent_destroy` in tofu: it is the audit copy

Loki and Alloy on the same LXC ([`roles/loki`](../../ansible/roles/loki/README.md)):
- Packages from apt.grafana.com, pinned to their major, upgraded by `update.yml` like every other package ([0024](0024-ansible-run-os-updates.md))
- Configs under `/etc/homelab/`, with systemd drop-ins pointing the services there. Templating the packages' own files would make `dpkg --verify` fail after every upgrade and block the AIDE auto-accept ([0042](0042-aide-auto-accept-after-package-upgrades.md)). `/var/lib/loki` and `/var/lib/alloy` are excluded from AIDE
- Single binary, filesystem storage, TSDB index, no auth. Loki listens on the LAN address, port 3100 is open only to Grafana's host and Gatus' host (`log.fw`), the source follows the apps when they move
- The data is its own 16 GB volume, so a full Loki can't stop rsyslog. The CT gets 1 GB RAM. The role refuses to run without that mount. The provider would replace the CT for a new mount point, so the volume is added by hand with `pct set` first and tofu is applied only when its plan shows no replacement
- Retention 30 days through the compactor. The files keep 90, Loki is a disposable index of them
- Alloy tails `/var/log/remote/*/*.log` only, with two labels, `host` and `program`, both from the path. User, source IP and pid are parsed at query time, never labels. It also reads the LXC's own auth log, which rsyslog doesn't forward
- The [NetBird audit watcher](../../ansible/roles/netbird_audit/README.md) runs on ctl-1 and sends selected security events to its journal. The token is a host-encrypted systemd credential. The first run marks the existing history as backfill

Grafana, still a Podman app on pod-2 ([0041](0041-grafana-dashboards-as-code.md)):
- Loki is a second provisioned datasource, with a fixed uid
- The dashboard `lab-security` shows ssh logins per host, failed logins by source IP, sudo commands, bans and the raw auth log
- Dashboards no longer only look: Grafana-managed alert rules are provisioned as files next to them. Failed ssh logins above `alert_ssh_failed_per_hour` per host, any password login, any ban, a login from an address that isn't a known admin source (ctl-0, ctl-1, pod-2, the PVE nodes)
- A new alert sender joins the list of [0019](0019-ntfy-single-alert-channel.md): Grafana, through a webhook contact point to the same ntfy topic, which stays a secret in the vault. The text has the host and a count only, no users or addresses, since ntfy.sh is public

- Enforced by: `rsyslogd -N1` before every restart, the source allowlist in `pve_firewall_log_sources`, `loki -verify-config` and `alloy fmt` before a config lands, the mount check in the role, Gatus' check of `/ready`

## Consequences

- Easier: one place to `grep` across all hosts, history outlives the host it came from, plain text files readable without any tool
- Easier: one query for who logged in where, and an alert when it isn't who it should be
- Easier: the audit copy is unchanged, Loki can be wiped and rebuilt from the files

- Harder: `journalctl -b -1` shows nothing after a reboot, the history is in `/var/log/messages` or on the log LXC
- Harder: Loki and Alloy are not in Debian, a third-party apt source to trust. A new major is a change in the role
- Harder: Grafana and its rules now depend on the log LXC. While pve-3 is off the rules find nothing, and Gatus is the one that says Loki is down
- Harder: the log LXC runs two more services, and its volume can't be added through tofu alone

- Accepted: logs cross the LAN in plain text
- Accepted: the log LXC is a single copy, a disk loss there loses the central history (the hosts still keep 4 weeks locally)
- Accepted: on the NixOS VMs, messages sent while rsyslog is down (a `nixos-rebuild` restart) are lost, journald only buffers the socket
- Accepted: Loki has no login. Anything on Grafana's or Gatus' host can read every log and push fake lines, the rsyslog files stay the truth
- Accepted: the ntfy topic is part of the contact point, in a secret file on pod-2 and in Grafana's database
- Accepted: the alert rules only run while Grafana does. Grafana and Prometheus stay on pod-2 for now, their place is decided again at the pve-3 swap
- Accepted: Loki's 30 days are shorter than the files' 90, older events are `grep` again
- Accepted: the trusted-address list for the login alert is wide (pod-2 stands for every VPN login, the PVE nodes for each other)

- Related: [0007](0007-group-vars-single-source-of-truth.md) (ports, ips), [0009](0009-aide-with-manual-accept.md) (AIDE), [0019](0019-ntfy-single-alert-channel.md) (a new alert sender), [0022](0022-central-logging-relp.md) (superseded), [0032](0032-edge-vm-traefik-adguard-on-nixos.md) (edge), [0035](0035-nixos-for-netbird-and-edge.md) (NixOS VMs), [0041](0041-grafana-dashboards-as-code.md) (dashboards now carry alert rules too), [0042](0042-aide-auto-accept-after-package-upgrades.md) (configs outside package paths), [0071](0071-netbird-wan-detection-and-containment.md) (WAN detection)
