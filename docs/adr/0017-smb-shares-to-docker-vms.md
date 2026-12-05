# 17. SMB from the storage LXC to the pod VMs

Status: Superseded by [0053](0053-virtiofs-for-pod-3-data.md)

Touches: role:samba, service:samba, role:podman_app

## Context

- The bulk data (media, Nextcloud files, documents, photos) lives on pve-3: the pool disk and the bay mirror ([0044](0044-pool-on-one-disk-pbs-on-the-ssd.md), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md))
- The apps run on the pod VMs, mostly pod-3
- The pool already had Samba shares and scoped users for the LAN (Time Machine, ISO images, admin access)
- Databases must not live on a network share ([0005](0005-prevent-destroy-on-stateful-vms.md))

- Alternatives:
  - NFS (why not: CIFS via the Samba CT reuses the running shares + scoped users). It's still the fallback for the photos share if Immich misbehaves on CIFS
  - Bind mounts (why not: only work for guests on pve-3 itself)
  - iSCSI (why not: a block device, only one consumer per LUN)
  - A storage VM with the disk controller passed through (why not: pve-3 has a single controller, shared by the host disk and the data disks)

## Decision

The server (`roles/samba`):
- Samba runs in the unprivileged storage CT 300 (`.150`)
- The pool disk is bind-mounted into it at `storage_root` (`/srv/storage`), the bay mirror at `storage_bay_root` (`/srv/storage-bay`)
- One share per consumer, each with its own scoped service user (`samba_shares` in `group_vars/all/storage.yml`):

  | Share | Used by | On |
  |---|---|---|
  | `nextcloud` | Nextcloud | pool disk |
  | `documents` | Paperless | pool disk |
  | `photos` | Immich | pool disk |
  | `backups` | backup | bay |
  | `iso` | PVE | bay |
  | `media` | Jellyfin and LAN clients | pool disk |
  | `media-archive` | Jellyfin | bay |
  | `homelab` | Admin only | pool disk |
  | `timemachine` | Admin only | bay |

- UIDs and GIDs are pinned: `samba_admin_uid`, `samba_svc_uid_base + index`, `samba_gid_base + index`
- Security settings: `server min protocol = SMB3`, `smb encrypt = desired` (`samba_smb_encrypt`), `map to guest = never`
- ufw only allows 445/139 from the LAN

The clients (`cifs` in `apps.yml`, mounted by `roles/podman_app`):
- Credentials in `/etc/cifs/<share>.creds` (mode `0600`)
- An fstab `cifs` entry with `vers=3.1.1`, `seal` (`podman_app_cifs_seal`) and `mfsymlinks,nofail,_netdev`
- `uid`/`gid` on the mount are set to the container's user (Podman: `svc-<app>`, mapped by keep-id), Podman mounts add `x-systemd.automount`
- Mounted under `cifs_mount_root` (`/srv/<share>`, Nextcloud's extra shares as `/srv/nc-<share>`), while the databases stay on the VM disk
- Extra options per app:
  - Nextcloud uses `nobrl` (no SMB byte-range locks)
  - Nextcloud only sees the photos read-only (`ro`), because Immich owns that library

- Enforced by: the Samba role first checks that `storage_root` is a mount point, and `testparm -s` validates `smb.conf` before it's written

## Consequences

- Easier: one way to share everything. LAN clients, Time Machine and the pod VMs all use the same shares and users
- Easier: each app only sees its own share, with its own credentials

- Harder: the UID/GID on the mount must match the user inside the container (Nextcloud 33, Paperless 1000), or writes fail
- Harder: `samba_shares` can only be added to at the end, because the position in the list sets the GID

- Accepted: Immich doesn't officially support its library on CIFS (atomic moves, permissions). Its database stays local, and NFS is the fallback (open issue)
- Accepted: because of `nofail`, a host still boots when the storage CT is down. But then an app can start on an empty mount point (Podman apps wait for a `findmnt` start gate, [0021](0021-podman-quadlets.md))

- Related: [0004](0004-mergerfs-instead-of-zfs.md) (old pool, superseded), [0005](0005-prevent-destroy-on-stateful-vms.md) (DBs stay local), [0021](0021-podman-quadlets.md) (mount gate), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md) (pool disk), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md) (bay)
