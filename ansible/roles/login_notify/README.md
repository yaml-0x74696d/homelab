# login_notify

- Sends an ntfy alert on every SSH and Proxmox web login
- A small watcher daemon reads the journal. PAM isn't touched, so it can't lock anyone out

## Runs on

- proxmox and netbird_server (`playbooks/deploy-login-notify.yml`), sshd logs the `Accepted` lines to the journal on EL too
- Only those two groups. Another group goes into `hosts:` in the playbook (not `all`: haos has no login)

## How it works

1. Installs `/usr/local/sbin/login-notify` (mode `0750`) and `login-notify.service`
2. The script runs `journalctl -f -n0`, so it only follows new journal lines, nothing from before it started
3. It looks for two kinds of lines:

   | Journal line | Alert |
   |---|---|
   | `Accepted … for …` (sshd) | `ssh: <line>` |
   | `pvedaemon[…] successful auth` | `pve web ui: <line>` |

4. The alert is sent with curl to `ntfy_url`, with a bearer token if `ntfy_token` is set
5. The script uses `set -uo pipefail` without `-e`, so a failed curl or a journal hiccup doesn't kill the watcher
6. The service has `Restart=always` and `NoNewPrivileges=yes`
7. A handler restarts the service when the script or the unit changes

## Alert path

- Outbound only: host → ntfy.sh → phone app. Nothing has to be reachable from the internet
- A self-hosted ntfy would stay LAN-only, and instant push on the phone needs a public server
- The `pbs` and `aide` roles send to the same `ntfy_url` / `ntfy_token`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `login_notify_restart_sec` | `10` | seconds before systemd restarts the watcher |
<!-- settings:end -->

Also from group_vars: `ntfy_url`, `ntfy_token`, `ntfy_timeout`, the shared ntfy settings. With an empty URL the daemon runs but stays quiet.

- The match patterns are in `templates/login-notify.sh.j2`

## Notes

- The PVE web match depends on pvedaemon logging `successful auth`. Check it with `journalctl -u pvedaemon | grep -i 'successful auth'`
- The push carries the full journal line (user, source IP), unlike AIDE, which only sends counts

## Related

- [ADR 0019: ntfy.sh as the single alert channel](../../../docs/adr/0019-ntfy-single-alert-channel.md)
- `aide`, `pbs` roles (same ntfy target)
