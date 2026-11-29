# loki

- Loki and Alloy as packages on the log LXC: the rsyslog files become searchable, 30 days, in Grafana
- Leaves the dashboards and alerts to `apps/grafana`, the port to `roles/pve_firewall`, the volume to tofu (the config) and a hand-made `pct set`

## Runs on

- The log LXC (`log`, `playbooks/deploy-loki.yml`). The LXC needs its own mount at `loki_data_dir` first (see below), and `roles/rsyslog` in server mode (`playbooks/base.yml`)

## The volume comes first, by hand

A new `mount_point` on an existing CT is ForceNew in the provider (bpg 0.111.1): `tofu apply` would replace CT 301 and lose the logs. So:

1. On pve-3: `pct set 301 -mp0 <vm_datastore>:16,mp=/var/lib/loki,backup=0`, then restart the CT
2. `tofu plan` has to show no replacement of the log CT. If it does, stop and fix the config to match what `pct config 301` says. The CT has `prevent_destroy`, so an apply that would replace it fails anyway
3. Only then the targeted apply for the memory (`-target='proxmox_virtual_environment_container.log'`)

## How it works

1. Stops unless `loki_data_dir` is a mount point. Loki on the root disk could fill it and stop rsyslog, and with it the audit copy
2. Adds the `grafana` apt source (deb822, armored key in `/etc/apt/keyrings`)
3. Pins `loki` and `alloy` to their major (`/etc/apt/preferences.d/grafana.pref`), then installs both. `update.yml` upgrades them inside that major, unattended-upgrades doesn't touch this repo
4. Configs live in `/etc/homelab/loki/config.yml` and `/etc/homelab/alloy/config.alloy`, paths no package owns. The packages' own files (`/etc/loki/config.yml`, `/etc/default/alloy`) stay as shipped, so `dpkg --verify` is clean and the AIDE auto-accept still works after an upgrade ([ADR 0042](../../../docs/adr/0042-aide-auto-accept-after-package-upgrades.md))
5. Both configs are checked before they land (`loki -verify-config`, `alloy fmt`)
6. A systemd drop-in each points the service at that config. Alloy's resets `EnvironmentFile=` first, since that overrides `Environment=`
7. Enables and starts both

## What Loki does

- Single binary, filesystem storage, TSDB index, schema v13, no auth: it listens on the log LXC's LAN address, port `loki_port`
- Only Grafana's host (and Gatus') may reach that port, `log.fw` in `roles/pve_firewall`. Anyone who gets through can read and push logs
- The compactor deletes chunks older than `loki_retention_days`. Retention only runs with `retention_enabled` and `delete_request_store`, both set
- No `service_name` label (`discover_service_name: []`)

## What Alloy reads

- `<loki_remote_log_dir>/*/*.log`, nothing else: `.log.1` is plain text and would be read twice, `.gz` isn't read
- Labels `host` and `program`, both from the path. No user, IP or pid as a label: Grafana parses those at query time
- The RFC 3339 stamp of each line becomes the entry's time (`RSYSLOG_FileFormat`, `roles/rsyslog`). Old-format lines (no year) are dropped
- The log LXC's own `/var/log/secure`, with `host` = the LXC and `program` from the line. It has no year, Alloy takes the current one
- Alloy runs as `alloy`, a member of `adm` (its package does that): it reads the files and directories of group `adm`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `loki_apt_uri` | `https://apt.grafana.com` | apt source of the Grafana packages |
| `loki_apt_suite` | `stable` | apt suite |
| `loki_apt_key_url` | `https://apt.grafana.com/gpg.key` | Armored signing key, kept in `/etc/apt/keyrings/grafana.asc` |
| `loki_major` | `3` | Major of Loki the apt pin allows. A new major is a change here |
| `loki_alloy_major` | `1` | Major of Alloy the apt pin allows |
| `loki_listen_address` | `log_ip` | Loki's listen address, the log LXC's LAN IP |
| `loki_listen_port` | `loki_port` | Loki's HTTP port (`loki_port` in `ports.yml`), open to Grafana's host only |
| `loki_data_dir` | `/var/lib/loki` | Chunks, index and WAL. Must be its own mount, the role stops if it isn't |
| `loki_retention_days` | `30` | Days the compactor keeps the logs |
| `loki_results_cache_mb` | `50` | Loki's query result cache in RAM, MB |
| `loki_config_dir` | `/etc/homelab/loki` | Where Loki's config lives, outside the package's `/etc/loki` |
| `loki_alloy_config_dir` | `/etc/homelab/alloy` | Where Alloy's config lives, outside the package's `/etc/alloy` |
| `loki_remote_log_dir` | `/var/log/remote` | The rsyslog server's dir, same as `rsyslog_remote_dir`. Alloy reads `*/*.log` in it |
| `loki_local_auth_log` | `/var/log/secure` | The log LXC's own auth log, which rsyslog doesn't forward |
<!-- settings:end -->

## Notes

- The data is a disposable index of the rsyslog files, which stay the source of truth (90 days)
- The data dir is excluded from AIDE, as is `/var/lib/alloy` (`aide_excludes_by_group`)
- A new major of Loki or Alloy: change `loki_major` / `loki_alloy_major`, read the release notes first
- Series count: check `ls /var/log/remote/*/ | sort | uniq -c | sort -n` for program names that never end (transient units, container IDs) before relying on it

## Related

- [ADR 0043: central logging with rsyslog over RELP, and Loki](../../../docs/adr/0043-central-logging-and-loki.md)
- `roles/rsyslog`, `roles/pve_firewall` (`log.fw`), `apps/grafana` (datasource, `lab-security`, alerts), `tofu/lxc.tf` (the mount)
