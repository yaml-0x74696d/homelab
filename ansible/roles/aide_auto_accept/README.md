# aide_auto_accept

- Accepts a host's AIDE changes by itself, but only when installed packages explain every one of them and each verifies clean
- Anything else is left for `aide-accept.yml`, the run output says why
- Doesn't upgrade anything: unattended-upgrades and `update.yml` do that ([ADR 0042](../../../docs/adr/0042-aide-auto-accept-after-package-upgrades.md))

## Runs on

- pod_vms, podman_hosts, proxmox, lxc_containers (`playbooks/aide-auto-accept.yml`), one host at a time, only the hosts `roles/reach` found up
- Semaphore, daily after the check, by hand from the controller. `-l <host>` works
- Debian (dpkg) and EL (rpm), picked by what is on the host. edge (NixOS) is out of scope (`nixos/aide-accept.sh`). The rpm side runs on pod-3 (Rocky 10) and the NetBird VM (Rocky 9)

## How it works

1. Checks the AIDE database against the recorded hash (`roles/aide`, `tasks/verify.yml`), a mismatch stops that host like everywhere else
2. Pauses the `aide-check` timer and waits if a check is running, like `roles/update`. The timer starts again at the end, also after a failure
3. `aide --update`, one scan: report and new database. Exit 0 = nothing changed, done
4. `files/aide-auto-accept-check` runs on the host (`python3 -c`, nothing is left behind) with the report on stdin and `--since` = the accept time from the controller. It answers with json: accept yes or no, the reasons, the packages
5. Yes: `roles/aide`'s `tasks/accept.yml` swaps the database in and writes the new hash and accept time on the controller, the same as `aide-accept.yml`
6. No: nothing is touched, the new database is dropped on the next scan
7. Anything that fails in steps 2 to 5 is recorded as `error` for that host, the run goes on with the others. The last play prints every host that waited or failed with its reasons, pushes counts to ntfy, then fails the run if a host had an error. A day without changes sends nothing

## The rules

The checker takes the paths from the Added, Removed and Changed sections of the report. If they don't add up to the summary counts it refuses. The number of paths doesn't matter, a kernel update is 3000 verified paths; `aide_auto_accept_max_paths` only caps the run time. Every path then has to pass:

1. Changed entries: the report's detailed section is read. Only content and times may differ (checksums, size, block count, mtime, ctime, atime, inode). A change of perm, uid, gid, link target, link count, ACL, xattr or SELinux label refuses the host, also on a directory. A changed path without a detail block refuses too
2. Owned by a package: `dpkg-query -S` / `rpm -qf` (a path through a merged-`/usr` link is retried with its dir resolved). A file in `/var/lib/dpkg/info/<pkg>[:arch].<ext>` belongs to `<pkg>`
3. That package was upgraded since the last accept, or installed since then from a configured repo. Debian: `apt-cache policy` lists the installed version with an origin other than `/var/lib/dpkg/status`. EL can't tell an install from an upgrade, so there every package needs a repo (`dnf repoquery --installed`, not `@commandline`)
4. That package verifies clean: `dpkg --verify <pkg>` / `rpm -V <pkg>`. A package with no md5sums can't be verified, so it fails. A changed conffile counts as not clean, also one we template ourselves
5. A removed file a package still owns is checked like any other path: the package is verified and the missing file fails it. A removed file nobody owns blocks the accept, except inside `aide_auto_accept_removed_trees` (kernel modules, firmware links, `/boot`, `/usr/share/doc`): there an old kernel goes with its package, and the closest dir that is still there needs an upgraded owner
6. A changed directory needs an upgraded owner (and rule 1), its entries are in the report on their own. dpkg's own dirs under `/var/lib/dpkg` only need a package upgraded since the last accept

7. The package db files in `aide_auto_accept_db_files` (dpkg's `status`, `status-old`, `available`) have no owner. They count as explained when at least one package was upgraded or installed from a repo since the last accept, and rule 1 holds (only content or times changed). With no such package the host is refused. They are exact paths. On EL the aide role leaves `/var/lib/rpm` and `/var/lib/dnf` out of the database, so no rpm db files are listed
8. Files a package script writes (`aide_auto_accept_generated`: initramfs, `modules.dep`, `ld.so.cache`, `locale.gen`) have no owner either. Each entry names the packages (globs) that may have written it, and one of them has to be upgraded or installed from a repo since the last accept. Rule 1 holds here too

At least one package has to be verified (or a db file explained), else there is nothing the accept rests on. Without a recorded accept time (`<host>.accepted`, written by every accept) the host is refused: accept it once by hand.

Where "upgraded since" comes from:
- Debian: `/var/log/dpkg.log*`, rotated files included. dpkg writes it for every unpack, so it also catches `dpkg -i` and unattended-upgrades, which apt's `history.log` misses or splits over files. dpkg has no install time of its own, file mtimes under `/var/lib/dpkg/info` are touched too easily
- EL: `INSTALLTIME` in the rpm database. It is a field of the package itself, no log to rotate away, and `dnf history` only knows what dnf did
- Time zero: the accept time on the controller, not the mtime of `aide.db` on the host (root can set that)

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `aide_auto_accept_max_paths` | `20000` | Run time guard, one owner lookup per path. The count itself never blocks |
| `aide_auto_accept_removed_trees` | see `defaults/main.yml` | Regexes (whole path). A removed file nobody owns inside one is explained by an upgraded owner of the closest dir that is still there (an old kernel's tree), anywhere else it blocks. A removed file a package still owns is always checked |
| `aide_auto_accept_ignore` | `[]` | Regexes of paths that need no owner, matched against the whole path. Empty means every path needs one. Add one only when you know what writes it and why it is harmless |
| `aide_auto_accept_db_files` | see `defaults/main.yml` | Exact paths of the package manager's db (dpkg status, status-old, available), explained when a package was upgraded or installed from a repo since the last accept and only content or times changed |
| `aide_auto_accept_generated` | see `defaults/main.yml` | Files a package script writes, no package owns them (initramfs, ld.so.cache, locale.gen). Each is a path regex and globs in `by`: explained when a matching package was upgraded or installed from a repo since the last accept. Rule 1 still holds |
| `aide_auto_accept_wait_retries` | `60` | Tries while a daily aide check is running |
| `aide_auto_accept_wait_delay` | `30` | Seconds between them |
| `aide_auto_accept_hosts` | see `defaults/main.yml` | Hosts the summary covers (lxc_containers, pod_vms, podman_hosts, netbird_server, proxmox) |
| `aide_auto_accept_reason_lines` | `50` | Reasons printed per host |
| `aide_auto_accept_ntfy_title` | `homelab aide` | ntfy title |
| `aide_auto_accept_ntfy_headers` | see `defaults/main.yml` | Headers for the push, the title plus a Bearer token when ntfy_token is set |
<!-- settings:end -->

Also from `roles/aide`: `aide_run_timeout`, `aide_run_poll` (limits for the scan) `aide_checksum_dir` (where the hashes and accept times live) and `aide_report_dir` (the last full report per host, also written by `aide-accept.yml`). From group_vars: `ntfy_url`, `ntfy_token`, `ntfy_timeout` (shared ntfy settings, an empty URL sends nothing).

## Notes

- Generated files go into `aide_auto_accept_generated` with the packages that write them, never into `aide_auto_accept_ignore` just to make the run green: an ignored path is also where something unwanted would hide. A package whose conffile we changed never verifies clean, that host gets `aide-accept.yml`
- Churn that no package explains (logrotate state, apt-listchanges, `/var/backups`, swap, the pi's `/dev`) is excluded in `roles/aide` instead, see `aide_excludes_common` and `aide_excludes_by_group`
- `update.yml` accepts after its own upgrades without this. This run is for what unattended-upgrades changed
- Gatus heartbeat: the `Heartbeat` play pushes `semaphore-aide-auto-accept` (`gatus_semaphore_templates`, template id 35). A host that failed holds it back
- Paths and reasons stay in the run log. ntfy only gets counts (ntfy.sh is a public relay)
- A package installed by hand from a local `.deb` has no repo origin: it waits for `aide-accept.yml`
- Don't schedule it while `update.yml` runs (Saturday 14:00, about two hours): both scan and swap the same database

## Related

- [ADR 0042: AIDE auto-accept after package upgrades](../../../docs/adr/0042-aide-auto-accept-after-package-upgrades.md), [ADR 0009](../../../docs/adr/0009-aide-with-manual-accept.md)
- `roles/aide` (`verify.yml`, `accept.yml`), `playbooks/aide-accept.yml` (manual)
