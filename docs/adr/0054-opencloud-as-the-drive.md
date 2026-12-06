# 54. OpenCloud as the drive

Status: Accepted

Touches: app:opencloud

## Context

- Nextcloud is retired with the move to virtiofs ([0053](0053-virtiofs-for-pod-3-data.md)). The household wants a drive-like web UI for shared and personal files, and ctl-0 wants the same files as folders
- The files should stay plain folders on pve-3's disks, readable by Jellyfin and Paperless, and the PBS client in the storage CT should read them as they are
- Logins go through Authentik ([0014](0014-authentik-as-idp.md)). Only the web client is used, phones upload photos to Immich and ctl-0 uses WebDAV

- Alternatives:
  - Nextcloud (why not: a PHP stack with its own database and cron, its files sit behind the app's own layout and ownership, and it was the app that needed Samba's `force user`)
  - FileBrowser Quantum (why not: a file browser over a folder, no spaces, shares or roles of the kind needed, less to build on)
  - SFTPGo (why not: a transfer server first, its web client is basic and it has no space or sharing model)
  - copyparty (why not: a fast file server for one user's folders, no real user and role model)
  - Seafile (why not: stores files in its own block format, so Jellyfin, Paperless and the backup can't read them as folders)
  - Filestash (why not: a front end for other backends, it has no storage or sharing of its own)
  - OpenCloud (chosen)

## Decision

- OpenCloud runs on pod-3 as one rootless Podman app, `docker.io/opencloudeu/opencloud-rolling` pinned to `9.2.0`, `auto_update: false`, bumped by hand. A restart rescans the whole tree, so it never updates itself. The rolling track is the one with the current fixes, the production track is about every six months
- It uses the posix storage driver: spaces are folders with `user.oc.*` attributes. The storage root is the pool's `data/opencloud` over virtiofs. Collaborative mode (`STORAGE_USERS_POSIX_WATCH_FS`) lets Jellyfin and Paperless write into spaces. The path template is `spaces/<lowercase name>`
- It runs as the shared data user `ocdata` (container uid 1000 mapped onto host uid 102900, [0053](0053-virtiofs-for-pod-3-data.md)). Its files are `0600` and its folders `0700` under that uid, so Jellyfin, Paperless and the backup act as the same uid. Its own state (idm, NATS, search, thumbnails, config) is on pod-3's disk
- Archive and ISO have their space roots on the bay (bound over `spaces/archive` and `spaces/iso`), because an upload renames inside the space root and can't cross a filesystem. Media and Scans are on the pool. The folders are made by OpenCloud (it can't create a space over an existing folder): the spaces are created in the UI, the unit's bay binds are off for that first run, then the data is moved in with the app stopped ([new-hardware](../new-hardware.md#phase-c2-pod-3s-data-virtiofs))
- Login is Authentik only, a public OIDC client `web` with PKCE, the built-in IdP off, users autoprovisioned into the built-in idm on first login. Roles come from a `roles` claim of an Authentik scope mapping (groups to `opencloudAdmin`, `opencloudSpaceAdmin`, `opencloudUser`), no default role. The Authentik side is by hand like the other providers ([apps.md](../apps.md#opencloud))
- Files are served at `drive.<domain>`, `cloud.` goes with Nextcloud. ctl-0 mounts the spaces over WebDAV with rclone and an app token
- Backups: the space data is the storage CT's `opencloud` archive in the pool backup, the Media space's content left out, the bay not backed up. The local state is in pod-3's PBS job without NATS, the search index and the thumbnails (a scan rebuilds them), idm and the secrets stay in
- Enforced by: `scripts/check_wiring.py` (uid, port, route, tile), the argument specs of `podman_app`, the mount gate, [virtiofs-tests](../virtiofs-tests.md) 6b and 14

## Consequences

- Easier: one app for web, sharing and WebDAV, files stay readable folders, Nextcloud's database and PHP are gone
- Easier: Gatus, Homepage and the edge route come from the `apps.yml` entry
- Harder: collaborative mode is "use with caution" upstream and only stated for local filesystems, virtiofs is the case being tested. A write behind OpenCloud's back (host side) raises no event, so nothing writes there by hand
- Harder: a restart or a restore means a scan, hours with the media and disks spinning
- Harder: the bay spaces are a nested bind that upstream doesn't describe. If it misbehaves the bay stays out of OpenCloud and is used by Samba and Jellyfin only
- Accepted: idm is backed up as a live file copy, not a dump. Losing it means new user ids, which the spaces' grants don't know
- Accepted: the rolling track has more churn than the production one, each bump is read and done by hand
- Accepted: the web client only, no desktop or mobile sync

- Related: [0014](0014-authentik-as-idp.md), [0013](0013-pbs-file-level-backups.md), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md), [0053](0053-virtiofs-for-pod-3-data.md)
