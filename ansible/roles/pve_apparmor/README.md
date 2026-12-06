# pve_apparmor

- Local rules for apparmor profiles that deny something on a newer PVE kernel
- Today that is chronyd on kernel 7.0.14-31: it can't send to systemd's notify socket or the journal socket, and dies at start with `Could not send notification to $NOTIFY_SOCKET` ([troubleshooting](../../../docs/troubleshooting.md#proxmox-nodes-install-and-boot))
- Run it on every node before the node reboots into a newer kernel. pve-1 and pve-2 run an older one and have newer ones installed

## Runs on

- proxmox (`playbooks/deploy-pve-apparmor.yml`)

## How it works

1. For each profile in `pve_apparmor_local_rules`, the current `/etc/apparmor.d/local/<profile>` is kept in memory, then the file gets the rules, with the reason as a header comment. The shipped profile includes that file
2. Checks the profile still parses (`apparmor_parser -Q -T -K`, nothing is loaded). If it doesn't, the old file is put back (or the new one removed if there was none) and the run fails
3. If a file changed, a handler reloads the profiles with `apparmor_parser -r -T -W`. `-T` matters: without it the cached profile is loaded and nothing changes
4. Then it restarts `pve_apparmor_restart_services` (`chrony`), so they run under the new rules
5. More profiles: another key in `pve_apparmor_local_rules`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pve_apparmor_local_rules` | see `defaults/main.yml` | Profile file name (as in `/etc/apparmor.d`) to `why` (str, goes into the file header) and `rules` (list of str). Written to `/etc/apparmor.d/local/<profile>` |
| `pve_apparmor_restart_services` | `[chrony]` | Services restarted after the profiles are reloaded |
<!-- settings:end -->

## Notes

- Enforce mode stays on. The rules are added, the profile isn't switched to complain
- A rule can go once the shipped profile has it. Delete the key, the local file stays harmless
