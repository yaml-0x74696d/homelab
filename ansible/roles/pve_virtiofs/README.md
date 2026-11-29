# pve_virtiofs

- Prepares pve-3 to hand two directories to pod-3 over virtiofs: installs `virtiofsd`, makes the export dirs with their folders and owners, writes the marker the apps' mount gate checks
- Leaves the dir mappings and the `virtiofs` devices of the VM to OpenTofu (`tofu/vms.tf`), and the mounts in the guest to `pod_virtiofs` ([ADR 0052](../../../docs/adr/0052-virtiofs-for-pod-3-data.md))

## Runs on

- pve-3, in the first play of `deploy-storage.yml`, right after `pool` (the pool disk has to be mounted, the bay unlocked)
- Before `tofu apply`: a mapping whose path doesn't exist, or a VM whose `virtiofsd` is missing, doesn't start

## How it works

1. Installs `virtiofsd` (`pve_virtiofs_package`). PVE starts one per share with the VM
2. A drop-in on `pve-guests.service` (`pve_virtiofs_guests_dropin`) orders it after `pve_virtiofs_guests_after` (`zfs-mount.service`), so the bay's dataset is mounted before pod-3 starts. The LUKS unlock is before the ZFS mounts, and the pool disk's own mount line has `x-systemd.before=pve-guests` (`pool`)
3. Stub dirs: mounts `/` a second time at `pve_virtiofs_stub_mount` and makes both export paths there, root-owned, empty. That is the dir that exists on the root fs below the mounts. With a disk missing at boot the VM still starts, sees the stub without the marker, and its apps wait (the gate in `podman_app`)
4. Checks the pool disk is mounted and the bay pool is imported, then makes the dataset `pve_virtiofs_bay_dataset` (`bay/data`) with `mountpoint` = `pve_virtiofs_bay_dir` and `xattr=sa` if it is missing, and checks it is mounted
5. Export roots (`pve_virtiofs_pool_dir` = `<pool>/data`, `pve_virtiofs_bay_dir`), root-owned `0755`, each with the marker file `pve_virtiofs_marker` (`.pool-ok`), written once on the real disk
6. The folders inside, with their numeric owners (`pve_virtiofs_pool_dirs`, `pve_virtiofs_bay_dirs`)

## Layout

| Where | Folder | Owner | For |
|---|---|---|---|
| pool `data/` | `opencloud/` | ocdata (102900) | the OpenCloud storage root, empty: OpenCloud makes `users/` and the space folders itself |
| | `paperless/` | ocdata | Paperless' originals |
| | `photos/` | 2080 (svc-immich), `0755` | Immich's library |
| bay `data/` | `opencloud/spaces/archive`, `opencloud/spaces/iso` | ocdata | mountpoints for the Archive and ISO space roots, Jellyfin's second library |

- The guest sees the host's numeric ids 1:1. Inside the storage CT 102900 is 2900 (the CT maps 100000 and up), so the backup there reads the ocdata folders. 2080 isn't mapped in the CT, the backup reads the photos through the `other` bits
- The Media and Scans space folders on the pool don't exist on purpose. OpenCloud's space creation fails on an existing folder, so the spaces are made in its UI and the data moved in afterwards ([new-hardware](../../../docs/new-hardware.md)). Jellyfin and Paperless fail to start (and retry) until their folder is there
- The bay's two folders are the exception: they are bound over the pool tree's `spaces/archive` and `spaces/iso` by the OpenCloud unit, and hold the ISO files and the moved-in space roots

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pve_virtiofs_package` | `virtiofsd` | The package with virtiofsd, pve starts it per share when the vm starts |
| `pve_virtiofs_pool_dir` | `{{ storage_pool_host }}/{{ storage_data_dir }}` | Export on the pool disk, `<pool>/data`. tofu maps the same path |
| `pve_virtiofs_bay_dir` | `storage_bay_data_host` | Export on the bay, the mount of the dataset below. tofu maps the same path |
| `pve_virtiofs_bay_dataset` | `bay/data` | ZFS dataset of the bay export, made with xattr=sa when it is missing |
| `pve_virtiofs_marker` | `storage_data_marker` | Marker file in each export's root, the real disk has it and the stub dir doesn't |
| `pve_virtiofs_data_uid` | `storage_data_uids.ocdata` | Host uid of ocdata, the shared owner of the opencloud, jellyfin and paperless data |
| `pve_virtiofs_photos_uid` | `apps.immich.uid` | Owner of the photos, the uid of svc-immich on pod-3 |
| `pve_virtiofs_pool_dirs` | see `defaults/main.yml` | Folders inside the pool export, with owner (uid) and mode |
| `pve_virtiofs_bay_dirs` | see `defaults/main.yml` | Folders inside the bay export, with owner (uid) and mode |
| `pve_virtiofs_guests_after` | `[zfs-mount.service]` | Units that pve-guests starts after, so the bay's datasets are mounted before pod-3 starts |
| `pve_virtiofs_guests_dropin` | `/etc/systemd/system/pve-guests.service.d/10-virtiofs.conf` | The pve-guests drop-in that sets it |
| `pve_virtiofs_stub_mount` | `/run/pve-virtiofs-rootfs` | Temporary mount point of the root fs, to make the stub dirs underneath the real mounts |
<!-- settings:end -->

Also from group_vars (`storage.yml`): `storage_pool_host`, `storage_data_dir`, `storage_bay_data_host`, `storage_data_marker`, `storage_data_uids`, and `apps.immich.uid`.

## Notes

- A virtiofs device is only picked up at a VM start. After `tofu apply` pod-3 needs `qm stop` and `qm start`, a reboot inside the guest isn't enough
- virtiofsd keeps the inode it opened. If the pool disk comes back after pod-3 started on the stub, pod-3 needs the full `qm stop` and `qm start` again
- If virtiofsd dies the guest's mount hangs until the VM is stopped (`qm stop`, then `qm start`)
- No live migration, no snapshots and no hibernate with a virtiofs device. pod-3 stays on pve-3 anyway
- The bay can't be exported or closed while pod-3 runs. `zpool replace` still works online
- `--check` can't show the stub dirs and the dataset, they are skipped or only reported there
- check: `community.general.zfs` with `mountpoint` in `extra_zfs_properties`, and `ansible.posix.mount` `state: ephemeral` for the bind of `/`, were written from the docs and not run

## Related

- [ADR 0052: virtiofs for pod-3's data](../../../docs/adr/0052-virtiofs-for-pod-3-data.md)
- `pool` (the disks), `pod_virtiofs` (the guest side), `podman_app` (`pool` entries and the mount gate), `tofu/vms.tf` (mappings and devices)
