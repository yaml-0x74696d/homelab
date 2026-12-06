# 47. pod-3 on Rocky Linux 10, the other guests stay Debian

Status: Accepted

Touches: host:pod-3, role:vm_base, role:pbs

## Context

- [0025](0025-debian-guests-until-x86-64-v3.md) kept every guest on Debian 13 because EL10 needs x86-64-v3 (AVX2) and the CPUs were x86-64-v2. The guests run `cpu type = host`
- pve-3 now runs on a CPU with x86-64-v3. pve-1 and pve-2 do not
- I want the EL world (SELinux, dnf, firewalld) on real apps, without a vendor account on my servers: RHEL's subscription, Insights and the remote management channel (`rhc`, `yggdrasil`) stay off them. RHEL practice happens on throwaway VMs
- Every base role is written for apt, ufw and AppArmor

- Alternatives:
  - All guests stay on Debian ([0025](0025-debian-guests-until-x86-64-v3.md)) (why not: the hardware allows EL on pod-3 now, and EL is what I want to run)
  - RHEL 10 on pod-3 (why not: it needs a subscription and the registration with Red Hat, and `rhc connect` opens a remote root channel through the Red Hat account)
  - Any EL 10 on every pod VM (why not: pod-1 and pod-2 sit on v2 CPUs, EL10 does not boot there)
  - EL9 (why not: full support ends 2027-05-31, and EL10 is possible on pod-3)
  - AlmaLinux 10 (why not: the same thing as Rocky, one rebuild is enough. The roles run on it too)
  - Rocky Linux 10 on pod-3 (chosen)
- Why: the apps with the most data and the CIFS mounts run on pod-3, so SELinux and firewalld get tested where it matters, and the other hosts stay as they are

## Decision

The setup:
- pod-3 runs Rocky Linux 10. pod-1, pod-2, ctl-1 and the LXCs stay Debian 13, the PVE nodes Debian ([0011](0011-proxmox-as-hypervisor.md)), the NetBird VM Rocky Linux 9 ([0051](0051-netbird-vm-on-rocky-linux-9.md)), edge NixOS ([0050](0050-nixos-for-edge.md))
- `guest_os` in `network.yml` says `rocky` for pod-3, `tofu/locals.tf` reads it as the VM's `image` and Homepage as its icon. The disk is imported from the Rocky 10 GenericCloud image, which tofu downloads to pve-3 (`rocky10_image_url`, checked against `rocky10_image_sha256`, both in `tofu/variables.tf`). `ignore_changes` on `import_from` keeps a newer image from touching existing VMs
- The roles `vm_base`, `podman_base`, `podman_app`, `chrony`, `rsyslog`, `cronie`, `aide`, `update`, `pbs` and the playbooks `vm-preparation.yml` and `login-banner.yml` load `vars/<os_family>.yml` for package and unit names into a private `_<role>_os` dict, the public dials in `defaults/` point at it. Tasks only branch where the behaviour differs. Nothing branches on the distribution except the CRB repo and the registration
- No registration: Rocky has no subscription, nothing needs `rhsm_*` vault keys. `roles/vm_base` keeps the RHEL registration (`redhat_subscription`, `rhc connect`) behind `vm_base_rhel_registration`, off. CRB comes from `dnf config-manager`, then EPEL 10
- sshd: the hardening is a drop-in `/etc/ssh/sshd_config.d/00-homelab.conf` on both families. First match wins, so it beats EL's `50-redhat.conf` (`X11Forwarding yes`)
- auditd: rules load with `augenrules --load` on both families, since auditd refuses a manual restart on EL. The rule also watches `sshd_config.d`
- Updates: `dnf-automatic` with `upgrade_type = security` and no reboot. `roles/update` runs `dnf upgrade` and lists services and reboots with `needs-restarting`. New configs are `*.rpmnew` and `*.rpmsave`
- Firewall: firewalld rich rules per port and source on pod-3 (`vm-preparation.yml`, `roles/podman_app`). Stale rules are dropped by port. ufw stays on Debian ([0026](0026-ufw-as-guest-firewall.md))
- SELinux stays enforcing, `roles/vm_base` asserts it. CIFS mounts carry `context=system_u:object_r:container_file_t:s0` (`podman_app_cifs_context`), the RELP port is labelled `syslogd_port_t` (`roles/rsyslog`). Local volumes keep their `:Z`
- node_exporter comes from EPEL
- The PBS client has no rpm upstream. It runs in a small container on pod-3: `proxmox-backup-client` from Proxmox's own Debian package on Debian trixie (`roles/pbs/files/Containerfile`), built on pod-3 by `roles/pbs` and started by a wrapper with the client's name, as root. `pbs-backup` is the same script as on Debian. The wrapper mounts the folders it pushes read-only, a restore mounts its target read-write, and `label=disable` keeps the app data's SELinux labels as they are. Nothing comes from the controller, so Semaphore can deploy it
- AIDE uses `/etc/aide.conf` with plain database paths and excludes the dnf, rpm, rhsm and SELinux churn (`aide_os_excludes`)

- Enforced by: the `getenforce` assert in `roles/vm_base`, `argument_specs` on the role variables, `guest_os` in `network.yml` for the image of pod-3

## Consequences

- Easier: SELinux and firewalld run on real apps and real CIFS mounts, with no subscription or vendor account, and AlmaLinux 10 as a drop-in rebuild
- Easier: the sshd hardening is one drop-in with one code path on both families
- Easier: a later EL host needs a `vars/RedHat.yml` entry per role, not new tasks

- Harder: x86-64-v3 pins pod-3 to pve-3, it cannot move to pve-1 or pve-2
- Harder: the client image is not updated by dnf. A newer client comes with `-e pbs_client_rebuild=true`, and it has to match the server's major version
- Harder: Rocky and EPEL 10 follow the RHEL minor releases, so they can lag right after a bump
- Harder: every new task has to work on two OS families and be read with `--check --diff` on both

- Accepted: AppArmor and ufw on the Debian hosts, SELinux and firewalld on pod-3
- Accepted: no SSH rate limit on pod-3, fail2ban's `sshd` jail covers brute force (a rich rule limit counts per rule, not per source)
- Accepted: stale firewalld rules are found by port, so a rule on a port the app no longer uses stays until removed by hand
- Accepted: no Red Hat support, Insights or remote management on pod-3
- Accepted: `update.yml` lists the services on old libraries on pod-3, it does not restart them

- Related: [0001](0001-tofu-and-cloud-init-for-vms.md) (images), [0009](0009-aide-with-manual-accept.md) (AIDE), [0011](0011-proxmox-as-hypervisor.md) (PVE on Debian), [0013](0013-pbs-file-level-backups.md) (PBS client), [0021](0021-podman-quadlets.md) (pod hosts), [0022](0022-central-logging-relp.md) (RELP), [0024](0024-ansible-run-os-updates.md) (OS updates), [0025](0025-debian-guests-until-x86-64-v3.md) (superseded), [0026](0026-ufw-as-guest-firewall.md) (firewall), [0050](0050-nixos-for-edge.md) (NixOS VMs)
