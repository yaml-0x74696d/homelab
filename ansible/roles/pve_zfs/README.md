# pve_zfs

- Caps the ZFS ARC on the nodes whose guest disks live on a zpool (`vm_zfs_nodes`, pve-3) and writes the fill of every zpool as a node-exporter textfile metric
- Gatus asks Prometheus per node and alerts above `gatus_zpool_max_pct` on the guest pool (`vm_zfs_pool`) only, or when the file goes stale. The `bay` pool is in the metric but not in the alert. ZFS gets slow when a pool runs full, and a full pool stops its VMs
- It also imports the pools on LUKS by name and exports them at shutdown: a pool left imported keeps its dm-crypt device busy, so the final LUKS close at shutdown hangs for minutes
- The pool itself is made by hand ([bootstrap](../../../docs/bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)), the thin pool nodes (pve-1, pve-2) stay on `pve_thinpool`

## Runs on

- `proxmox` hosts that are in `vm_zfs_nodes` (`playbooks/deploy-pve-zfs.yml`), after `pve_thinpool` has set up the textfile dir

## How it works

1. `autotrim=on` on the guest pool if it isn't set (the LUKS layer passes discards, ZFS doesn't trim without it)
2. `/etc/modprobe.d/zfs.conf` sets `zfs_arc_max` to `zfs_arc_max_gib` GiB, and a handler writes the same value into `/sys/module/zfs/parameters/zfs_arc_max` so a reboot isn't needed
3. `/usr/local/sbin/pve-zpool-metrics` runs `zpool list`, and writes `pve_zpool_capacity_percent` (`zpool_capacity_metric`, label `pool`) from allocated and size to a temp file, then moves it over `zpool.prom`
4. `pve-zpool-metrics.timer` runs it every `pve_zfs_interval`
5. Prometheus' `pve-hosts` job scrapes it with the rest, the textfile collector is already on from `pve_thinpool`
6. Gatus (`apps/gatus/config.yaml.j2`): per ZFS node `<node> zpool capacity` (pool `vm_zfs_pool`) and `<node> zpool metrics fresh`. The fresh check is `time() - node_textfile_mtime_seconds` of the file against `gatus_zpool_stale_max`. Gatus compares values as integers, so 80.9 passes a limit of 80
7. Every pool in `pve_zfs_export_pools` (the guest pool, on pve-3 also `bay`, set in `host_vars/pve-3.yml`) is imported by `zfs-import@<pool>.service` (enabled), with a drop-in `export.conf`: `Before=pve-guests.service` and `ExecStop=zpool export <pool>`. The unit has no default dependencies, so the drop-in also has `Conflicts=` and `Before=shutdown.target`, or its stop might not run at shutdown. A handler reloads systemd
8. A pool in `pve_zfs_luks_members` gets a second drop-in `crypt.conf`: `Wants=` and `After=` the `systemd-cryptsetup@<volume>` unit of each LUKS volume under it. Those volumes are `nofail`, so `cryptsetup.target` doesn't wait for them, and the import would otherwise find half the mirror and come up degraded
9. For a pool in `pve_zfs_pbs_pools`, the PBS units (`pve_zfs_pbs_units`) get a drop-in `<pool>.conf` with `After=zfs-import@<pool>`: PBS starts after the import and stops before the export at shutdown, else the export fails (busy). No `Wants=`, PBS still starts without the pool
10. `cachefile=none` on each pool (checked first, set only if it differs), so nothing imports it from the cache a second time
11. A pool that doesn't exist yet is skipped. The bay is made at the swap cutover, so the playbook runs again then and it gets the same

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pve_zfs_pool` | `vm_zfs_pool` | The guest pool, `vm_zfs_pool` (vmdata). Gets autotrim, and Gatus alerts on its fill only |
| `pve_zfs_arc_max_gib` | `zfs_arc_max_gib` | Cap of the ARC in GiB, `zfs_arc_max_gib` (8) |
| `pve_zfs_interval` | `{{ zpool_interval_min }}min` | How often the timer runs (systemd time span), `zpool_interval_min` minutes (5) |
| `pve_zfs_textfile_dir` | `/var/lib/prometheus/node-exporter` | node-exporter's textfile collector dir, set up by `pve_thinpool` |
| `pve_zfs_file` | `zpool_file` | File name in that dir (`zpool.prom`), the fresh check matches it |
| `pve_zfs_capacity_metric` | `zpool_capacity_metric` | Metric name of a pool's capacity percent, Gatus queries the same one |
| `pve_zfs_export_pools` | `['{{ pve_zfs_pool }}']` | Pools on LUKS that are imported by name at boot and exported at shutdown, the guest pool and on pve-3 the `bay` pool. A pool that doesn't exist yet is skipped |
| `pve_zfs_luks_members` | `{}` | Per pool, the crypttab names of the LUKS volumes under it. Its import waits for their unlock (nofail volumes aren't in cryptsetup.target) |
| `pve_zfs_pbs_pools` | `[]` | Pools that hold a PBS datastore, PBS starts after their import and stops before the export |
| `pve_zfs_pbs_units` | `['proxmox-backup', 'proxmox-backup-proxy']` | The PBS units ordered after those pools |
<!-- settings:end -->

Also from group_vars (app_settings.yml): `gatus_zpool_max_pct` (limit per node), `gatus_zpool_stale_max` (seconds before the file counts as stale, 3 x the interval), `gatus_zpool_interval` (check interval).

## Notes

- The unit has to be active for `ExecStop` to run. On a node that already has a pool imported, once per pool: stop what uses it, `zpool export <pool>`, `systemctl start zfs-import@<pool>`. The next reboot then exports on its own (about 40 s instead of minutes)
- A hang like that is in [troubleshooting](../../../docs/troubleshooting.md#proxmox-nodes-install-and-boot)

## Related

- [ADR 0044: pool on one disk](../../../docs/adr/0044-pool-on-one-disk-pbs-on-the-ssd.md)
- [ADR 0027: Gatus](../../../docs/adr/0027-gatus-generated-from-apps-map.md)
