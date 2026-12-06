# 45. Second backup copy on a mirrored USB bay

Status: Superseded by [0056](0056-usb-bay-sleeps-on-its-own.md)

Touches: service:bay, service:pbs-copy, service:samba

## Context

- The PBS datastore is on a SATA SSD in the same box as the pool data ([0044](0044-pool-on-one-disk-pbs-on-the-ssd.md)), so a fire, a theft or a power surge takes both
- Two old 3 TB disks (same batch, many power-on hours) are left over, and they still pass their SMART tests
- A two-disk USB bay holds them, always plugged in. I want the copy to run without anyone plugging anything in
- Some media is rarely played and doesn't need the fast disk

- Alternatives:
  - A removable datastore, plugged in for the sync (why not: it needs a person, and a plug-in that never happens is a silent gap)
  - One old disk with ext4 (why not: old disk, no redundancy)
  - Throw the old disks out (why not: no second copy at all)
  - Push the sync off site (why not: no off-site target yet, and the dumps hold SSO secrets)
- Why: a ZFS mirror survives one old disk dying, and an always-plugged bay needs no hands

## Decision

The setup:
- The bay disks (`sdc`, `sdd`) are one ZFS mirror, `bay`, on LUKS (`ashift=12`, `autoexpand=on`, `compression=lz4`). Creation is by hand ([bootstrap](../bootstrap.md))
- Four datasets: `bay/pbs` at `pbs_bay_datastore_path` (PBS datastore 2), `bay/timemachine` and `bay/backups` at `storage_bay_host/<name>` (each bind-mounted into CT 300 at `storage_bay_root/<name>`), and `bay/data` (`xattr=sa`) at `storage_bay_data_host`, which pod-3 gets over virtiofs as `archive` ([ADR 0053](0053-virtiofs-for-pod-3-data.md))
- The Samba shares on the bay are `timemachine` and `backups` (`disk: bay` in `samba_shares`). The old `iso` share and `media-archive` are folders of `bay/data` now, the OpenCloud spaces ISO and Archive
- A local sync job copies datastore 1 to datastore 2, verified snapshots only. Datastore 1 has `verify-new`, so a snapshot counts as verified right after its upload and the copy lags by hours, not up to a week. A weekly verify job re-checks the old snapshots
- PBS webhook notification targets push a Gatus heartbeat after a good sync (`gatus_sync_heartbeat`) and after a good weekly verify (`gatus_verify_heartbeat`). A failed verify pushes the same endpoint as failed. A missing push alerts like the backup heartbeats
- The disks spin down after `pool_spindown_minutes` idle (`roles/pool`, a udev rule)
- The PBS config is by hand, like the rest of the server ([0013](0013-pbs-file-level-backups.md))

- Enforced by: the Gatus heartbeats, and ZFS itself (`zpool status`, the scrub timer)

## Consequences

- Easier: a dead pool disk or SSD leaves the backups intact on datastore 2
- Easier: rarely used media sits on redundant disks and doesn't wake the fast disk
- Easier: nothing to plug in, the copy runs on its own

- Harder: the bay's USB bridge can drop, and ZFS then suspends the pool until the bay is back (see the troubleshooting page)
- Harder: the encrypted disks have to be unlocked before ZFS imports the pool ([0046](0046-full-disk-encryption-with-tpm2-and-secure-boot.md))
- Harder: spin-up takes seconds, the first access after idle waits

- Accepted: both disks are the same age and batch, they can fail close together
- Accepted: USB resets happen, the mirror degrades or suspends until I look
- Accepted: an always-plugged copy doesn't protect against a mistake or malware that deletes through PBS, the sync mirrors what datastore 1 keeps
- Accepted: the bay shares (`timemachine`, `iso`, `backups`, `media-archive`) are in no backup, the mirror is their only protection

- Related: [0013](0013-pbs-file-level-backups.md) (PBS), [0027](0027-gatus-generated-from-apps-map.md) (heartbeats), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md) (the pool disk), [0046](0046-full-disk-encryption-with-tpm2-and-secure-boot.md) (LUKS)
