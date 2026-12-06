# update

- OS updates for the apt and dnf hosts, one host at a time
- Debian: restarts services still running old libraries. EL: lists them. Never reboots
- Re-baselines AIDE after the upgrade, if nothing had changed before it
- Ends with one summary in the terminal and on ntfy

## Runs on

- `playbooks/update.yml`: lxc_containers, then pod_vms, podman_hosts and netbird_server, then proxmox
- Only the hosts `roles/reach` found up in the first play (`<group>:&reachable`)
- Not edge (`system.autoUpgrade` + `nixos/update.sh edge`). The NetBird VM is in it, so the CrowdSec packages from its own repo get updated too, on top of `dnf-automatic` (security only) and its reboot timer

## How it works

1. pve nodes only: `pvecm status` must say `Quorate: Yes`
2. Pauses the `aide-check` timer and waits if a check is running. The timer starts again at the end, also after a failure
3. Checks the AIDE database against the recorded hash (`roles/aide`, `tasks/verify.yml`), then runs `aide --check`
4. Debian: installs `needrestart` if it's missing
5. Debian: `apt dist-upgrade` with autoremove. pve needs dist-upgrade, plain upgrade holds back kernel, qemu and zfs. EL: `dnf upgrade` of everything (not only security, that is what `dnf-automatic` does)
6. Debian: `needrestart -r a` restarts the services on old libraries, then a second run lists what's left. pve nodes: quorum is checked again after the restarts. EL: `needs-restarting -s` lists the services on old libraries and `needs-restarting -r` says if a reboot is due, nothing is restarted
7. Looks for `update_conffile_patterns` in `/etc`: `*.dpkg-dist`, `*.dpkg-new`, `*.ucf-dist` on Debian, `*.rpmnew`, `*.rpmsave` on EL
8. AIDE: if the check in step 3 was clean and packages changed, `aide --update` and the new database is accepted (`roles/aide`, `tasks/accept.yml`)
9. Records the result per host (EL: packages = dnf's Installed lines, stale = `needs-restarting -s`, reboot = `needs-restarting -r` rc 1). The last play prints it and pushes it to ntfy, plus a line per host that was down (`reach_down` from `roles/reach`)

## Reading the summary

- `REBOOT due`: new kernel or microcode, or `/run/reboot-required` (EL: `needs-restarting -r`). `playbooks/reboot.yml` does it, one host at a time ([`roles/node_reboot`](../node_reboot/README.md))
- `stale`: services needrestart doesn't restart on its own (dbus, logind, ...). Reboot or restart by hand
- `new conffiles`: we kept our config (`force-confold`), the package's version sits next to it. Merge by hand, then delete it
- `aide review, was dirty before`: something changed before the upgrade. Not accepted, run `aide-accept.yml` and look first

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `update_cache_valid_time` | `3600` | Seconds before the apt cache is refreshed |
| `update_conffile_dirs` | `[/etc]` | Where to look for new package configs |
| `update_conffile_patterns` | see `defaults/main.yml` | File patterns that count as one (vars/\<os_family>.yml) |
| `update_check_kernel` | `true` | needrestart's kernel check. `false` on the LXCs, they run the node's kernel |
| `update_check_quorum` | `false` | pvecm quorum check, `true` in the pve play |
| `update_quorum_retries` | `6` | Quorum tries after the restarts |
| `update_quorum_delay` | `10` | Seconds between them |
| `update_aide_wait_retries` | `60` | Tries while a daily aide check is running |
| `update_aide_wait_delay` | `30` | Seconds between them |
| `update_ntfy_title` | `homelab updates` | ntfy title |
| `update_ntfy_headers` | see `defaults/main.yml` | Headers for every ntfy push, Title + Bearer `ntfy_token` if set |
| `update_summary_hosts` | see `defaults/main.yml` | Hosts the summary covers, in play order, default lxc_containers + pod_vms + podman_hosts + proxmox |
<!-- settings:end -->

Also from group_vars: `ntfy_url`, `ntfy_token`, `ntfy_timeout`, the shared ntfy settings, an empty URL sends nothing.

## Notes

- Two full AIDE scans per host: a full run takes about 2 hours, most of it on the pve nodes (up to 25 min per scan)
- Ctrl-C skips the step that restarts the `aide-check` timer: `systemctl start aide-check.timer` on that host
- A failed host stops the run and pushes an alert plus the summary of the hosts done so far. The hosts after it aren't touched
- A host that's down at the start doesn't stop the run. It's `DOWN, not updated` and the run exits non-zero
- ntfy only gets counts. Service names and paths stay in the terminal (ntfy.sh is a public relay)

## Related

- [ADR 0024: OS updates through one Ansible run](../../../docs/adr/0024-ansible-run-os-updates.md)
- `reach` role (the first play), `aide` role (the baseline step)
- `tasks/quorum.yml` is an entry point of its own: `roles/node_reboot` waits for quorum with it
