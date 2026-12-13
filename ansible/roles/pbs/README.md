# pbs

- Proxmox Backup client: dumps the databases first (where a host has any), then pushes its folders as archives
- Only data: the VMs are rebuilt from OpenTofu + Ansible and the configs live in git. Only the volumes and databases can't be replaced
- Uses the file-level `proxmox-backup-client`, not vzdump VM images

## Runs on

- the `pbs_clients` group: pod_vms, the NetBird VM and the storage CT (`playbooks/deploy-pbs.yml`, Gatus expects a heartbeat from each). The storage CT pushes the pool shares, see [ADR 0044](../../../docs/adr/0044-pool-on-one-disk-pbs-on-the-ssd.md)
- Target: PBS as a host package on pve-3, datastore `homelab` on the SATA SSD (`pbs_datastore_path`, ext4 on LUKS at `/mnt/ssd`)

## How it works

- Debian, with `pbs_install_client`: adds the `pbs-client` apt repo (deb822, Proxmox release key) and installs `proxmox-backup-client` and `sqlite3`
- EL: upstream ships no rpm, so the client runs from Proxmox's Debian package in a container. The role installs `podman` and `sqlite`, puts `files/Containerfile` into `pbs_client_build_dir` and builds `pbs_client_image` on the host (Debian trixie slim, Proxmox's `pbs-client` repo and key). A wrapper at `pbs_client_wrapper` has the client's name, so `pbs-backup` calls it like on Debian. Nothing comes from the controller, Semaphore can deploy it. The image is not touched by dnf: `-e pbs_client_rebuild=true` rebuilds it without the layer cache to pick up a newer client
- `/etc/pbs.env` (mode `0600`) holds the repository, the token secret and the server fingerprint
- Checks that each Podman postgres job names a Podman app (`app`), whose svc user it dumps as
- Installs `/usr/local/sbin/pbs-backup`, `pbs-backup.service` and a `.timer`
- Each run:
  1. Takes a lock
  2. Creates a fresh staging folder
  3. Dumps every database in `pbs_jobs`
  4. Pushes to PBS
  5. Wipes the staging folder
  6. Pushes a heartbeat to Gatus (after `backup ok`)
- The push sends these archives under the backup ID `pbs_id` (the hostname unless set):
  - `dumps.pxar`: the staging folder with the dumps, only when `pbs_jobs` isn't empty
  - one `<name>.pxar` per `pbs_archives` entry, a missing folder is skipped. The default is `podman-apps.pxar`: `podman_apps_root`, without the live database files, because the dumps replace them
- `--change-detection-mode` comes from `pbs_change_detection_mode`

## Dump types

| Type | How |
|---|---|
| `postgres` | `pg_dump --clean --if-exists` inside the container, user and database from the container's own env: `podman exec` as `svc-<app>` through `runuser` with its `XDG_RUNTIME_DIR` |
| `sqlite` | Online `.backup`, which is safe while the app is writing (unlike `cp`). A missing file is skipped, not an error |

- Every dump is checked to be non-empty, or the run fails

## Per host (`host_vars/`)

| Host | Databases | Left out |
|---|---|---|
| pod-1 | Authentik (Postgres), Gitea, Vaultwarden (SQLite) | nothing |
| pod-2 | Grafana, Gatus, Actual Budget (SQLite) | Prometheus TSDB (bulky, old metrics aren't worth keeping) |
| pod-3 | Immich, Paperless, Docmost, Donetick (Postgres), Jellyfin, Linkding, Memos (SQLite); OpenCloud's idm and secrets as files | Jellyfin cache and transcodes, OpenCloud's NATS, search and thumbnails, and the virtiofs shares (`pod_virtiofs` fails the run if an archive path lies on one) |
| netbird (VM 250, Rocky) | the store: `store.db`, `events.db`, `idp.db` (SQLite) | – |
| storage (CT 300) | none, pushes `paperless`, `homelab`, `photos` and `opencloud` from the pool disk as `pool` (`data/` is mounted read-only in the CT) | the Media space's files (`pbs_exclude`), and the bay |

- The pod hosts don't back up the shares (virtiofs, or CIFS as the fallback). The storage CT does that for the pool disk
- The storage CT runs the client in `metadata` mode: only changed files are read again, so the nightly run stays short on a big, mostly static tree

## Safety

- `flock` on `/run/pbs-backup.lock`, so two runs never overlap
- `umask 077` and a staging folder with mode `0700`, because the dumps hold vault and SSO secrets
- The staging folder must be under `/var/backups/`, or the script refuses before it runs `rm -rf`
- An `EXIT` trap wipes the staging folder even when the run fails
- An `ERR` trap sends "backup failed" with the failing line to ntfy
- The heartbeat is a `POST` to Gatus' backend port on pod-2, the token comes from `/etc/pbs.env`, not from the command line. A failed push is only logged, the backup stays ok. Gatus alerts when it stays away longer than `heartbeat_daily`
- `TimeoutStartSec` (`pbs_timeout`) stops a stuck push (e.g. pve-3 only half up), so it can't hold the lock forever
- The token `backup@pbs!client` has the `DatastoreBackup` role on `/datastore/homelab` only. It can add backups and restore the groups it owns. The three hosts share it, so each can restore all three. It can't delete or prune

## Server side (by hand, not in this role)

- Pruning and garbage collection are set in the PBS UI: GC daily, keep 7 daily / 4 weekly / 3 monthly
- The second datastore, the sync job to it and the weekly verify job: [bootstrap](../../../docs/bootstrap.md)
- With privilege separation, the user and the token both need the ACL. The token only gets what both have

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pbs_on_calendar` | `pbs_backup_time` | systemd OnCalendar of the backup timer, `*-*-* 20:00:00` (schedules.yml) |
| `pbs_randomized_delay` | `pbs_backup_delay` | Random delay, `20m`, so the three hosts don't start at once |
| `pbs_datastore` | `homelab` | Datastore on the PBS |
| `pbs_token_id` | `backup@pbs!client` | API token, backup-only |
| `pbs_repository` | see `defaults/main.yml` | Repository string, token@pve-3:port:datastore, built from the values above |
| `pbs_id` | `inventory_hostname` | Backup group id, one per host (the hostname) |
| `pbs_ntfy_url` | `ntfy_url \| default('')` | ntfy topic for failures, empty = off |
| `pbs_ntfy_token` | `ntfy_token \| default('')` | ntfy token |
| `pbs_heartbeat_url` | `gatus_push_url` | Gatus' backend url, its port on pod-2, the heartbeat is pushed there |
| `pbs_heartbeat_path` | `gatus_push_path` | Push path with {key} for the endpoint key |
| `pbs_heartbeat_key` | `{{ gatus_push_group }}_backup-{{ inventory_hostname }}` | Key of the host's external endpoint in gatus (group_name) |
| `pbs_heartbeat_token` | `gatus_push_token \| default('')` | Gatus push token (vault), empty = no heartbeat |
| `pbs_heartbeat_timeout` | `gatus_push_timeout` | Seconds the heartbeat push may take |
| `pbs_archives` | `[{name: podman-apps, path: '{{ podman_apps_root }}'}]` | Folders pushed as archives, a missing folder is skipped |
| `pbs_install_client` | `true` | Add the pbs-client repo and install the client, false where it is already there |
| `pbs_change_detection_mode` | `legacy` | How the client finds changed files |
| `pbs_timeout` | `1h` | A wedged push is killed after this. The storage CT sets 12h, its first run reads the whole pool |
| `pbs_jobs` | `[]` | Databases to dump before the push, set in host_vars: `{name, type: postgres\|sqlite, container?, path?, data_dir?, app?}`. sqlite `path` is under `podman_apps_root`, postgres needs `app` and runs `podman exec` as `svc-<app>` |
| `pbs_client_packages` | see `defaults/main.yml` | Client package + sqlite (vars/\<os_family>.yml). On EL podman + sqlite, the client is in a container |
| `pbs_client_image` | `localhost/pbs-client:latest` | EL only, name of the locally built client image |
| `pbs_client_base_image` | `docker.io/library/debian:trixie-slim` | EL only, the Debian base the client image is built on |
| `pbs_client_build_dir` | `/usr/local/share/pbs-client` | EL only, where the Containerfile is put and built |
| `pbs_client_wrapper` | `/usr/local/bin/proxmox-backup-client` | EL only, the script with the client's name that runs the container |
| `pbs_client_rebuild` | `false` | EL only, rebuild the image without the layer cache (a newer client package) |
| `pbs_exclude` | `[]` | Extra excludes for every archive, anchored at its root, set in host_vars |
<!-- settings:end -->

Also from the vault: `pbs_token_secret`, `pbs_fingerprint`, the token secret and the server fingerprint. From group_vars, shared with other roles: `pbs_staging_dir`, `ntfy_timeout`, `podman_apps_root`, `podman_svc_prefix` (also used by `roles/podman_app`).

## The client container on EL

- The wrapper is `podman run --rm --network host --security-opt label=disable --env-file /etc/pbs.env`, as root
- `backup`: the staging folder and every `pbs_archives` path are mounted read-only at the same path, so `pbs-backup` passes the host paths as they are
- `restore`: the target (last argument) is created and mounted read-write. Files come back as root with their numeric owners, without SELinux labels (the first start of the app relabels them)
- `label=disable` instead of `:z`: a relabel would change the labels of the app data for every other container. The container only reads, or writes the restore target
- A restore by hand, the same as `pbc` in [bootstrap](../../../docs/bootstrap.md#7-restore-the-data): `sudo /usr/local/bin/proxmox-backup-client restore host/pod-3/<time> podman-apps.pxar /var/tmp/restore/podman-apps`
- Only the client is in the container. The dumps (`podman exec` as the svc users, `sqlite3`) run on the host

## Notes

- The release key is downloaded from `enterprise.proxmox.com`, because the CDN serves a certificate for the wrong host (it's the same key)
- In the storage CT the same role runs unchanged: the CT is Debian with a root user, `/run` and `/var/backups`. It reads the shares as the CT's root, so every owner is readable
- The client talks to pve-3's IP with the fingerprint directly. Traefik only sits in front of the web UI

## Related

- [ADR 0013: PBS file-level backups, VMs are cattle](../../../docs/adr/0013-pbs-file-level-backups.md)
- [ADR 0005: prevent_destroy on stateful VMs](../../../docs/adr/0005-prevent-destroy-on-stateful-vms.md)
- `aide` excludes the staging folder, `login_notify` / `aide` use the same ntfy target
