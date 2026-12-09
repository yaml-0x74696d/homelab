# 42. AIDE accepts package upgrades by itself, after checking them

Status: Accepted

Touches: role:aide_auto_accept, playbook:aide-auto-accept.yml, role:aide

## Context

- The pod VMs, ctl-1 and the LXCs install security updates on their own (unattended-upgrades, [0024](0024-ansible-run-os-updates.md)). Every one of them makes the next AIDE check alert, and every alert needs an `aide-accept.yml` run by hand
- `update.yml` accepts after its own upgrades, but only for a run it started itself. It doesn't see what unattended-upgrades changed in between
- Accepting without looking makes the alert worth nothing, accepting everything by hand makes me stop reading them

- Alternatives:
  - Keep accepting by hand (why not: most alerts are a package upgrade, I accept them without reading the paths)
  - Updates only through `update.yml`, unattended-upgrades off (why not: security fixes then wait for Saturday, and the hosts only update while the runner and every node are up)
  - `aide_accept=yes` on a schedule (why not: it takes whatever changed, a planted file as well)
  - Accept only what the package database explains and verifies (chosen)
- Why: an upgrade changes files a package owns, a break-in mostly changes files no package knows about

## Decision

The setup:
- `playbooks/aide-auto-accept.yml` with `roles/aide_auto_accept`, a Semaphore template that runs daily at `aide_auto_accept_time`, after the check and clear of the Saturday update. The template is made by hand like the others ([0031](0031-semaphore-on-a-single-board-computer.md)). The NixOS VMs aren't covered
- Per host, one at a time: hash check, the daily check timer paused, one `aide --update`, then a checker on the host reads the report. A host that errors is recorded and the run goes on, then ends red
- The host is accepted only if every changed path is owned by a package (`dpkg -S`, `rpm -qf`), that package was upgraded since the last accept (`dpkg.log`, `INSTALLTIME` in rpm) or installed since then from a configured repo, and it verifies clean (`dpkg --verify`, `rpm -V`, a changed conffile is not clean)
- `dpkg --verify` only knows checksums, so the report's detailed section is read as well: only content and times may differ, a changed perm, owner, link, ACL or xattr refuses the host
- The time zero is the accept time the controller records next to the hash, not a file time on the host
- dpkg's own db files (`status`, `status-old`, `available`) have no owner: they count as explained when a package was upgraded or installed from a repo since the last accept and only content or times changed
- A removed file that a package still owns fails its verify. A removed file nobody owns blocks the accept, except inside `aide_auto_accept_removed_trees` (kernel modules and firmware links, `/boot`, `/usr/share/doc`): there the closest dir that is still there needs an upgraded owner, so an old kernel can go with its package
- Files a package script writes have no owner (initramfs, `modules.dep`, `ld.so.cache`, `locale.gen`): `aide_auto_accept_generated` names the packages that may write each one, and one of them has to be upgraded or installed from a repo since the last accept. The attribute rule still applies
- The number of paths doesn't block, a kernel update is 3000 verified paths. `aide_auto_accept_max_paths` only caps the run time. A report that doesn't match its own counts never passes
- Churn no package explains (logrotate state, apt-listchanges, `/var/backups`, a swap file) is left out of the database in `roles/aide`, not explained here
- The full report of every run lands on the controller (`aide_report_dir`), the manual `aide-accept.yml` writes it too
- One failed rule leaves the host as it is for `aide-accept.yml`. The run lists the reasons, ntfy gets counts
- The swap is the existing one: `roles/aide`'s `accept.yml`, same hash on the controller ([0009](0009-aide-with-manual-accept.md))

- Enforced by: `roles/aide_auto_accept` (the checker in `files/`) and the hash compare in `roles/aide` before every accept

## Consequences

- Easier: the alerts that are left are the ones nothing explains
- Easier: unattended-upgrades stays as it is, security fixes still land the same day

- Harder: hosts whose packages have conffiles we template (ssh, chrony, rsyslog) never verify clean, their upgrades stay a manual accept
- Harder: a generated file missing from `aide_auto_accept_generated` (a new `.pyc`, ca-certificates links) still blocks the accept, the list grows by hand

- Accepted: the proof is the host's own package database and logs. Root on the host can fake `dpkg` and `rpm` output, or write a package into the database and log. That is the same trust as the rest of AIDE: root on the host can also change the files it checks, only the database hash is held outside
- Accepted: a package installed from a configured repo counts like an upgrade. A repo origin is what `apt-cache policy` says, so a malicious package in a repo we already trust passes as well
- Accepted: on an upgrade day a manipulation of dpkg's `status` slips through, it only has to show content and time changes next to a real upgrade
- Accepted: the same holds for the generated files. `ld.so.cache` and the initrd count as explained after any upgrade (`*`), they are rebuilt by so many packages that a narrower list would never match
- Accepted: inside the removed trees a deleted file nobody owns passes when its dir's owner was upgraded. Deleting is rarely what an attacker does there, adding and changing stay checked
- Accepted: the first run on a host has no accept time and waits for one manual accept
- Accepted: the daily run scans every host once more, up to 25 minutes on a PVE node

- Related: [0009](0009-aide-with-manual-accept.md) (AIDE), [0024](0024-ansible-run-os-updates.md) (updates), [0031](0031-semaphore-on-a-single-board-computer.md) (schedules)
