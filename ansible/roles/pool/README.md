# pool

- Mounts the pool disk on the pve-3 host, checks the bay datasets, makes the Samba share folders, keeps the storage CT down while a disk is missing, spins the hard disks down when idle and sets their read-ahead
- One 3 TB ext4 disk holds the pool: `samba/` (homelab, the Samba shares of the pool) and `data/` (the virtiofs export for pod-3, made by `pve_virtiofs`). PBS datastore 1 is not on it, it sits on the SATA SSD (`pbs_datastore_path`). The bay mirror (two disks, ZFS on LUKS) has the datasets `timemachine`, `backups` (the other Samba shares), `data` (the second export, `pve_virtiofs`) and `pbs` (datastore 2)

## Runs on

- pve-3, in the first play of `deploy-storage.yml`. The second play runs `samba` in the storage CT
- The pool disk may be missing at boot: the node still comes up and the shares stay down

## How it works

1. Checks `pool_spindown_minutes` is 0 to 20
2. While the pool is not mounted, the mountpoint `storage_pool_host` (`/mnt/storage/pool`) belongs to root, so the CT's root can't write to the bare folder
3. Mounts the disk by UUID (`storage_pool_uuid` in `private/private.yml`) with `pool_disk_opts` (`nofail` and a device timeout, so a missing disk doesn't stop the boot, and `x-systemd.before=` for `pool_mount_before`, so `pve-guests` starts on the mounted disk, not the bare folder)
4. Makes the Samba folder `storage_shares_host` (`<pool>/samba`) and hands it to the CT's mapped root user (`pool_ct_root_uid`, `100000`). The pool root itself stays with root: the export (`<pool>/data`) lives next to it and the CT never sees it writable
5. Checks that every share has its own `index`. If a share has `disk: bay`, the bay folder `storage_bay_host` is made root-owned and each `<storage_bay_host>/<share>` has to be a mount point: the ZFS datasets are created and mounted by hand ([bootstrap](../../../docs/bootstrap.md))
6. Gives every Samba share its folder on its disk (`disk` in `samba_shares`, default `storage_share_disk_default`, the pool ones inside `storage_shares_host`, a bay one is the dataset's own root), setgid `2770`. The group is the mapped root + `samba_gid_base` + the share's `index`
7. Start gate: copies the hookscript `storage-gate` into the `local` snippets (`pool_snippets_dir`), tofu sets it on CT 300 (`storage_ct_hookscript`). Before each start it reads the CT's bind mounts from its config and refuses the start while one of them sits on the root disk, so a missing pool disk or bay leaves the CT down instead of samba serving the bare mountpoint folders
8. Disk rules: installs `hdparm` and `smartmontools` and writes one udev rule (`pool_udev_file`) for every rotational `sd` disk (the hard disks, the SSD and the NVMe are left alone). It sets the read-ahead (`pool_read_ahead_kb`, for sequential media reads) and runs `hdparm -S` for the spin-down
9. smartd: the `DEVICESCAN` line in `pool_smartd_conf` gets `standby,q` (`pool_smartd_devicescan`), so its poll skips a sleeping disk instead of waking it. Some USB bridges can't report standby (`CHECK POWER MODE not implemented`), smartd then wakes them anyway, so it only polls once a day (`pool_smartd_interval`, `smartd_opts` in `/etc/default/smartmontools`)

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pool_device_timeout` | `30s` | How long the boot waits for the pool disk before it goes on without it |
| `pool_mount_before` | `[pve-guests.service]` | Units that start only after the pool disk is mounted |
| `pool_disk_opts` | see `defaults/main.yml` | Mount options of the pool disk |
| `pool_snippets_dir` | `/var/lib/vz/snippets` | Snippets folder of the `local` storage, where the storage CT's start gate goes |
| `pool_ct_root_uid` | `100000` | The storage CT's root user, as seen from the host |
| `pool_spindown_minutes` | `10` | Idle minutes before the rotational disks spin down, 0 = off, at most 20 |
| `pool_read_ahead_kb` | `4096` | Read-ahead of the rotational disks in KB, 0 = kernel default |
| `pool_udev_file` | `/etc/udev/rules.d/60-pool-disks.rules` | The udev rule that sets spin-down and read-ahead |
| `pool_smartd_conf` | `/etc/smartd.conf` | smartd's config file |
| `pool_smartd_devicescan` | see `defaults/main.yml` | Arguments of its DEVICESCAN line, standby so a sleeping disk isn't woken. Only managed with spin-down on |
| `pool_smartd_interval` | `86400` | smartd poll interval in seconds. A day, since usb bridges that can't report standby get woken by every poll |
<!-- settings:end -->

Also from group_vars, shared with the other storage roles: `storage_pool_uuid`, `storage_pool_host`, `storage_shares_host`, `storage_bay_host`, `storage_share_disk_default`, `storage_ct_hookscript`, `samba_shares`, `samba_gid_base`.

## Notes

- No parity and no mirror on the pool disk. Its data goes into PBS from the storage CT ([ADR 0044](../../../docs/adr/0044-pool-on-one-disk-pbs-on-the-ssd.md))
- A share's `index` is pinned in `samba_shares`, a removed share leaves a gap and the number is never reused. A removed share's folder stays on the disk, nothing here deletes data
- The share folders are created here, as the real root user, because the unprivileged CT can't chgrp on the host mounts
- A disk that never reaches idle (a scan, a share in use) stays spinning. A USB bridge without ATA pass-through ignores the spin-down. smartd's config has no check-only mode, so that line isn't validated
- Order on the first run: `--limit pve-3`, then `tofu apply` (CT 300), then `--limit storage`. The hookscript has to exist before the apply. Only root@pam may set a hookscript, a token can't: the apply needs the root ticket, like the bind mounts
- The disk UUID lives in `private/private.yml`, the example only has a placeholder (`CHANGE_ME-…`)

## Related

- [ADR 0044: pool on one disk, PBS on the SSD](../../../docs/adr/0044-pool-on-one-disk-pbs-on-the-ssd.md)
- [ADR 0045: second backup copy on a mirrored USB bay](../../../docs/adr/0045-second-backup-copy-on-a-mirrored-usb-bay.md)
- `samba` role (shares the folders), `pve_virtiofs` (the exports), `podman_app` (CIFS mounts on the pod VMs, the fallback), `pbs` (the pool backup from the storage CT)
