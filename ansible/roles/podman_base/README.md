# podman_base

- What a host needs before its first rootless Podman app: Podman and auto-update with ntfy
- Per-app parts (svc users, subuid ranges, linger, quadlets, secrets, app firewall rules) are `podman_app`'s job

## Runs on

- `pod_vms` (`playbooks/vm-preparation.yml`) and `podman_hosts` (`playbooks/ctl-preparation.yml`), after `roles/vm_base`

## How it works

1. Installs `podman_base_packages` (`vars/<os_family>.yml`): Podman with `crun`, what Debian only recommends for rootless (`passt`, `uidmap`, `dbus-user-session`, `catatonit`), `systemd-container`, `acl`, `jq`, `bsdextrautils` (column), `skopeo` (the versions page needs it). On EL `shadow-utils` brings `newuidmap`, `util-linux` the column tool, and the user dbus is already there
2. `short-name-mode = "enforcing"` in `/etc/containers/registries.conf.d/`: an ambiguous short image name fails instead of picking a registry
3. Group `podman_svc_group` (`svc-apps`) and `/etc/podman-ntfy.env` (root:svc-apps, 0640) with the ntfy URL and token
4. `/usr/local/bin/apps`, the all-apps view (see below)
5. Drop-ins in `/etc/systemd/user/` for every user:
   - `podman-auto-update.timer`: `OnCalendar=` cleared, then `podman_base_auto_update_time`
   - `podman-auto-update.service`: runs the wrapper (`podman_base_wrapper`) instead of `podman auto-update`
6. Removes the old `podman-new-tags` timer, service and script if a host still has them (stat first, then stop, delete, reload)

## The auto-update wrapper

- Runs `podman auto-update --format json` as the svc user, the JSON lands in that user's journal
- Pushes updated units at default priority, rolled back or failed units and a non-zero exit at high priority
- Quiet when nothing changed
- Exits 1 on rolled back / failed, so the unit shows as failed in `systemctl --user`

## The apps helper

- Every app runs rootless as its own user, so `podman ps` as the admin shows none of them
- `apps` (`podman_base_apps_helper`) walks every member of `podman_svc_group`, as root (it re-runs itself through sudo):
  - `apps` / `apps ps`: all containers with user, status and ports
  - `apps logs <app> [args]`: `podman logs` of the app's container, as its svc user (`apps logs gatus --tail 50`)
  - `apps status <app>`: the app's systemd user units

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `podman_base_packages` | see `defaults/main.yml` | Packages installed on a pod host (vars/\<os_family>.yml) |
| `podman_base_ntfy_env` | `/etc/podman-ntfy.env` | Env file with the ntfy settings for the auto-update wrapper |
| `podman_base_wrapper` | `/usr/local/bin/podman-auto-update-ntfy` | Wrapper around podman auto-update that pushes to ntfy |
| `podman_base_apps_helper` | `/usr/local/bin/apps` | The `apps` helper, lists every svc user's containers |
| `podman_base_new_tags` | - | Script that looks for newer tags of pinned images |
| `podman_base_auto_update_time` | `podman_auto_update_time` | OnCalendar of every svc user's podman-auto-update.timer |
| `podman_base_new_tags_time` | - | OnCalendar of the new-tags check |
<!-- settings:end -->

Also from group_vars: `podman_svc_group` (app_settings.yml, shared with `roles/podman_app`), `ntfy_url`, `ntfy_token`, `ntfy_timeout` (shared ntfy settings, with an empty URL nothing is pushed).

## Notes

- `crun`, not `runc`: Docker's `containerd.io` conflicts with Debian's `runc` package
- Loopback is always accepted, so apps on the same VM reach each other's ports (the VM is the trust boundary)
- No firewall here: ufw stays the host firewall on Debian and firewalld on EL (`vm-preparation.yml`), `roles/podman_app` adds each app's rules. firewalld is out on Debian: cloud-init conflicts with it (Debian #1025618, a boot ordering cycle)
- Newer tags of pinned images show on the versions page ([`roles/app_versions`](../app_versions/README.md)), nothing is pushed any more
- Published rootless ports are plain host sockets (pasta), so ufw and firewalld filter them directly. No `DOCKER-USER` workaround

## Related

- [ADR 0021: Podman quadlets instead of Docker](../../../docs/adr/0021-podman-quadlets.md)
- [ADR 0019: ntfy.sh as the single alert channel](../../../docs/adr/0019-ntfy-single-alert-channel.md)
- `podman_app` role (one app)
