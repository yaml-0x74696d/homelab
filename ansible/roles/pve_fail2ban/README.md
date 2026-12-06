# pve_fail2ban

- fail2ban with the sshd jail on the PVE nodes, the same jail the LXCs have (`roles/lxc_base`)
- The web UI (8006) has no jail, by choice: LAN only

## Runs on

- proxmox (`playbooks/deploy-pve-fail2ban.yml`)

## How it works

1. Installs fail2ban and python3-systemd
2. `/etc/fail2ban/jail.d/10-homelab.local` turns on `[sshd]` with the systemd backend: sshd logs to the journal, there's no auth log file
3. `/etc/fail2ban/fail2ban.d/10-homelab.local` sets `logtarget = SYSTEMD-JOURNAL`: bans go to the journal, so rsyslog forwards them (the default log file isn't read by it)
4. Bans land in fail2ban's own nftables table, next to the PVE firewall's
5. `fail2ban-client banned` on a node shows what's banned

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pve_fail2ban_packages` | `[fail2ban, python3-systemd]` | fail2ban and python3-systemd for its journal backend |
<!-- settings:end -->
