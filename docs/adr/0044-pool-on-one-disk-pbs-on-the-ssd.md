# 44. Pool on one disk, PBS on the SSD

Status: Superseded by [0055](0055-pool-on-the-old-sata-ssd.md)

Touches: role:pool, role:pve_zfs, service:pbs, host:pve-3

## Context

- pve-3 moves to a new box, and the four old data disks leave the pool: one threw uncorrectable read errors, the others are old
- One new 3 TB disk is enough for the shares that matter (photos, documents, Nextcloud files, homelab, some media)
- The PBS datastore was a 100 GB thin LV on the SSD, with 4.7 GB used. PBS reads and writes many small chunks (backups, garbage collection, verify), which is random io that keeps a hard disk busy and awake
- The guest disks go on a ZFS pool on the NVMe. LVM-thin can't replicate to another node, ZFS can (PVE storage replication, a base for HA later)
- The old pool had no parity and no backup of its bulk data ([0004](0004-mergerfs-instead-of-zfs.md))

- Alternatives:
  - Keep mergerfs over the one disk (why not: nothing left to union, a FUSE layer for no reason)
  - ZFS on the single pool disk (why not: RAM overhead and no redundancy to show for it, the SSD gets it for replication, below)
  - SnapRAID (why not: needs a parity disk and sync jobs)
  - Keep the old disks in the pool (why not: old, mixed sizes, one already failing)
  - LVM-thin for the guest pool, as on pve-1 and pve-2 (why not: no replication between nodes)
- Why: one plain ext4 disk is the smallest thing that works, and the data gets a real backup instead of a union

## Decision

The setup:
- `roles/pool` mounts the disk by UUID (`storage_pool_uuid` in `private.yml`) at `storage_pool_host` with `pool_disk_opts`: `nofail` and a device timeout (`pool_device_timeout`), so a missing disk doesn't stop the node booting
- The mountpoint belongs to root while nothing is mounted, so the storage CT can't write into the bare folder. The shares live in a `shares` folder on the disk (`storage_shares_host`), owned by the CT's mapped root (`pool_ct_root_uid`) and bind-mounted into CT 300. The disk root stays with root, so the CT can't see the data export (`data` next to `shares`)
- The disk holds the shares and the data export, nothing of PBS. The hdd spins down when nobody reads it ([0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md))
- `roles/pool` also makes the share folders, so `roles/samba` in the storage CT only shares them
- The storage CT backs the shares up with `roles/pbs` (`host_vars/storage.yml`): `nextcloud`, `documents`, `homelab` and `photos` as `pbs_archives`, the shared token `backup@pbs!client`, `pbs_change_detection_mode: metadata`, nightly at `pbs_pool_backup_time`, after the pod VMs
- `media` is not backed up, it can be ripped or synced again

The guest pool, on the NVMe:
- pve-3's NVMe holds Proxmox (a LUKS root) and a second LUKS partition with one ZFS pool, `vm_zfs_pool` (`vmdata`), unlocked through the TPM ([0046](0046-full-disk-encryption-with-tpm2-and-secure-boot.md)). `ashift=12`, `compression=lz4`, `xattr=sa`, `acltype=posixacl`, made by hand ([bootstrap](../bootstrap.md#pve-3-debian-with-luks-proxmox-on-top))
- The PVE storage `vm_zfs_storage_id` (`vmdata`) is limited to the nodes in `vm_zfs_nodes` (`storage.yml`). `local-lvm` stays on pve-1 and pve-2 and is limited to them. Tofu picks the datastore per node (`datastore` in `locals.tf`)
- `roles/pve_zfs` imports the pool by name at boot (`zfs-import@vmdata`) and exports it at shutdown. A pool left imported keeps the LUKS device busy and the shutdown hangs for minutes
- The ARC is capped at `zfs_arc_max_gib` (8 GiB of 64 GB) by `roles/pve_zfs`, so the guests keep their RAM
- The fill is watched like the thin pools: `roles/pve_zfs` writes the zpool capacity, Gatus alerts above `gatus_zpool_max_pct` (80) on the guest pool `vmdata` (the bay pool is in the metric, not in the alert) or when the file goes stale. A single NVMe has no redundancy, the PBS backups are the copy

The PBS SSD:
- pve-3's SATA SSD is LUKS and ext4, mounted at `/mnt/ssd`. PBS datastore 1 (`homelab`) is `pbs_datastore_path` (`/mnt/ssd/pbs`), next to a `scratch` folder for the data move at the swap. The datastore starts fresh, only the newest pod-3 snapshot is pulled in from the old one (pod-3 is rebuilt from it)
- Why not on the pool disk: the random io of PBS chunks, garbage collection and verify would keep the hdd awake and slow, so the hdd only spins when the data is read
- ext4, not ZFS: PBS checksums its chunks and the weekly verify job re-reads them, so ZFS would add an ARC and nothing else. Made by hand ([bootstrap](../bootstrap.md#pve-3-debian-with-luks-proxmox-on-top))

How it runs:
1. `deploy-storage.yml --limit pve-3` mounts the disk and makes the folders
2. A targeted `tofu apply` on the storage CT binds the shares folder and the bay shares into CT 300
3. `deploy-storage.yml --limit storage` shares them
4. `deploy-pbs.yml --limit storage` installs the backup timer

- Enforced by: `argument_specs` on `roles/pool`, `roles/pbs` and `roles/pve_zfs`, the Gatus zpool checks, the mountpoint check in `roles/samba`, and the Gatus heartbeat `backup-storage`

## Consequences

- Easier: one plain ext4 disk, readable on any Linux box
- Easier: the shares that matter are in PBS, with history, instead of one copy on a disk
- Easier: the hdd only spins for reads of the data, PBS work happens on the SSD
- Easier: a missing pool disk doesn't stop the node, the shares stay down and the rest of the lab runs

- Harder: datastore 1 is one SSD with no redundancy, the copy on the bay mirror ([0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md)) covers a dead one
- Harder: the pool is one disk, it can't grow by adding a disk
- Harder: two kinds of guest storage in one cluster, so a guest moved between pve-3 and the others needs a disk move, and the NVMe has no redundancy
- Harder: ZFS takes RAM for its ARC, capped at 8 GiB

- Accepted: no parity on the pool disk
- Accepted: `media` is in no backup, a dead pool disk loses it
- Accepted: the PBS history of the old datastore is gone, except the newest pod-3 snapshot
- Accepted: the storage CT's pool backup uses the same token `backup@pbs!client` as every pod VM, on purpose: any pod or the storage CT can restore any group, so any host with `/etc/pbs.env` can also read the pool data (photos, documents). The token can't prune or delete

- Related: [0001](0001-tofu-and-cloud-init-for-vms.md) (CT bind mount), [0002](0002-generic-docker-app-role.md) (CIFS mounts), [0004](0004-mergerfs-instead-of-zfs.md) (superseded), [0005](0005-prevent-destroy-on-stateful-vms.md) (storage CT has no data), [0013](0013-pbs-file-level-backups.md) (PBS), [0017](0017-smb-shares-to-docker-vms.md) (SMB), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md) (second copy)
