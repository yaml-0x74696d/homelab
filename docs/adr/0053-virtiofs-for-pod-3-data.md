# 53. virtiofs for pod-3's data instead of CIFS

Status: Accepted

Touches: role:pve_virtiofs, role:pod_virtiofs, host:pod-3

## Context

- pod-3's apps (Jellyfin, Paperless, Immich, and OpenCloud next) keep their bulk data on pve-3's disks. [0017](0017-smb-shares-to-docker-vms.md) mounted Samba shares from the storage LXC over CIFS
- pod-3 and the disks are on the same host now: pve-3 with the pool disk and the bay ([0044](0044-pool-on-one-disk-pbs-on-the-ssd.md), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md)), and the apps are pinned there
- OpenCloud (posix storage driver) keeps its spaces as plain folders with `user.oc.*` xattrs, creates every file `0600` and every folder `0700` as its own uid, and uses `rename` for uploads. Group sharing can't work on that (the mode caps the ACL mask), so Jellyfin, Paperless and anything else that touches its files has to act as the same uid on the disk
- CIFS can't carry those xattrs and modes properly, and a file changed over Samba raises no event for OpenCloud's watcher
- Nextcloud is retired (OpenCloud replaces it, its few files move by hand), so no app needs Samba's `force user` any more

- Alternatives:
  - Keep CIFS (why not: xattrs and the single-owner rule don't fit, and every app sits behind a second network hop on the same host)
  - NFS (why not: no xattrs of the `user.` kind with the needed semantics, same ownership problem)
  - One virtiofs export per share (why not: seven or more devices and virtiofsd processes, a limit of ten devices, and separate superblocks, so no shared inotify)
  - Export the disk roots (why not: Time Machine and the PBS datastores would be inside the VM)
  - Per-app uids with bindfs views in the guest (why not: a FUSE process per view, slower streams, SELinux labels on each, more parts to break)
  - Idmapped mounts on the host, one export per app uid (why not: each is its own superblock, no inotify between apps, untested with virtiofsd)
  - A shared group with setgid or ACLs (why not: OpenCloud's file modes rule it out)
  - virtiofs with a shared data uid (chosen)

## Decision

The exports:
- Two directory mappings on pve-3 made by tofu, `data` (the pool disk's `data/` folder) and `archive` (the bay dataset `bay/data`, `xattr=sa`). Each is a `virtiofs` device of pod-3 only, `cache=auto`, `expose_xattr` on, ACLs and `direct_io` off. pod-3 mounts them at `/srv/data` and `/srv/archive`
- Only these folders are exported. The PBS datastores, Time Machine and the Samba shares are not in them. The storage CT keeps the `samba` folder and the bay's Samba datasets, and sees `data/` read-only for the pool backup
- `roles/pve_virtiofs` installs `virtiofsd`, makes the folders and a marker file `.pool-ok` on the real disk, a stub folder on the root fs under each mount, and orders `pve-guests` after the bay's ZFS mounts. `roles/pod_virtiofs` mounts them in the guest
- bpg/proxmox moves to 0.124 ([tofu/README.md](../../tofu/README.md#5b-provider-0124-and-the-virtiofs-exports))

Ownership and the uid model:
- One shared data user, `ocdata`, host uid 102900 (the storage CT sees 2900). It owns what OpenCloud, Jellyfin and Paperless use. Each maps one container uid onto it with `UIDMap=+<uid>:@102900:1` (and `GIDMap=`) instead of keep-id, and its svc user gets one extra `/etc/subuid` and `/etc/subgid` line (`data_uid` in `apps.yml`, `roles/podman_app`)
- Immich keeps its own uid (2080, `svc-immich`) on `photos/`. The storage CT reads the photos for the backup through `other`
- Jellyfin gets its libraries read-only. Paperless gets its originals and the scans inbox, OpenCloud its own root

SELinux and the start gate:
- The guest mounts them with `context="system_u:object_r:container_file_t:s0"`, never `:z` or `:Z` on a volume from them, and AIDE leaves them out
- A unit that mounts a share waits for `findmnt -t virtiofs <mount>` and `test -e <mount>/.pool-ok` and retries with backoff. A disk missing at boot leaves the stub folder, the marker is missing, no app starts on an empty folder. After the disk is back pod-3 needs `qm stop` and `qm start`

Samba and the data:
- Samba keeps `homelab`, `timemachine` and `backups`. `media`, `documents`, `photos`, `nextcloud`, `iso` and `media-archive` are removed with their users, ctl-0's mounts of them go away, and OpenCloud over WebDAV replaces them. A share's `index` is pinned in `samba_shares` so the gids don't shift
- Paperless is used through its UI only. The scans inbox is the only OpenCloud space it uses, the originals stay outside OpenCloud
- `podman_app` keeps the `cifs:` code as the fallback

- Enforced by: argument specs and asserts in `roles/podman_app` (`pool` folders on a known disk, plain relative, outside `podman_apps_root`, `data_uid` known and with a `container_uid`), the marker file and `findmnt` gate in the unit, `pod_virtiofs` failing when a `pbs_archives` path lies on a share, [virtiofs-tests](../virtiofs-tests.md) before the cutover

## Consequences

- Easier: OpenCloud's xattrs, modes and renames work as on a local disk, apps on one mount see each other's changes through inotify, no credentials or SMB encryption on the host
- Easier: the pod VM no longer depends on the storage CT being up, and Samba's surface shrinks to three admin-only shares
- Harder: pod-3 has no live migration, no snapshots and no hibernate with virtiofs attached, and a device change needs a `qm stop` and `qm start`. Fine, it is pinned to pve-3
- Harder: a hung virtiofsd hangs the guest's mount until the VM is stopped, and the bay can't be exported or closed while pod-3 runs (an online `zpool replace` still works)
- Harder: the first plan of the provider upgrade needs reading, and a changed mount point layout recreates the storage CT ([tofu/README.md](../../tofu/README.md#5b-provider-0124-and-the-virtiofs-exports))

- Accepted: Jellyfin, Paperless and OpenCloud act as one uid on the data. Isolation between them is which folders each is given, not the uid ([security](../security.md))
- Accepted: the three apps share one inotify watch budget, it is a dial (`pod_virtiofs_inotify_watches`)
- Accepted: a write that lands on the host side raises no inotify event in the guest. Nothing writes there from the host in normal operation, Paperless polls (`paperless_consumer_polling`)
- Accepted: `cache=auto` (about one second for metadata) over `never`, unless the tests show stale listings
- Accepted: the media has no backup, as before ([0044](0044-pool-on-one-disk-pbs-on-the-ssd.md))

- Related: [0017](0017-smb-shares-to-docker-vms.md) (the CIFS design, superseded for pod-3's data, still the picture of Samba on the LAN), [0021](0021-podman-quadlets.md) (mount gate), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md), [0047](0047-pod-3-on-rocky-linux-10.md) (SELinux on pod-3)
