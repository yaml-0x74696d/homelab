# Ansible layout

Where things are kept in `ansible/`, and which value is used when a variable is set in more than one place.

## Where does it go

| To change | File |
|---|---|
| an IP, a CIDR, a VMID | `group_vars/all/network.yml` |
| a port | `group_vars/all/ports.yml` |
| an app: host, port, image, who may reach it, its Homepage tile | `group_vars/all/apps.yml` |
| what one Podman container mounts or checks | `apps/<app>/<container>.container.j2` |
| an app's config files | `apps/<app>/config/` |
| a secret | `group_vars/all/vault.yml` (encrypted) |
| the domain, a MAC, a disk | `group_vars/all/private/private.yml` |
| how ansible logs in to a group | `group_vars/<group>.yml` |
| one host only | `host_vars/<host>.yml` |
| how a role behaves | `roles/<role>/defaults/main.yml` |

## Folders

```
ansible/
├── ansible.cfg          roles_path, collections_path, vault password file, ssh options
├── requirements.yml     the collections, one major each, installed into collections/ (gitignored)
├── .ansible-lint        lint rules
├── ansible-navigator.yml.example  settings for the navigator container, the real file is gitignored
├── inventory.yml        hosts and groups only: proxmox, pod_vms, podman_hosts (ctl-1), lxc_containers, nixos_vms (build), netbird_agent, netbird_server, appliances (never logged in to)
├── group_vars/all/      every shared variable, one topic per file
├── group_vars/<group>.yml  how a group is logged in to (user, become)
├── host_vars/<host>.yml what only one host has
├── playbooks/           what is run where: hosts are picked, roles are called
├── roles/<role>/        how something is installed
├── apps/<app>/          what an app is made of
└── aide/                accepted AIDE hashes, gitignored (a link into the synced private folder on the controller)
```

- Standard Ansible: the inventory, `group_vars/`, `host_vars/`, the role layout, role vars prefixed with the role name (`podman_app_*`, checked by ansible-lint)
- Specific to this repo: playbooks are kept in their own folder, so `group_vars/` is read as inventory group_vars; `apps/` and the `apps.yml` map aren't Ansible concepts

## A role

```
roles/podman_app/
├── defaults/main.yml    dials, the weakest level
├── tasks/main.yml       the steps (render.yml: another entry point)
├── templates/*.j2       Jinja templates
├── files/               static files copied as they are (scripts, so shellcheck sees them)
├── handlers/main.yml    restarts, only run on change
├── meta/                galaxy info, types of the inputs in argument_specs.yml
└── README.md            what is done, step by step, every variable
```

- Defaults point at group_vars (`mosquitto_port: "{{ mqtt_port }}"`): the value is kept in one place, the role stays reusable
- `vars/<os_family>.yml` only holds package and unit names that differ between Debian and RHEL, loaded with `include_vars` into a private `_<role>_os` dict. `defaults/` holds the public dial for each one and points at the dict, so an inventory var still wins. Everything someone may want to turn stays in `defaults/`

Every `README.md` has the same headings, in this order:

```
# <role>
- what it does, what it leaves to others (2-3 bullets)

## Runs on         hosts, the playbook, what has to be there first
## How it works    numbered steps, in task order
## <topic>         optional, one section per thing that needs more words
## Settings        generated table | Variable | Default | What |, between the settings markers
## Notes           gotchas, one line each
## Related         ADRs and the code outside the role
```

The Settings table is generated, don't edit it. It sits between `<!-- settings:start -->` and `<!-- settings:end -->` and comes from `meta/argument_specs.yml` (name, description) and `defaults/main.yml` (default). A role without argument_specs gets its rows from `defaults/main.yml`, the trailing comment (or the comment right above) is the description. Fix a row in those files, then run `python3 scripts/gen_role_settings.py` (the pre-commit hook does too). Vars that live in group_vars and not in the role go in a line of prose under the table.

Types and required inputs go in `meta/argument_specs.yml`, not in the README.

## Playbooks

Run from `ansible/`: `ansible-playbook playbooks/<file>`. File, Hosts and Roles are generated (`scripts/docgen`; Roles = `roles:` plus `include_role`/`import_role`, in run order), What and How are yours: edit those cells, a new playbook gets a row by itself. Per host and per app: [docs/generated/](generated/hosts/README.md).

<!-- gen:playbooks:start -->
| File | Hosts | Roles | What | How it's run |
|---|---|---|---|---|
| `site.yml` | the imported ones | - | `base.yml`, every app, authentik, iot, storage, `deploy-pbs.yml`, in order | by hand |
| `vm-preparation.yml` | `pod_vms`, `netbird_server` | `vm_base`, `podman_base`, `pod_virtiofs`, `aide` | `vm_base`, `podman_base`, `pod_virtiofs` (pod-3), ufw, AIDE | by hand, once per VM |
| `ctl-preparation.yml` | `podman_hosts` | `vm_base`, `podman_base`, `ctl_base`, `aide` | `vm_base`, `podman_base`, `ctl_base`, AIDE for ctl-1 | by hand, once |
| `base.yml` | `lxc_containers`, `proxmox`, `pod_vms`, `netbird_server`, `podman_hosts` | `cronie`, `journald`, `rsyslog`, `chrony`, `lxc_base` | cron, journald, rsyslog, chrony, LXC hardening (the PVE nodes get rsyslog only) | by hand, from `site.yml` |
| `deploy-app.yml` | `pod_vms`, `podman_hosts` | `podman_app` | one Podman app, `-e app=<name>` | by hand, `just deploy-app` |
| `deploy-authentik.yml` | `pod-1` | `podman_app` | Authentik with guards: no skipped release series, no downgrade | by hand, from `site.yml` |
| `deploy-build.yml` | `build` | `build` | the build VM (VM 198, NixOS): the admin's files, the work clone, Syncthing's folders with ctl-1, after the tofu apply, `deploy-pve-firewall.yml` and nixos-anywhere | by hand |
| `deploy-iot.yml` | `proxmox`, `iot` | `iot_node`, `lxc_base`, `iot_ap`, `mosquitto`, `mqtt_exporter`, `ota_server` | Wi-Fi card into the IoT LXC, broker, exporter, firmware server | by hand, from `site.yml` |
| `deploy-sandbox.yml` | `sandbox` | `sandbox` | docker + caddy on the sandbox vm for compose trials (ADR 0063) | by hand |
| `deploy-squid.yml` | `lxc_containers`, `pod_vms`, `squid` | `squid`, `squid_client` | egress proxy (CT 303) and its clients, after the tofu apply, `deploy-pve-firewall.yml` and `base.yml -l squid` | by hand |
| `deploy-storage.yml` | `storage`, `pve-3` | `pool`, `pve_virtiofs`, `samba` | pool disk and bay, the virtiofs exports for pod-3, Samba shares | by hand, from `site.yml` |
| `docs-hub.yml` | `localhost` | `docs_hub` | the docs hub (graph, docs, adrs) as a page on web.<domain>/hub/, built on the controller | by hand, or in `docs-publish.yml` |
| `docs-publish.yml` | `podman_hosts` | `gatus_push` | the docs out of the checkout: the hub on web.<domain>/hub/ and the Homelab space in docmost (`scripts/wiki_sync.py`) | Semaphore (daily) |
| `drift-check.yml` | `pod_vms`, `podman_hosts` | `podman_app`, `gatus_push` | nightly (semaphore): drift_check_apps in check mode. an app that a deploy would change fails the run, | by hand |
| `deploy-loki.yml` | `log` | `loki` | Loki and Alloy on the log LXC | by hand, from `site.yml` |
| `deploy-pbs.yml` | `pbs_clients` | `pbs` | PBS backup client and timer | by hand, from `site.yml` |
| `deploy-pve-firewall.yml` | `proxmox` | `pve_firewall` | Proxmox firewall files | by hand |
| `deploy-pve-grub.yml` | `proxmox` | `pve_grub` | GRUB superuser password and kernel cmdline extras, not in `site.yml` | by hand |
| `deploy-pve-thinpool.yml` | `proxmox` | `pve_thinpool` | thin pool metrics for node-exporter | by hand |
| `deploy-pve-fail2ban.yml` | `proxmox` | `pve_fail2ban` | fail2ban sshd jail | by hand |
| `deploy-pve-apparmor.yml` | `proxmox` | `pve_apparmor` | local apparmor rules (chronyd) | by hand |
| `deploy-pve-zfs.yml` | `proxmox` | `pve_zfs` | ARC cap and zpool metrics for node-exporter | by hand |
| `deploy-login-notify.yml` | `proxmox`, `netbird_server` | `login_notify` | ntfy alert on SSH and PVE web logins | by hand |
| `deploy-netbird-agent.yml` | `netbird_agent` | `netbird_agent` | NetBird peer on the LAN routing host, the overlay log + peer block table, the network map watcher | by hand |
| `deploy-netbird-audit.yml` | `ctl-1` | `netbird_audit` | forward every netbird audit event from ctl-1, with tamper and heartbeat lines | by hand |
| `deploy-netbird.yml` | `netbird_server` | `podman_base`, `podman_app`, `netbird_server`, `crowdsec` | the NetBird VM: Podman, the NetBird containers, nginx + certs, CrowdSec | by hand |
| `journald.yml` | `proxmox` | - | journal size cap | by hand |
| `login-banner.yml` | all but `appliances`, `sandboxes`, `nixos_vms` | `login_banner` | fastfetch login banner | by hand |
| `netbird-evidence-preflight.yml` | `log` | - | check the semaphore runner and evidence volume before capturing netbird state | Semaphore |
| `netbird-evidence.yml` | `log` | - | export the loki window, keep one ram snapshot per incident on the vm's node | Semaphore |
| `netbird-idp-files.yml` | `netbird` | - | the two input files of netbird-idp-migrate (cutover step 6), written on the controller from the vault, nothing in shell history. | by hand |
| `netbird-isolate.yml` | `proxmox` | `pve_firewall` | isolate the netbird vm, or undo (`netbird_isolated`) | Semaphore |
| `netbird-peer-block.yml` | `netbird_agent` | `netbird_agent` | block one peer or cut all routing at the routing peer, or undo | Semaphore |
| `nixos-secrets.yml` | `localhost` | - | edge's `/var/lib/secrets` from the vault, for `nixos-anywhere --extra-files` (bootstrap step 4) | by hand |
| `push-keys.yml` | all but `appliances`, `sandboxes`, `nixos_vms` | - | admin and Semaphore keys into `authorized_keys` | by hand |
| `aide.yml` | `lxc_containers`, `proxmox`, `pod_vms`, `netbird_server`, `podman_hosts` | `reach`, `aide`, `gatus_push` | AIDE install, baseline, daily check, hash verify | by hand, Semaphore (daily) |
| `aide-accept.yml` | `lxc_containers`, `proxmox`, `pod_vms`, `netbird_server`, `podman_hosts` | `aide`, `aide` | review and accept changes, one host at a time | by hand, Semaphore with `aide_accept=yes` |
| `aide-auto-accept.yml` | `lxc_containers`, `proxmox`, `pod_vms`, `netbird_server`, `podman_hosts` | `reach`, `aide_auto_accept`, `gatus_push` | accepts the AIDE changes that package upgrades explain and that verify clean, the rest waits | Semaphore (daily) |
| `update.yml` | `lxc_containers`, `proxmox`, `pod_vms`, `netbird_server`, `podman_hosts` | `reach`, `update`, `gatus_push` | OS updates one host at a time, no reboot, summary | Semaphore (weekly), by hand |
| `reboot.yml` | `lxc_containers`, `proxmox`, `pod_vms` | `reach`, `node_reboot` | reboots the hosts that need one: LXCs and pod VMs, then the PVE nodes, one at a time, stops at the first failure | Semaphore (no schedule), by hand |
| `postgres-major.yml` | `pod_vms`, `podman_hosts` | `postgres_major` | one app's Postgres to a higher major: dump, swap the data dir, import, `-e app=<name>` | by hand |
| `repo-pull.yml` | `podman_hosts` | `gatus_push` | pulls Semaphore's checkout on ctl-1 | Semaphore (daily) |
| `app-versions.yml` | `pod_vms`, `podman_hosts` | `app_versions` | running and newest version of every app image, page on `web.<domain>/versions/` | Semaphore (daily), by hand |
| `apps-converge.yml` | `pod_vms`, `podman_hosts` | `gatus_push` | daily (semaphore, after repo-pull): deploys gatus, prometheus, grafana, homepage and nginx from main, one `deploy-app.yml` import each, so a merge goes live by itself and a hand change gets put back | Semaphore (daily) |
| `render-podman.yml` | `pod_vms`, `netbird_server`, `podman_hosts` | `podman_app` | renders every app with example values, touches no host | `just render` |
| `ci-validate-apps.yml` | `localhost` | - | `apps.yml` against the `podman_app` argument spec | pre-commit hook `apps-schema` |
<!-- gen:playbooks:end -->

## group_vars/all

| File | What |
|---|---|
| `connection.yml` | login user and Python for every host, the groups override it |
| `network.yml` | IPs, CIDRs, bridges, VMIDs, the IoT node and its WiFi card |
| `ports.yml` | every port, once |
| `apps.yml` | the apps map. Pure data without Jinja, read by edge and CI with yq. Gatus checks and Homepage tiles are generated from it |
| `app_settings.yml` | around the apps: `podman_apps_root`, `app_sources`, ntfy, Gatus, Homepage, Semaphore, MQTT, the PBS staging dir |
| `hosts.yml` | SSH, journald size, the admin key, the login banner |
| `schedules.yml` | every timer: edge upgrade + reboot windows, the NetBird VM reboot window, AIDE, PBS, Podman auto-update, the Gatus heartbeat windows, also read by nixos |
| `base.yml` | time and logging, also read by nixos |
| `squid.yml` | egress proxy policy: domain sets, clients with their lock flag, tunnel sets and proxy env, the probe host |
| `storage.yml` | pool paths, Samba shares, the virtiofs exports and the shared data uid |
| `vault.yml` | secrets, encrypted, not in git. `vault.yml.example` has the keys |
| `private/private.yml` | the domain, MACs, disks. Not secret, not public, not in git. `private.yml.example` |

- Each value is set in one place and referenced everywhere else. The same files are read by tofu and nixos ([ADR 0007](adr/0007-group-vars-single-source-of-truth.md))
- A value needed by one role only is kept in that role's defaults

## Which value is used

Weak to strong, the higher number wins. Where each level is used in this repo is noted on the right:

| # | Source | |
|---|---|---|
| 1 | command-line values that aren't vars (`-u`, `-i`) | |
| 2 | role `defaults/` | every role dial |
| 3 | group vars in the inventory file | |
| 4 | inventory `group_vars/all` | `group_vars/all/` |
| 5 | playbook `group_vars/all` | |
| 6 | inventory `group_vars/<group>` | `group_vars/<group>.yml` |
| 7 | playbook `group_vars/<group>` | |
| 8 | host vars in the inventory file | `ansible_host` |
| 9 | inventory `host_vars/<host>` | `host_vars/` |
| 10 | playbook `host_vars/<host>` | |
| 11 | facts, cached `set_fact` | |
| 12 | play `vars:` | e.g. `deploy-iot.yml` |
| 13 | play `vars_prompt:` | |
| 14 | play `vars_files:` | |
| 15 | role `vars/` | |
| 16 | block `vars:` | |
| 17 | task `vars:` | |
| 18 | `include_vars` | |
| 19 | `set_fact`, `register` | |
| 20 | role params (`roles:`, `include_role` `vars:`) | `deploy-app.yml` |
| 21 | include params | |
| 22 | extra vars `-e`, always | `-e app=gatus` |

- A child group beats its parent. Groups on the same level are merged alphabetically, unless `ansible_group_priority` is set
- `"{{ … }}"` is resolved when it's used, not when it's set. That's why a role default can point at a group var

## Keywords lose to variables

For connection settings (`become`, `user`, `connection`) the play keyword is overridden by the variable:

```
ansible.cfg < command line < keyword (become: false) < variable (ansible_become: true)
```

`ansible_become: true` is set for `pod_vms` and `podman_hosts` (`group_vars/<group>.yml`), so `become: false` on a play has no effect there. `ansible_become: false` in the play's `vars:` is needed instead.

## Conventions

For new and changed code:

- A config file that has a checker gets `validate:` on its `template`/`copy`, so a broken file never lands (`sshd -t -f %s`, `rsyslogd -N1 -f %s`, `chronyd -p -f %s`, `dnsmasq --test -C %s`, `testparm -s %s`). Without one, a check task right after
- Scripts go into a role's `files/`, not inline `content: |` in a playbook. Values they need come from a small file next to them (`/etc/default/<name>`)
- Playbooks stay thin: hosts and order. Anything with more than a couple of tasks becomes a role with a README
- A role with structured inputs (lists of dicts, entry points called from elsewhere) gets `meta/argument_specs.yml`
- Login variables per group go in `group_vars/<group>.yml`, the inventory only lists hosts
- A task or file that holds a secret gets `no_log: true` and `diff: false`. Never run `--diff` on one: it prints the old and new content, secrets included, into the terminal, CI logs and Semaphore's run history. If a value was printed anyway: change it in `vault.yml`, deploy the app again, and change it in the app itself where it holds a copy (database users, OIDC clients)
