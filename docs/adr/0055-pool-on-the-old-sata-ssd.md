# 55. Pool on the old SATA SSD, PBS on the other SSD

Status: Accepted

Touches: role:pool, host:storage, service:pbs

## Context

- [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md) put the pool on one new 3 TB hard disk inside pve-3, with spin-down when idle, and PBS datastore 1 on the SATA SSD
- At the cutover the old box's 500 GB SATA SSD was free, and its SMART values were fine
- The pool holds about 75 GB after the move: `samba/` (homelab) and `data/` (the virtiofs export for pod-3: photos, paperless, the OpenCloud spaces Media and Scans)
- The bulk and archive data already lives on the bay: `bay/data` holds the OpenCloud spaces Archive and ISO ([0054](0054-opencloud-as-the-drive.md))
- The bay's USB enclosures sleep on their own and need kernel quirks to wake cleanly ([0056](0056-usb-bay-sleeps-on-its-own.md))

- Alternatives:
  - The planned 3 TB hard disk inside (why not: it spins up for every access, random io is slow, and it needs the spin-down setup)
  - The bay for everything (why not: every pool access would wake the USB bay, see [0056](0056-usb-bay-sleeps-on-its-own.md))
  - The old SATA SSD inside (chosen)
- Why: I chose the old SSD during the cutover night. No spin-down needed, random io is fine, and the pool fits with room to spare

## Decision

The pool:
- The old 500 GB SATA SSD is the pool disk, LUKS and ext4, unlocked through the TPM ([0046](0046-full-disk-encryption-with-tpm2-and-secure-boot.md)). `roles/pool` mounts it by UUID (`storage_pool_uuid` in `private.yml`) at `storage_pool_host` with `pool_disk_opts` (`nofail` and `pool_device_timeout`), so a missing disk doesn't stop the boot
- The mountpoint belongs to root while nothing is mounted. The Samba folder `storage_shares_host` (`<pool>/samba`) belongs to the CT's mapped root (`pool_ct_root_uid`) and is bind-mounted into CT 300. The export `data/` sits next to it and goes into the CT read-only, for the backup only
- The storage CT backs the pool up with `roles/pbs` (`host_vars/storage.yml`): `paperless`, `homelab`, `photos` and `opencloud` as `pbs_archives`, the Media space's content left out (`pbs_exclude`), the shared token `backup@pbs!client`
- New bulk or archive data goes to `bay/data`, not to the pool
- The hard disk planned for the pool went into the bay mirror instead ([0056](0056-usb-bay-sleeps-on-its-own.md))

The guest pool, on the NVMe (as in [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md)):
- A second LUKS partition on the NVMe holds the ZFS pool `vm_zfs_pool` (`vmdata`), the PVE storage `vm_zfs_storage_id`, limited to `vm_zfs_nodes`. `local-lvm` stays on pve-1 and pve-2
- `roles/pve_zfs` imports it at boot, exports it at shutdown and caps the ARC at `zfs_arc_max_gib` (8)
- Gatus alerts above `gatus_zpool_max_pct` (80) on `vmdata`

The PBS SSD:
- The other SATA SSD is LUKS and ext4 at `/mnt/ssd`. PBS datastore 1 (`homelab`) is `pbs_datastore_path` (`/mnt/ssd/pbs`), as in [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md)
- The old datastore's snapshots were imported before its SSD was wiped: the root namespace as it was, pod-3's snapshots in the namespace `old-box`

- Enforced by: `argument_specs` on `roles/pool`, `roles/pbs` and `roles/pve_zfs`, the storage CT's start gate (`storage-gate`, [0056](0056-usb-bay-sleeps-on-its-own.md)), the Gatus zpool checks and the heartbeat `backup-storage`

## Consequences

- Easier: no spin-up wait and no spin-down setup for the pool, random io is fast
- Easier: the pool disk is a plain ext4 disk, readable on any Linux box
- Easier: the old PBS history is still there

- Harder: the pool is capped at 500 GB, growth goes to the bay
- Harder: the SSD is old, its wear is the thing to watch, not spin-ups
- Harder: `pool_spindown_minutes` does nothing for the pool now. The udev rule only touches rotational disks, and the bay's bridges reject it ([0056](0056-usb-bay-sleeps-on-its-own.md))

- Accepted: no parity or mirror on the pool disk, PBS is the copy
- Accepted: datastore 1 is one SSD with no redundancy, datastore 2 on the bay covers a dead one
- Accepted: the shared PBS token, as in [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md): any host with `/etc/pbs.env` can read the pool backup

- Related: [0013](0013-pbs-file-level-backups.md) (PBS), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md) (superseded), [0046](0046-full-disk-encryption-with-tpm2-and-secure-boot.md) (LUKS), [0053](0053-virtiofs-for-pod-3-data.md) (the export), [0054](0054-opencloud-as-the-drive.md) (spaces), [0056](0056-usb-bay-sleeps-on-its-own.md) (the bay)
