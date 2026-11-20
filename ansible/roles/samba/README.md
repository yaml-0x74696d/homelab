# samba

- SMB shares and Time Machine on the pool disk and the bay mirror, firewalled to the LAN with ufw
- Every share has its own group, and all but homelab and timemachine (admin only) a scoped service user. The admin user is in every group

## Runs on

- The storage LXC (CT 300), in the second play of `deploy-storage.yml`, after `pool` on pve-3
- The pool disk's shares folder (`storage_shares_host`, `<pool>/shares`) reaches the CT as a bind mount at `storage_root` (`/srv/storage`), the bay mirror at `storage_bay_root` (`/srv/storage-bay`). PBS datastore 1 is in `<pool>/pbs` and isn't visible in the CT

## How it works

1. Checks that `storage_root` and `storage_bay_root` are mount points, and stops if one isn't (the disks or the CT mounts are missing)
2. Creates one group per share, with GID `samba_gid_base` + the share's position in the list
3. Creates the admin user: UID `samba_admin_uid`, member of every share group, no login shell
4. Creates the service users: UID `samba_svc_uid_base` + position, their share as primary group, no login shell
5. Renders `smb.conf` and validates it with `testparm -s` before it's written
6. Sets the SMB passwords from the vault (`smb_passwords[<user>]`) through stdin, so they never show up in a shell or in `ps`. Only for users that `pdbedit -L` doesn't list yet
7. ufw: deny incoming, allow outgoing, and from the LAN only SSH (rate-limited), 445 and 139

## Shares (`samba_shares` in group_vars `storage.yml`)

| Share | On | Used by |
|---|---|---|
| backups | bay | backup |
| iso | bay | PVE |
| media | pool disk | Jellyfin and LAN clients |
| nextcloud | pool disk | Nextcloud |
| documents | pool disk | Paperless |
| photos | pool disk | Immich |
| homelab | pool disk | Admin only |
| timemachine | bay | Admin only |
| media-archive | bay | Jellyfin (second library) |

- `disk: bay` puts a share on the bay mirror, no `disk` means the pool disk (`storage_share_disk_default`)

- `valid users` and `write list` are the share's group, with `force group` on every share
- Files get mode `0660`, folders `2770` (setgid, group only)
- `map to guest = never`, `server min protocol = SMB3`, `smb encrypt` from `samba_smb_encrypt` (`desired`)
- `.DS_Store` files are blocked (vetoed)

## Time Machine

- A share with `time_machine: true` gets `vfs objects = catia fruit streams_xattr`. Only `fruit:aapl` and `fruit:model` are in `[global]`
- `fruit:time machine max size` caps the backup so it can't fill the bay (`tm_size`, default 1 TB)

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `samba_manage_ufw` | `true` | lan-only ufw (ssh + samba); false = leave the firewall alone |
| `samba_lan` | `lan_cidr` | the network that may connect |
| `samba_admin_uid` | `3000` | uid of the admin user, pinned so a container rebuild keeps the same on-disk ownership |
| `samba_svc_uid_base` | `3101` | first UID for the service users, uid = base + share index |
| `samba_rotate_passwords` | `false` | true for one run (-e samba_rotate_passwords=true) pushes vault passwords to existing users |
| `samba_min_protocol` | `SMB3` | oldest SMB version allowed |
| `samba_smb_encrypt` | `desired` | `smb encrypt`: `off`, `desired` or `required`. The pod VMs mount with `seal`, so they are always encrypted |
| `samba_max_log_size` | `1000` | KB per log file |
| `samba_tm_size_default` | `1T` | time machine cap when a share sets no tm_size |
<!-- settings:end -->

Also from group_vars and the vault: `samba_shares`, `samba_gid_base` (shared with `pool`, which creates the share folders), `storage_root` (pool mount in the CT), `admin_user`, `smb_passwords` (SMB password per user).

## Notes

- The UIDs are pinned, so a rebuilt CT keeps the same ownership
- New shares only go at the end of the list. The position sets the GID, so reordering changes ownership
- A password changed in the vault only reaches existing users with `-e samba_rotate_passwords=true` (for one run)
- The mounts on the pod VMs (`cifs` in `apps.yml`) map the files to the container's UID, not to these UIDs

## Related

- `pool` role (the disks and the share folders), `podman_app` (the CIFS clients)
- [ADR 0043: pool on one disk, PBS on the pool disk](../../../docs/adr/0043-pool-on-one-disk-pbs-on-the-pool-disk.md)
- [ADR 0044: second backup copy on a mirrored USB bay](../../../docs/adr/0044-second-backup-copy-on-a-mirrored-usb-bay.md)
- [ADR 0017: SMB from the storage LXC to the pod VMs](../../../docs/adr/0017-smb-shares-to-docker-vms.md)
