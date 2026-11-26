# vm_base

- Hardening and base packages every VM gets, whatever runs on it. Debian, Rocky Linux 10 on pod-3, Rocky Linux 9 on the NetBird VM
- The firewall and the container runtime are not part of it: `vm-preparation.yml` adds ufw (firewalld on EL), `roles/podman_base` adds Podman

## Runs on

- `pod_vms` and `netbird_server`, in `playbooks/vm-preparation.yml`. Not the PVE nodes
- ctl-1 (bare metal) in `playbooks/ctl-preparation.yml`, without guest agent and cockpit
- The LXCs get `roles/lxc_base`, which reuses `tasks/unattended_upgrades.yml`

## How it works

Package and unit names come from `vars/Debian.yml` or `vars/RedHat.yml` (`include_vars` on `os_family`). Tasks only branch where the behaviour differs.

1. EL only: enables CRB (`dnf config-manager`) and EPEL (the release rpm and key of the host's major version, 9 or 10). Registration (`vm_base_rhel_registration`, off) is for a RHEL guest only: `redhat_subscription` with the activation key + org id from the vault, over D-Bus so the key stays out of argv, then `rhc connect` for Insights and remote management (skipped once `vm_base_insights_marker` exists). Rocky and Alma are handled like each other: no registration
2. Installs `vm_base_packages` (guest agent, cockpit, auditd, fail2ban, update tooling, ...). Debian adds AppArmor, needrestart and python3-systemd (fail2ban's journal backend), EL adds the SELinux tools. node_exporter comes without its recommends on Debian (they pull ipmitool + openipmi), from EPEL on EL
3. Debian: unattended-upgrades, security origins only, no automatic reboot. EL: `dnf-automatic` with `upgrade_type = security`, no reboot, and a check that the repos carry security errata
4. EL: `getenforce` must say Enforcing
5. sysctl from `vm_base_sysctl` (syncookies, no redirects, rp_filter, no IPv6, ...) merged with `vm_base_sysctl_extra`, and the same keys removed from `/etc/sysctl.conf`
6. Login banner in `/etc/issue` + `/etc/issue.net`
7. sshd: the drop-in `/etc/ssh/sshd_config.d/00-homelab.conf` with no root login, no passwords, no X11, `MaxAuthTries` + keepalive from group_vars, then `vm_base_sshd_extra` (checked with `sshd -t`). First match wins, so it also beats EL's `50-redhat.conf` (`X11Forwarding yes`)
8. fail2ban logs to the journal (`/etc/fail2ban/fail2ban.d/10-homelab.local`, `logtarget = SYSTEMD-JOURNAL`), so the bans reach rsyslog and the log LXC. The default is a log file rsyslog does not read. EL also gets a `[sshd]` jail with the systemd backend
9. auditd watches shadow, passwd, sudoers, sshd_config and `sshd_config.d`. A change loads the rules with `augenrules --load`, since auditd refuses a manual restart on EL
10. Cockpit (`/etc/cockpit/cockpit.conf`): the browser origin `https://<host>.<domain>` and `X-Forwarded-Proto`, since it sits behind Traefik. A change stops `cockpit.service`, the socket starts it again with the new config
11. Timezone, hostname = inventory name (also `127.0.1.1` in `/etc/hosts`), then enables `vm_base_services`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `vm_base_packages` | see `defaults/main.yml` | Packages installed on every host (vars/\<os_family>.yml) |
| `vm_base_rp_filter` | `1` | net.ipv4.conf.all.rp_filter, 1 = strict. 2 (loose) on pod-2, the netbird routing peer |
| `vm_base_sysctl_file` | `/etc/sysctl.d/90-vm-base.conf` | Where the sysctl keys persist, Debian 13 reads only /etc/sysctl.d at boot |
| `vm_base_sysctl` | see `defaults/main.yml` | Sysctl keys and values applied on every host |
| `vm_base_sysctl_extra` | `{}` | More sysctl keys for one group, merged over vm_base_sysctl |
| `vm_base_sshd_extra` | `[]` | More lines for the sshd drop-in (Ciphers, KexAlgorithms, MACs), checked with sshd -t |
| `vm_base_services` | see `defaults/main.yml` | Services enabled and started, plus `cockpit.socket` when `vm_base_cockpit` (vars/\<os_family>.yml) |
| `vm_base_sshd_service` | see `defaults/main.yml` | Name of the ssh unit (vars/\<os_family>.yml) |
| `vm_base_guest_agent` | `true` | Installs qemu-guest-agent. Off on bare metal (ctl-1) |
| `vm_base_cockpit` | `true` | Installs cockpit and starts its socket. Off on ctl-1 |
| `vm_base_cockpit_origins` | `['https://{{ inventory_hostname }}.{{ domain }}']` | Websocket origins cockpit accepts behind the edge proxy (`Origins`) |
| `vm_base_cockpit_protocol_header` | `X-Forwarded-Proto` | Header telling cockpit the proxy spoke TLS (`ProtocolHeader`) |
| `vm_base_sshd_dropin` | `/etc/ssh/sshd_config.d/00-homelab.conf` | sshd drop-in with the hardening, first match wins |
| `vm_base_rhel_registration` | `false` | Register a RHEL guest with the activation key and rhc connect, off by default (pod-3 runs Rocky Linux) |
| `vm_base_rhsm_org_id` | `rhsm_org_id \| default('')` | Red Hat organization id (vault), el only |
| `vm_base_rhsm_activation_key` | `rhsm_activation_key \| default('')` | Red Hat activation key (vault), el only |
| `vm_base_insights_marker` | `/etc/insights-client/.registered` | File insights-client writes once registered, rhc connect is skipped when it exists |
| `vm_base_crb_repo` | see `defaults/main.yml` | CRB repo id on a registered RHEL |
| `vm_base_epel_release_url` | see `defaults/main.yml` | The epel-release rpm |
| `vm_base_epel_key_url` | see `defaults/main.yml` | EPEL's signing key |
| `vm_base_dnf_upgrade_type` | `security` | What dnf-automatic installs |
<!-- settings:end -->

Also from group_vars, shared with the other hosts: `login_banner_text`, `ssh_*`, `timezone`.

## Related

- [ADR 0024: OS updates through one Ansible run](../../../docs/adr/0024-ansible-run-os-updates.md)
- `lxc_base` role (the LXC side), `podman_base` role (runs next)
