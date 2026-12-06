# 56. The USB bay sleeps on its own, kernel quirks keep the pool stable

Status: Accepted

Touches: service:bay, role:pve_grub, role:pve_zfs, role:pool

## Context

- [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md) put a ZFS mirror on LUKS into an always-plugged two-disk USB bay, with the disks spun down by `hdparm -S` after `pool_spindown_minutes`
- The bay is two USB enclosures with the same bridge chip. Its mirror is the hard disk first planned for the pool ([0055](0055-pool-on-the-old-sata-ssd.md)), with few hours, and one old 3 TB disk of about 81,000 hours. A third old disk is a cold spare
- The bridges reject `hdparm -S` (Illegal Request, ASC 0x44). They put the disks to sleep on their own timer, about 10 minutes
- Over UAS the first WRITE to a sleeping disk failed, UAS reset the bridge, the disk dropped and ZFS suspended the pool. A read woke the disks cleanly
- At the first boot `zfs-import@bay` ran before both LUKS volumes were unlocked, and the pool came up DEGRADED
- At shutdown the export of `bay` failed as busy, because PBS still held datastore 2
- The storage CT starts on boot. With the bay missing, Samba would serve the bare mountpoint folders on the root disk

- Alternatives:
  - A keep-alive timer, so the disks never sleep (why not: noise and wear, I want quiet nights)
  - Other enclosures with a bridge that takes `hdparm -S` (why not: cost)
  - UAS with retries (why not: doesn't stop the reset and the suspend)
  - Plain usb-storage and no link power management for this bridge (chosen)
- Why: tested at the cutover, the disks slept and a write afterwards went through, no reset

## Decision

The bay, as in [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md):
- One ZFS mirror `bay` on two LUKS volumes (`bay-a`, `bay-b`), made by hand ([bootstrap](../bootstrap.md))
- Datasets: `bay/pbs` (PBS datastore 2, `pbs_bay_datastore_path`), `bay/timemachine` and `bay/backups` (Samba shares in CT 300), `bay/data` (`storage_bay_data_host`, pod-3's second virtiofs export with the OpenCloud spaces Archive and ISO)
- A local sync job copies verified snapshots from datastore 1 to datastore 2, a weekly verify re-checks them, both push Gatus heartbeats (`gatus_sync_heartbeat`, `gatus_verify_heartbeat`)

Sleep and wake:
- The enclosures sleep on their own timer. `pool_spindown_minutes` has no effect on them
- The kernel line of pve-3 gets two quirks for the bridge, through `pve_grub_cmdline_extra` in `host_vars/pve-3.yml` (`roles/pve_grub`): `usb-storage.quirks=<id>:u` (plain usb-storage, no UAS) and `usbcore.quirks=<id>:k` (no link power management). The bridge id is `bay_usb_bridge_id` in `private.yml`

Boot and shutdown order (`roles/pve_zfs`, `host_vars/pve-3.yml`):
- `zfs-import@bay` waits for both `systemd-cryptsetup` units of `pve_zfs_luks_members` (drop-in `crypt.conf`)
- The PBS units start after the import of the pools in `pve_zfs_pbs_pools` and stop before the export (drop-in from `pbs-after-pool.conf.j2`)

Start gate:
- CT 300 has the hookscript `storage-gate` (`roles/pool`, set by tofu as `storage_ct_hookscript`). Before each start it refuses while one of the CT's bind mounts sits on the root disk, so a missing pool disk or bay leaves the CT down

Open point:
- Time Machine's hourly backups wake the bay every hour, nights too. Not decided yet: Time Machine in the daytime only, or Time Machine onto the pool SSD

- Enforced by: `argument_specs` on `roles/pve_grub` and `roles/pve_zfs`, the start gate, ZFS itself (`zpool status`, the scrub timer) and the Gatus heartbeats

## Consequences

- Easier: the disks sleep at night without any spin-down setup
- Easier: a write to a sleeping disk no longer suspends the pool
- Easier: the pool imports whole after a reboot, and the shutdown doesn't hang on a busy export
- Easier: Samba never serves the empty mountpoint folders

- Harder: a read right after a wake can still fail once. Seen once in a scrub, the mirror repaired it and SMART stayed clean. ZFS counts these errors, a growing count means a look again
- Harder: every wake is a spin-up and adds load cycles. SMART is watched against baselines kept outside the repo
- Harder: the quirks hang on the bridge id, other enclosures need a new id in `private.yml`
- Harder: the hookscript is root-only in the API, the tofu apply that sets it needs the root ticket ([0057](0057-root-api-calls-with-a-root-ticket.md))

- Accepted: no UAS on the bay, the disks run over plain usb-storage
- Accepted: the two disks have very different ages, the old one is the likely first to fail
- Accepted: an always-plugged copy doesn't protect against a deletion through PBS, as in [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md)
- Accepted: the bay shares and `bay/data` are in no backup, the mirror is their only protection

- Related: [0013](0013-pbs-file-level-backups.md) (PBS), [0027](0027-gatus-generated-from-apps-map.md) (heartbeats), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md) (superseded), [0046](0046-full-disk-encryption-with-tpm2-and-secure-boot.md) (LUKS), [0054](0054-opencloud-as-the-drive.md) (spaces), [0055](0055-pool-on-the-old-sata-ssd.md) (the pool), [0057](0057-root-api-calls-with-a-root-ticket.md) (root ticket)
