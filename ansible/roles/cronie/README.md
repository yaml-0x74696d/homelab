# cronie

- cronie as the cron daemon
- For host jobs only. Podman auto-update runs on systemd user timers, not cron

## Runs on

- All guests and ctl-1 (`pod_vms`, `podman_hosts`, `lxc_containers`), in `playbooks/base.yml`. Not the pve nodes

## How it works

1. Installs `cronie`
2. Enables `cronie_service` (`cronie`, `crond` on EL)

## Notes

- Jobs live in `/etc/crontab`, `/etc/cron.d/` and user crontabs
- The service is `cronie.service` on Debian, `crond.service` on EL (`vars/<os_family>.yml`)
- Cron output goes to `/var/log/cron` (roles/rsyslog)

## Related

- `rsyslog` role (cron output goes to `/var/log/cron`)
