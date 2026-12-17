# 13. PBS file-level backups, VMs are cattle

Status: Accepted

Touches: role:pbs, service:pbs

## Context

- pod-1/2/3 can be rebuilt from OpenTofu + Ansible, and the app configs live in git
- The only state that can't be replaced: the app data volumes and the databases (plus the vault)
- The PBS datastore sits on its own SATA SSD, away from the pool disk and the guest disks ([0044](0044-pool-on-one-disk-pbs-on-the-ssd.md))
- VM images are only taken where a VM can't be rebuilt from code (HAOS), the pod VMs are rebuilt

- Alternatives:
  - PVE vzdump VM images for the pod VMs (why not: they are rebuilt from code, the images would mostly hold what git already has)
  - Borg/Restic to the pool (why not: backups on the same disks as the data)
  - Keep no backups (why not: databases can't be rebuilt)
- Why: built into Proxmox, deduplication, web UI

## Decision

The setup:
- `proxmox-backup-client` on every pod VM and in the storage CT (`roles/pbs`, `deploy-pbs.yml`), not vzdump. The storage CT pushes the pool shares except `media`. On pod-3 (Rocky) the client runs in a container, because Proxmox ships no rpm ([0047](0047-pod-3-on-rocky-linux-10.md))
- PBS runs as a host package on pve-3, with the datastore `homelab` at `pbs_datastore_path` on the SATA SSD. A local sync job copies it to a second datastore on the bay mirror ([0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md))
- The client logs in with the token `backup@pbs!client`, which has the `DatastoreBackup` role on `/datastore/homelab` only
- Retention is set in the PBS UI: garbage collection daily, keep 7 daily / 4 weekly / 3 monthly

When and how it runs:
- A timer starts it every evening at 20:00 (`pbs_on_calendar`)
- A random delay of up to 20 minutes keeps the hosts apart (`pbs_randomized_delay`)
- Each run: dump the databases, push, then wipe the staging folder
- It pushes these archives:
  - `dumps.pxar`: the database dumps (Postgres `pg_dump --clean --if-exists`, SQLite online `.backup`)
  - `podman-apps.pxar`: everything in `podman_apps_root`, except the live database files, caches and query logs

What each host backs up (`pbs_jobs` and `pbs_exclude` in `host_vars/pod-{1,2,3}.yml`):

| Host | Databases |
|---|---|
| pod-1 | Authentik (Postgres), Gitea, Vaultwarden (SQLite) |
| pod-2 | Grafana, Gatus, Actual Budget (SQLite) |
| pod-3 | Nextcloud, Immich, Paperless (Postgres), Jellyfin, linkding, Memos (SQLite) |

- Exception: HAOS gets a monthly vzdump ([0030](0030-haos-vm-on-pve-3.md)), the build VM a weekly one ([0068](0068-build-box-as-a-nixos-vm.md))
- Enforced by: the timer runs on its own, and a failed run or an empty dump sends an ntfy alert (`ERR` trap)

## Consequences

- Easier: small, deduplicated backups that restore straight into a rebuilt VM
- Easier: a new app with plain config files needs no backup change, `podman_apps_root` is backed up by default

- Harder: a new app with a database needs a `pbs_jobs` entry. Without it, the live database file only lands in `podman-apps.pxar` as a plain copy, which isn't crash-consistent
- Harder: a rebuild is `tofu apply` + Ansible + restore, more steps than restoring a VM image

- Accepted: `media` on the pool disk is not backed up. The other pool shares are, from the storage CT
- Accepted: the Prometheus TSDB is skipped. It's bulky, and losing old metrics is fine
- Accepted: one token for every host on purpose, so any pod can be restored anywhere. Any host with `/etc/pbs.env` can read every group, the pool shares from the storage CT included ([0044](0044-pool-on-one-disk-pbs-on-the-ssd.md))
- Accepted: the token can add backups and restore the backups it owns, but not prune or delete. pod-1/2/3 share it, so each can read the others' backups. Pruning and garbage collection are set by hand on the server

- Related: [0001](0001-tofu-and-cloud-init-for-vms.md) (rebuild from code), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md) (pool backup), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md) (second copy), [0005](0005-prevent-destroy-on-stateful-vms.md) (recovery path), [0019](0019-ntfy-single-alert-channel.md) (alerts), [0030](0030-haos-vm-on-pve-3.md) (HAOS vzdump), [0037](0037-actual-budget-on-pod-2.md) (Actual's sync log), [0038](0038-linkding-memos-excalidraw-on-pod-3.md) (linkding, Memos), [0047](0047-pod-3-on-rocky-linux-10.md) (the client on Rocky Linux), [0068](0068-build-box-as-a-nixos-vm.md) (build vm image), [0070](0070-cloudnativepg-for-postgres.md) (Postgres backups through Barman)
