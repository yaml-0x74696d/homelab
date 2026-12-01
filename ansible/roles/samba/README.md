# samba

- SMB shares and Time Machine on the pool disk and the bay mirror, firewalled to the LAN with ufw
- Three shares are left: `homelab`, `timemachine` and `backups`. The data of the apps (media, photos, documents, files) is not shared here, it goes to pod-3 over virtiofs ([ADR 0053](../../../docs/adr/0053-virtiofs-for-pod-3-data.md))
- Every share has its own group, and only backups a scoped service user (homelab and timemachine are admin only). The admin user is in every group

## Runs on

- The storage LXC (CT 300), in the second play of `deploy-storage.yml`, after `pool` on pve-3
- The pool disk's samba folder (`storage_shares_host`, `<pool>/samba`) reaches the CT as a bind mount at `storage_root` (`/srv/storage`), each bay dataset (`timemachine`, `backups`) as its own bind mount below `storage_bay_root` (`/srv/storage-bay`). PBS datastore 1 (`<pool>/pbs`) isn't visible in the CT, the data export (`<pool>/data`) only read-only at `storage_data_root` for the backup

## How it works

1. Checks that `storage_root` and every bay dataset below `storage_bay_root` are mount points, and stops if one isn't (the disks or the CT mounts are missing)
2. Checks that every share has its own `index`, then creates one group per share, with GID `samba_gid_base` + the share's `index`
3. Creates the admin user: UID `samba_admin_uid`, member of every share group, no login shell
4. Creates the service users: UID `samba_svc_uid_base` + the share's `index`, their share as primary group, no login shell
5. Renders `smb.conf` and validates it with `testparm -s` before it's written
6. Sets the SMB passwords from the vault (`smb_passwords[<user>]`) through stdin, so they never show up in a shell or in `ps`. Only for users that `pdbedit -L` doesn't list yet
7. ufw: deny incoming, allow outgoing, and from the LAN only SSH (rate-limited), 445 and 139

## Shares (`samba_shares` in group_vars `storage.yml`)

| Share | On | Used by |
|---|---|---|
| backups | bay (`bay/backups`) | backup |
| homelab | pool disk (`samba/homelab`) | Admin only |
| timemachine | bay (`bay/timemachine`) | Admin only |

- Gone with the virtiofs move: `media`, `documents`, `photos`, `nextcloud`, `iso`, `media-archive`, and their service users. ctl-0 no longer mounts them (it reaches OpenCloud over WebDAV). `backups` stays until it is clear who writes it
- `disk: bay` puts a share on its own dataset of the bay mirror, no `disk` means a folder of the pool disk (`storage_share_disk_default`)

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
| `samba_manage_ufw` | `true` | Manage ufw (ssh and samba from the LAN), false leaves the firewall alone |
| `samba_lan` | `lan_cidr` | The network that may connect |
| `samba_admin_uid` | `3000` | UID of the admin user, pinned so a rebuilt CT keeps the ownership |
| `samba_svc_uid_base` | `3101` | First service user UID, plus the share's index |
| `samba_rotate_passwords` | `false` | Push the vault passwords to existing users for one run |
| `samba_min_protocol` | `SMB3` | Oldest SMB version allowed |
| `samba_smb_encrypt` | `desired` | smb encrypt, desired = encrypted when the client can |
| `samba_max_log_size` | `1000` | KB per log file |
| `samba_tm_size_default` | `1T` | Time Machine cap when a share sets no tm_size |
<!-- settings:end -->

Also from group_vars and the vault: `samba_shares`, `samba_gid_base` (shared with `pool`, which creates the share folders), `storage_root` (pool mount in the CT), `admin_user`, `smb_passwords` (SMB password per user).

## Notes

- The UIDs are pinned, so a rebuilt CT keeps the same ownership
- Every share has a fixed `index`, it sets the GID and the UID (`samba_gid_base` + index), so removing or reordering shares changes nothing. A new share takes an index nobody used
- A password changed in the vault only reaches existing users with `-e samba_rotate_passwords=true` (for one run)
- The `cifs` mounts of `podman_app` (kept as a fallback, no app uses them now) map the files to the container's UID, not to these UIDs

## Related

- `pool` role (the disks and the share folders), `podman_app` (the CIFS clients)
- [ADR 0044: pool on one disk, PBS on the pool disk](../../../docs/adr/0044-pool-on-one-disk-pbs-on-the-pool-disk.md)
- [ADR 0045: second backup copy on a mirrored USB bay](../../../docs/adr/0045-second-backup-copy-on-a-mirrored-usb-bay.md)
- [ADR 0017: SMB from the storage LXC to the pod VMs](../../../docs/adr/0017-smb-shares-to-docker-vms.md)
