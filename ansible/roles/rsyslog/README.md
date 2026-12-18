# rsyslog

- Log files on every guest (`/var/log/messages`, `secure`, `cron`, `maillog`, `boot.log`)
- Everything is also sent to the log LXC (CT 301) over RELP. A message only leaves the queue once the server has saved it
- On the log LXC (`rsyslog_mode: server`, set in `host_vars/log.yml`) it also receives and writes one directory per host

## Runs on

- All guests and ctl-1 (`pod_vms`, `podman_hosts`, `lxc_containers`), and the pve nodes (`proxmox`, only this role: they keep their persistent journal, `playbooks/journald.yml`), in `playbooks/base.yml`
- The NetBird VM (`netbird_server` group) runs this role through `base.yml`, edge gets the same from `nixos/base/logging.nix`

## How it works

1. Installs `rsyslog_packages` (`rsyslog`, `rsyslog-relp`). EL also labels `rsyslog_relp_port` as `syslogd_port_t` (`community.general.seport`), or SELinux blocks the RELP connection
2. Renders `/etc/rsyslog.conf`: reads the journal with `imjournal` (state file, rate limit; the first start begins at the end of the journal, not its oldest entry) and writes those files. `imuxsock` is loaded without the system socket, only for extra sockets packages add (postfix's chroot on the LXCs)
3. Renders `/etc/logrotate.d/rsyslog` for those files. The reopen command after a rotate is `rsyslog_rotate_command` (`vars/<os_family>.yml`)
4. Client: `/etc/rsyslog.d/90-forward.conf` sends everything with `omrelp`. A disk-assisted queue holds messages while the log LXC is down and survives a reboot
5. Server: `10-server.conf` takes RELP on `log_relp_port` and writes `<rsyslog_remote_dir>/<host>/<program>.log` with `RSYSLOG_FileFormat` (RFC 3339 stamps: year, zone, microseconds, which Alloy parses). Dirs are group `adm`, Alloy reads them as a member of it. The host name comes from the sender's IP through a lookup table built from the inventory (`hosts.json`), not from what the message claims. Unknown IPs go to `unknown/`
6. Checks the whole config with `rsyslogd -N1` before the restart

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `rsyslog_mode` | `client` | client forwards, server also receives (host_vars/log.yml) |
| `rsyslog_server` | `log_ip` | Address clients forward to |
| `rsyslog_relp_port` | `log_relp_port` | RELP port, labelled syslogd_port_t on el |
| `rsyslog_packages` | see `defaults/main.yml` | Packages installed (vars/\<os_family>.yml) |
| `rsyslog_rotate_command` | see `defaults/main.yml` | Reopens the log files after logrotate (vars/\<os_family>.yml) |
| `rsyslog_journal_rate_interval` | `600` | Seconds of imjournal's rate limit window |
| `rsyslog_journal_rate_burst` | `20000` | Messages per window before imjournal drops |
| `rsyslog_pve_firewall_vmid` | `0` | Guest whose outbound Proxmox firewall records are forwarded, 0 disables the input |
| `rsyslog_pve_firewall_checkpoint_lines` | `10` | Firewall log lines between imfile checkpoints |
| `rsyslog_queue_max_disk` | - | Client queue size on disk while the log lxc is unreachable (group_vars base.yml) |
| `rsyslog_resume_interval` | - | Seconds between reconnects (group_vars base.yml) |
| `rsyslog_local_rotate` | - | Weeks of local logs kept on each host (group_vars base.yml) |
| `rsyslog_remote_dir` | `/var/log/remote` | Server, where the remote logs land |
| `rsyslog_remote_retention` | `90` | Server, days the remote logs are kept |
| `rsyslog_server_queue_size` | `50000` | Server, messages in the incoming queue |
| `rsyslog_server_hosts` | see `defaults/main.yml` | Server, source ip to directory name |
<!-- settings:end -->

Also from `group_vars/all/base.yml` (shared with nixos/base): `rsyslog_queue_max_disk` (`1g`, disk cap for the client queue), `rsyslog_resume_interval` (`30`, seconds between reconnects), `rsyslog_local_rotate` (`4`, weeks of local files on each host).

## Notes

- Plain text on the LAN, no TLS. The log LXC only accepts RELP from known hosts (roles/pve_firewall, `log.fw`)
- fail2ban reads the journal (`backend = systemd`), so it doesn't care about the file layout. It also logs to the journal (`logtarget = SYSTEMD-JOURNAL`, `lxc_base`, `vm_base`, `pve_fail2ban`), else its bans stay in a file rsyslog doesn't read
- The local files on every host keep the traditional format (no year), only the remote files on the log LXC are RFC 3339
- The pve nodes are in `rsyslog_server_hosts` already (inventory), their IPs are in `pve_firewall_log_sources`
- Proxmox clients tail the active `/var/log/pve-firewall.log` and forward only outbound `tap<vmid>i<N>-OUT` records for `vmids.netbird`. The collector keeps the sender as `host` and uses `program="pve_firewall_out"`. Packet fields stay in the log body.
- The file input starts at the beginning of the active file when it has no checkpoint. It resumes from local state after restart. Rotated archives are kept locally for review. Unread lines can be missed if rotation happens while rsyslog is down, and a crash can replay lines after the last checkpoint.

## Related

- [ADR 0043: central logging with rsyslog over RELP, and Loki](../../../docs/adr/0043-central-logging-and-loki.md)
- `nixos/base/logging.nix` (edge)
- `pve_firewall` role (`log.fw`, RELP only from known hosts)
