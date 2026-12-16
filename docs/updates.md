# Updates

What updates itself, what waits for a run, and how the pinned parts move. Times live in `group_vars/all/schedules.yml`.

## What runs on its own

| What | When | How | Reports |
|---|---|---|---|
| App images on a floating tag (`latest`, `stable`, ...) and the databases and caches on the tag of their major (`16-alpine`, `8-alpine`) | Sun 13:00 | `podman auto-update` per svc user, rolls back when the new container fails its health check ([ADR 0021](adr/0021-podman-quadlets.md)) | ntfy: updated, rolled back, failed |
| Security updates, pod VMs, the NetBird VM, ctl-1 and LXCs | daily | unattended-upgrades (`dnf-automatic` on pod-3 and the NetBird VM), security origins only, no reboot ([ADR 0024](adr/0024-ansible-run-os-updates.md)) | |
| AIDE changes that packages explain | daily 17:00, Semaphore | `aide-auto-accept.yml` accepts a host only if every changed path belongs to a package upgraded since the last accept and verifies clean, or is a file a listed package script writes (initramfs, `ld.so.cache`). The number of paths doesn't matter, a kernel update passes ([ADR 0042](adr/0042-aide-auto-accept-after-package-upgrades.md)) | ntfy: counts. A host that waits is listed in the run output |
| edge (NixOS) | 04:00 | `system.autoUpgrade`, reboots only inside its window | |
| NetBird VM reboot | 03:00 to 04:00 | `netbird-reboot.timer` reboots when `needs-restarting -r` asks for it, only inside the window | |
| Home Assistant OS | in HA | HA's own updates, Ansible never logs in | HA |

## Debian and Rocky hosts: `update.yml`

All apt hosts, pod-3 and the NetBird VM (dnf) in one run: the LXCs, then the pod VMs, ctl-1 and the NetBird VM, then the PVE nodes, one host at a time. Semaphore runs it on its schedule, by hand:

```bash
ansible-playbook playbooks/update.yml
```

- Debian: `dist-upgrade`, then `needrestart` restarts what runs on old libraries. pod-3: `dnf upgrade`, then `needs-restarting` lists the services on old libraries and says if a reboot is due, nothing is restarted. Nothing reboots
- New package configs are `*.dpkg-dist`, `*.dpkg-new`, `*.ucf-dist` on Debian and `*.rpmnew`, `*.rpmsave` on pod-3
- apt on the IoT gateway and the log LXC goes through the squid LXC (`/etc/apt/apt.conf.d/80squid`), which is first in the LXC order. With squid down their apt fails (the run stops and alerts), the build VM's autoUpgrade and nix fetches too; pod VMs, the other LXCs and the nodes aren't affected. The ntfy scripts retry for about two minutes, then drop the alert. Bring squid back first, then re-run
- AIDE is checked before and re-baselined after, so an update needs no accept, unless the host was dirty before
- The summary at the end (terminal + ntfy) is the to-do list. How to read it: [`roles/update/README.md`](../ansible/roles/update/README.md#reading-the-summary)

## Reboots: `reboot.yml`

When the summary says `REBOOT due`, run it (Semaphore template without a schedule, or by hand):

```bash
ansible-playbook playbooks/reboot.yml
```

- Only hosts that need one: `/var/run/reboot-required`, a newer kernel or microcode (`needs-restarting -r` on EL). `--check` lists them
- The LXCs and pod VMs first, one at a time, each until ssh, systemd and (pod VMs) every app's health check are back. Then the PVE nodes, one at a time: quorum before, PVE stops its guests and starts the `onboot` ones again, the next node waits for quorum and for its guests to run
- The first failure stops the run and pushes an alert. How it works: [`roles/node_reboot/README.md`](../ansible/roles/node_reboot/README.md)
- ctl-1 isn't in it, it runs Semaphore: `ssh -t ctl-1 sudo reboot` from the controller
- pod-1 takes SSO down for a minute, pod-2 the VPN routing and DNS for VPN clients. pve-1 carries edge (LAN DNS + every route), pod-1 (SSO) and the IoT gateway

By hand, when the playbook can't be used:
- A pod VM: `ssh -t pod-N sudo reboot`. Its apps start again on their own (`WantedBy=default.target`, linger)
- A PVE node: shut its guests down first, then reboot the node, then start what didn't come back. Quorum has to be back before the next node
- Never two nodes at once, the cluster needs quorum

## Pinned images

Auto-update only refreshes the tag an app pins. Databases and caches update inside their major, and the app restarts with them. Immich's Postgres is the exception (`auto_update: false`). The versions page (`web.<domain>/versions/`, `roles/app_versions`) says when a newer one exists, the bump is a change in `group_vars/all/apps.yml` plus a deploy:

```bash
just deploy-app <app>
```

- **OpenCloud** is the one app on a rolling image that is pinned (`9.2.0`, `auto_update: false`): a restart rescans the whole tree, so it doesn't update itself. Read the release notes, change the tag, `just deploy-app opencloud`, about every three weeks to six months as wanted

Images that need more than a tag change:
- **Postgres major** (`16-alpine` → `17-alpine`): the data dir doesn't open on a new major, so the data goes through a dump. Authentik and Paperless:
  1. Raise the db tag in `group_vars/all/apps.yml`, commit it, don't deploy
  2. `ansible-playbook playbooks/postgres-major.yml -e app=<app>` (`--check` first shows the plan)
  - It dumps the running old db with the app stopped, moves the data dir aside, deploys the new tag, imports, starts the app and asks its route. Downtime is the dump plus the import
  - The old data dir and the dump are kept. The run prints the `rm -rf` for them, do it after a few days
  - A fresh PBS dump first is still a good idea: `ssh -t pod-N sudo systemctl start pbs-backup.service`
  - Majors from 18 on are refused until the db template follows the new PGDATA path. [`roles/postgres_major`](../ansible/roles/postgres_major/README.md)
- **Authentik**: one release series at a time, never down. Raise the tag on `authentik` and `authentik-worker` in `apps.yml`, add the new series to `authentik_series` in `app_settings.yml`, then `just deploy authentik`. The wrapper refuses skipped series, downgrades and a nearly full thin pool, and waits for ready through edge ([ADR 0014](adr/0014-authentik-as-idp.md))
- **Immich's Postgres** (vectorchord build): follow the Immich release notes, never plain Postgres
- **Gotenberg** `8`, **Redis** `8-alpine`, **Valkey** `8-alpine` / `9`: a major bump is a tag change, check the release notes first

## edge by hand

```bash
nixos/update.sh edge
```

- Bumps the flake inputs, builds locally (catches option renames before anything is live), switches, lists failed units
- If the switch over SSH hangs: [troubleshooting](troubleshooting.md#nixos-vm-edge)
- After a switch: `nixos/aide-accept.sh <host>`, Syncthing carries the hash to ctl-1 ([troubleshooting, AIDE](troubleshooting.md#aide))
- Rollback: boot the previous generation, or `switch-to-configuration` of an older system profile

## Proxmox

- Package updates come with `update.yml` (the `proxmox` play checks quorum before and after)
- A major PVE release: one node at a time, after the official upgrade checker (`pve<N>to<N+1> --full`) is clean. Guests of that node off or moved first

## The next Debian release

- Debian 13 gets security updates until mid-2028. The Debian guests move before that
- The Debian pod VMs: in place (`dist-upgrade` to the new release, one VM at a time), or rebuilt from OpenTofu with a new image and the data restored. A rebuild needs a restore rehearsal first ([restore-rehearsal.md](restore-rehearsal.md))
- The LXCs: a new template (`lxc_template` in `tofu/variables.tf`), rebuilt, `base.yml` again
- The PVE nodes follow Proxmox's release, not Debian's
- pod-3 runs Rocky Linux 10: a minor release comes with `dnf-automatic` and `update.yml`, the PBS client image is rebuilt by hand (`-e pbs_client_rebuild=true`) ([bootstrap.md](bootstrap.md#10-pod-3-on-rocky-linux-10))

## After any update

- AIDE: `update.yml` accepts by itself, `aide-auto-accept.yml` what unattended-upgrades changed. Anything else (an edge switch, a manual package, a deploy that changed files) needs `aide-accept.yml -l <host>` or `nixos/aide-accept.sh <host>`
- Look at Gatus (every route and host) and Homepage once
