# 44. Second backup copy on a mirrored USB bay

Status: Accepted

## Context

- The PBS datastore and the pool data sit on one disk ([0043](0043-pool-on-one-disk-pbs-on-the-pool-disk.md)), so a backup on it dies with it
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
- Two datasets: `bay/pbs` at `pbs_bay_datastore_path` (PBS datastore 2) and `bay/shares` at `storage_bay_host` (bind-mounted into CT 300 at `storage_bay_root`)
- The shares `timemachine`, `iso`, `backups` and the new `media-archive` live there (`disk: bay` in `samba_shares`). `media-archive` is Jellyfin's second library, files move there by hand
- A local sync job copies datastore 1 to datastore 2, verified snapshots only. Datastore 1 has `verify-new`, so a snapshot counts as verified right after its upload and the copy lags by hours, not up to a week. A weekly verify job re-checks the old snapshots
- PBS webhook notification targets push a Gatus heartbeat after a good sync (`gatus_sync_heartbeat`) and after a good weekly verify (`gatus_verify_heartbeat`). A failed verify pushes the same endpoint as failed. A missing push alerts like the backup heartbeats
- The disks spin down after `pool_spindown_minutes` idle (`roles/pool`, a udev rule)
- The PBS config is by hand, like the rest of the server ([0013](0013-pbs-file-level-backups.md))

- Enforced by: the Gatus heartbeats, and ZFS itself (`zpool status`, the scrub timer)

## Consequences

- Easier: a dead pool disk leaves the backups intact on datastore 2
- Easier: rarely used media sits on redundant disks and doesn't wake the fast disk
- Easier: nothing to plug in, the copy runs on its own

- Harder: the bay's USB bridge can drop, and ZFS then suspends the pool until the bay is back (see the troubleshooting page)
- Harder: the encrypted disks have to be unlocked before ZFS imports the pool ([0045](0045-full-disk-encryption-with-tpm2-and-secure-boot.md))
- Harder: spin-up takes seconds, the first access after idle waits

- Accepted: both disks are the same age and batch, they can fail close together
- Accepted: USB resets happen, the mirror degrades or suspends until I look
- Accepted: an always-plugged copy doesn't protect against a mistake or malware that deletes through PBS, the sync mirrors what datastore 1 keeps
- Accepted: the bay shares (`timemachine`, `iso`, `backups`, `media-archive`) are in no backup, the mirror is their only protection

- Related: [0013](0013-pbs-file-level-backups.md) (PBS), [0027](0027-gatus-generated-from-apps-map.md) (heartbeats), [0043](0043-pool-on-one-disk-pbs-on-the-pool-disk.md) (the pool disk), [0045](0045-full-disk-encryption-with-tpm2-and-secure-boot.md) (LUKS)
