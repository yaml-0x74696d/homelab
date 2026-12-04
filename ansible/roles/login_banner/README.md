# login_banner

- fastfetch on every interactive login, cut down to what matters on a server: os, kernel, uptime, load, memory, the disks that count, lan ip, who else is logged in
- Plus status lines: failed units (system and the svc users' user units), pending updates, reboot needed, the last good backup, on the nodes the running guests and quorum, on the podman hosts the running containers, on EL the SELinux mode
- Replaces the motd: the static one is emptied and Debian's dynamic scripts are turned off

## Runs on

- Every host but `appliances` (`playbooks/login-banner.yml`)

## How it works

1. Installs fastfetch (EL: from EPEL, `vm_base` enables it), empties `/etc/motd` and takes the exec bit off the scripts in `/etc/update-motd.d` with `dpkg-statoverride`, so an update doesn't turn them on again
2. The status lines need root (other users' units, `pvecm`) or take too long for a login (package cache). `login-status.timer` runs `/usr/local/sbin/login-status` every `login_banner_interval_min` minutes and `login_banner_boot_delay` after boot. It writes `login_banner_status_file` (`0644`, readable for every user) as `key=value` lines:
   - `failed`: failed system units, plus the failed user units of every `login_banner_svc_prefix` user whose user manager runs (`systemctl --user -M <user>@`)
   - `updates`: from the package cache only, nothing is fetched. Debian: the `Inst` lines of `apt-get -s dist-upgrade` (like `roles/update`), EL: `dnf --cacheonly check-update`. `unknown` without a cache
   - `reboot`: EL `needs-restarting -r`, Debian `/run/reboot-required` or needrestart's kernel and microcode check (Debian writes no reboot-required for a kernel, same test as `roles/node_reboot`)
   - `backup`: last good run of `login_banner_backup_unit`, only where that unit exists. systemd only keeps the last run, so the script keeps the last good one in `/var/lib/login-status/backup-ok`. `never` before the first, `, last run failed` after a failed one
   - `guests` and `quorum`, on the pve nodes: `qm list` and `pct list` running/all, `pvecm status`
   - A check that fails leaves its line out, the rest is still written
3. `/etc/fastfetch/config.jsonc` (the system-wide path, no `-c` needed) is rendered per host: the disk line shows `login_banner_disk_folders`, the nodes get a zpool line (`zpool list`, the zpool module prints nothing there), users come from `loginctl` (Debian 13 writes no utmp, the users module stays empty), and each status line `sed`s its key from the file. A key that isn't there prints nothing, fastfetch then skips the line. The containers line (`pgrep -xc conmon`) and SELinux (`getenforce`) run live, both work without root
4. A status file older than `login_banner_stale_min` (or none) shows up as its own line, so a broken timer doesn't look like a clean host
5. `/etc/profile.d/fastfetch.sh` runs fastfetch on interactive logins only, scp/rsync/sftp stay quiet

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `login_banner_status_file` | `/run/login-status` | File the timer writes and the banner reads, key=value lines |
| `login_banner_interval_min` | `15` | How often the timer writes it, in minutes |
| `login_banner_boot_delay` | `2min` | First run after boot (systemd time span) |
| `login_banner_stale_min` | `login_banner_interval_min * 3` | Older than this many minutes, the banner says the file is stale. 3 x the interval |
| `login_banner_backup_unit` | `pbs-backup.service` | The backup unit whose last good run is shown, only on hosts that have it |
| `login_banner_svc_prefix` | `podman_svc_prefix` | Users with this prefix get their failed user units counted, `podman_svc_prefix` |
| `login_banner_podman_groups` | `[pod_vms, podman_hosts, netbird_server]` | Groups whose hosts run podman, they get the containers line |
| `login_banner_color` | `""` | Color of the keys and the title, a fastfetch color name or an ansi code. Empty follows the logo |
| `login_banner_logo` | `auto` | fastfetch logo type, `auto` is the distro logo |
| `login_banner_disk_folders` | see `defaults/main.yml` | Mount points on the disk line, per host type. A missing one is skipped |
<!-- settings:end -->

Also from group_vars: `podman_svc_prefix`, `pbs_datastore_path`, `storage_pool_host`, `storage_root`, `storage_bay_root`, `samba_shares`, `pod_virtiofs_mounts` (pod-3). `login_banner_text` in `hosts.yml` is the sshd pre-login banner of `vm_base`, not this role.

## Notes

- Disk lines: the nodes show `/`, the SSD (`/mnt/ssd`) and the pool disk, pod-3 `/` and its virtiofs shares, the storage CT `/` and its bind mounts (`storage_root`, the bay shares), the rest `/`. Nothing reads SMART or disk temperatures: that would wake the sleeping bay disks on pve-3
- `login_banner_color` is `#ee0000` as an ansi truecolor code, fastfetch 2.40 takes color names or ansi codes, no hex. `red` is the plain fallback
- Option schema of fastfetch 2.40 (Debian 13, EPEL), no newer options. A user's own `~/.config/fastfetch/config.jsonc` wins over this one
- The config is checked with `fastfetch --config <file>` before it lands, a broken one never replaces the old
- Updates and reboot lag up to one interval behind an upgrade. To refresh by hand: `systemctl start login-status`, then `cat /run/login-status`

## Related

- `pbs` (the backup unit), `update` and `node_reboot` (the same reboot test), `vm_base` (EPEL, `dnf-utils` for `needs-restarting`)
