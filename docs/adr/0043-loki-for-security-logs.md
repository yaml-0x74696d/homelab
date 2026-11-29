# 43. Loki for searchable security logs

Status: Accepted

Amends [0022](0022-central-logging-relp.md): its rejection of Loki no longer stands. The files stay the source of truth.

## Context

- The log LXC holds every host's logs as text files, 90 days. Finding "who logged in where, and who failed" means `grep` over a dozen directories
- Nothing alerts on the logs. A password login, a ban or a login from a new address is only found by reading
- Some security logs never reached the LXC: fail2ban wrote its bans into a file that rsyslog doesn't read, and the PVE nodes didn't forward at all
- The remote files had no year or time zone (`RSYSLOG_TraditionalFileFormat`), which a log database can't place after an outage

- Alternatives:
  - Keep `grep` only (why not: no overview, no alerts)
  - Loki as a Podman app next to Grafana, Alloy alone on the log LXC (why not: logs cross the network, a Loki outage leaves holes in the index, one more thing on a VM that anything can reach)
  - Everything in the log LXC, Grafana and Prometheus too (why not: a web UI with admin rights on the audit copy, and a full disk there stops rsyslog)
  - The Loki ruler with an Alertmanager (why not: two more services and a bridge to ntfy for four rules)
  - Loki and Alloy as packages on the log LXC, alerts in Grafana (chosen)
- Why: Loki next to its only data source loses nothing the LXC doesn't lose anyway, and the audit box gains one reader and one firewalled port

## Decision

Loki and Alloy on the log LXC ([`roles/loki`](../../ansible/roles/loki/README.md)):
- Packages from apt.grafana.com, pinned to their major, upgraded by `update.yml` like every other package ([0024](0024-ansible-run-os-updates.md))
- Configs under `/etc/homelab/`, with systemd drop-ins pointing the services there. Templating the packages' own files would make `dpkg --verify` fail after every upgrade and block the AIDE auto-accept ([0042](0042-aide-auto-accept-after-package-upgrades.md)). `/var/lib/loki` and `/var/lib/alloy` are excluded from AIDE
- Single binary, filesystem storage, TSDB index, no auth. Loki listens on the LAN address, port 3100 is open only to Grafana's host and Gatus' host (`log.fw`), the source follows the apps when they move
- The data is its own volume (16 GB, tofu mount point), so a full Loki can't stop rsyslog. The CT gets 1 GB RAM. The role refuses to run without that mount
- Retention 30 days through the compactor. The files keep 90, Loki is a disposable index of them
- Alloy tails `/var/log/remote/*/*.log` only, with two labels, `host` and `program`, both from the path. User, source IP and pid are parsed at query time, never labels. It also reads the LXC's own auth log, which rsyslog doesn't forward

Fixes that come with it:
- The server writes the remote files as RFC 3339 (`RSYSLOG_FileFormat`), so Alloy takes the real time of a line, also for a backlog after pve-3 was off
- fail2ban logs to the journal everywhere it is set up (`lxc_base`, `vm_base`, `pve_fail2ban`), so its bans are forwarded
- The PVE nodes forward their logs over RELP like the guests (`base.yml`, `rsyslog` only), and are allowed in `log.fw`

Grafana, still a Podman app on pod-2 ([0041](0041-grafana-dashboards-as-code.md)):
- Loki is a second provisioned datasource, with a fixed uid
- The dashboard `lab-security` shows ssh logins per host, failed logins by source IP, sudo commands, bans and the raw auth log
- Dashboards no longer only look: Grafana-managed alert rules are provisioned as files next to them. Failed ssh logins above `alert_ssh_failed_per_hour` per host, any password login, any ban, a login from an address that isn't ctl-0 or ctl-1
- A new alert sender joins the list of [0019](0019-ntfy-single-alert-channel.md): Grafana, through a webhook contact point to the same ntfy topic, which stays a secret in the vault. The text has the host and a count only, no users or addresses, since ntfy.sh is public.

- Enforced by: `loki -verify-config` and `alloy fmt` before a config lands, the mount check in the role, the firewall source list, Gatus' check of `/ready`

## Consequences

- Easier: one query for who logged in where, and an alert when it isn't who it should be
- Easier: the audit copy is unchanged, Loki can be wiped and rebuilt from the files

- Harder: Loki and Alloy are not in Debian, a third-party apt source to trust. A new major is a change in the role
- Harder: Grafana and its rules now depend on the log LXC. While pve-3 is off the rules find nothing, and Gatus is the one that says Loki is down
- Harder: the log LXC runs two more services and holds a second copy of the data in another form

- Accepted: Loki has no login. Anything on Grafana's or Gatus' host can read every log and push fake lines, the rsyslog files stay the truth
- Accepted: the ntfy topic sits in Grafana's database as part of the contact point
- Accepted: the alert rules only run while Grafana does. Grafana and Prometheus stay on pod-2 for now, their place is decided again at the pve-3 swap
- Accepted: Loki's 30 days are shorter than the files' 90, older events are `grep` again

- Related: [0009](0009-aide-with-manual-accept.md) (AIDE), [0019](0019-ntfy-single-alert-channel.md) (a new sender), [0022](0022-central-logging-relp.md) (amended), [0041](0041-grafana-dashboards-as-code.md) (dashboards now carry alert rules too), [0042](0042-aide-auto-accept-after-package-upgrades.md) (configs outside package paths)
