# vm_base

- Hardening and base packages every Debian VM gets, whatever runs on it
- The firewall and the container runtime are not part of it: `vm-preparation.yml` adds ufw, `roles/podman_base` adds Podman

## Runs on

- `pod_vms`, in `playbooks/vm-preparation.yml`. Not the PVE nodes or the NetBird VM
- ctl-1 (bare metal) in `playbooks/ctl-preparation.yml`, without guest agent and cockpit
- The LXCs get `roles/lxc_base`, which reuses `tasks/unattended_upgrades.yml`

## How it works

1. Installs `vm_base_packages` (auditd, fail2ban, python3-systemd for its journal log and backend, AppArmor, unattended-upgrades, needrestart, ...), the guest agent and cockpit when on, and node_exporter without its recommends (they pull ipmitool + openipmi)
2. unattended-upgrades: security origins only, no automatic reboot. Stops if apt has no Debian-Security source
3. sysctl from `vm_base_sysctl` (syncookies, no redirects, rp_filter, no IPv6, ...), and the same keys removed from `/etc/sysctl.conf`
4. Login banner in `/etc/issue` + `/etc/issue.net`
5. sshd: no root login, no passwords, no X11, `MaxAuthTries` + keepalive from group_vars
6. fail2ban logs to the journal (`/etc/fail2ban/fail2ban.d/10-homelab.local`, `logtarget = SYSTEMD-JOURNAL`), so the bans reach rsyslog and the log LXC. The default is a log file rsyslog doesn't read
7. auditd watches shadow, passwd, sudoers and sshd_config
8. Cockpit (`/etc/cockpit/cockpit.conf`): the browser origin `https://<host>.<domain>` and `X-Forwarded-Proto`, since it sits behind Traefik. A change stops `cockpit.service`, the socket starts it again with the new config
9. Timezone, hostname = inventory name (also `127.0.1.1` in `/etc/hosts`), then enables `vm_base_services`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `vm_base_packages` | see `defaults/main.yml` | Packages installed on every host |
| `vm_base_rp_filter` | `1` | net.ipv4.conf.all.rp_filter, 1 = strict. 2 (loose) on pod-2, the netbird routing peer |
| `vm_base_sysctl_file` | `/etc/sysctl.d/90-vm-base.conf` | Where the sysctl keys persist, Debian 13 reads only /etc/sysctl.d at boot |
| `vm_base_sysctl` | see `defaults/main.yml` | Sysctl keys and values applied on every host |
| `vm_base_services` | `[auditd, fail2ban, apparmor, prometheus-node-exporter]` | Services enabled and started, plus `cockpit.socket` when `vm_base_cockpit` |
| `vm_base_guest_agent` | `true` | Installs qemu-guest-agent. Off on bare metal (ctl-1) |
| `vm_base_cockpit` | `true` | Installs cockpit and starts its socket. Off on ctl-1 |
| `vm_base_cockpit_origins` | `['https://{{ inventory_hostname }}.{{ domain }}']` | Websocket origins cockpit accepts behind the edge proxy (`Origins`) |
| `vm_base_cockpit_protocol_header` | `X-Forwarded-Proto` | Header telling cockpit the proxy spoke TLS (`ProtocolHeader`) |
<!-- settings:end -->

Also from group_vars, shared with the other hosts: `login_banner_text`, `ssh_*`, `timezone`.

## Related

- [ADR 0024: OS updates through one Ansible run](../../../docs/adr/0024-ansible-run-os-updates.md)
- `lxc_base` role (the LXC side), `podman_base` role (runs next)
