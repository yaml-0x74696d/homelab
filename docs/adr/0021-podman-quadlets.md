# 21. Podman quadlets instead of Docker

Status: Accepted

Touches: role:podman_app, role:podman_base, group:podman_hosts

## Context

- 25 apps run as Docker Compose stacks through the `docker_app` role ([0002](0002-generic-docker-app-role.md)), all as root under the Docker daemon
- Updates are manual: `:latest` images plus Diun notifications ([0006](0006-latest-images-notify-only.md))
- No compose file needs privileged mode, devices or host networking. The only extra capability is `NET_RAW` for Gatus' pings
- Goal: the lab should run for months without hands-on updates

- Alternatives:
  - Keep Docker + compose (why not: root daemon, no auto-update with rollback)
  - Rootful Podman (why not: no gain over Docker, still root)
  - Kubernetes / k3s (why not: see [0033](0033-no-kubernetes.md))
- Why: I want to be able to leave the homelab alone for a couple of months. I'd rather fix a broken service when I have time than run an unpatched vulnerability

## Decision

Rootless, one user per app:
- Podman, rootless only
- Every app gets its own system user (`svc-<app>`) with its own subuid range and linger turned on
- The UIDs are fixed in the apps map

Apps as quadlets:
- The `podman_app` role renders quadlet units from Jinja templates (`*.container.j2`, `*.pod.j2`)
- Apps with more than one container get one `.pod`: its containers talk over 127.0.0.1, the main one is named like the app, the rest `<app>-<role>`
- One central apps map in `group_vars/all/apps.yml` describes each app: host, uid, units, secrets, dirs, cifs, `allow_from`, routes
- The playbooks stay thin

Updates:
- `AutoUpdate=registry` with a `podman-auto-update.timer` per user, weekly (Sunday 13:00, `podman_base_auto_update_time`) with a random delay
- Every container has a `HealthCmd` and `Notify=healthy`, so an image that starts but doesn't work is rolled back. An image that can't run a check (`scratch`) is marked `healthcheck: false` in the map
- A wrapper around `podman auto-update` (`roles/podman_base`) pushes updated, rolled back and failed units to ntfy. App down/up is Gatus' job, so there is no `OnFailure=`
- A database or cache follows the tag of its major (`16-alpine`, `8-alpine`) and auto-updates like the apps: minor releases keep the data format, and the health check and rollback apply
- A new major stays a tag bump by hand ([updates](../updates.md)). A weekly check (`podman-new-tags`, `roles/podman_base`) lists each image's tags with `skopeo` and pushes newer ones to ntfy
- Immich's database is the exception (`auto_update: false`): its tag pins the extension versions
- Authentik's own tag is pinned to an exact release series: it moves with its release notes, one series at a time via `just deploy authentik` ([updates](../updates.md))

Secrets and access:
- Secrets come from the vault as Podman secrets (`type=env` / `type=mount`), as a value or rendered into a config file, so no `.env` file sits on disk
- Plain config comes from `apps/<name>/config/` into `/srv/apps/<name>/config/`, root-owned and mounted read-only. State lives in the app's other dirs, the only part that needs a backup
- No app gets a container socket, so Diun and docker-proxy are dropped

Storage:
- CIFS mounts use `x-systemd.automount`, so a dropped share is remounted on the next access
- Services that use CIFS paths wait for the share: `ExecStartPre=/usr/bin/ls <path>` (the access triggers the automount), then `ExecStartPre=/usr/bin/findmnt -t cifs <path>`, + `Restart=on-failure` with backoff (an assert never triggers `Restart=`, and autofs alone counts as a mountpoint)
- Jellyfin transcodes on a tmpfs (`jellyfin_transcode_size`) and its media mount has a bigger CIFS read-ahead (`readahead: true`, [0017](0017-smb-shares-to-docker-vms.md)). A pre-read on playback start comes later if films still buffer
- `UserNS=keep-id` maps the container's UID onto `svc-<app>` (gid = uid, on the pod for a pod), and every container then sets `User=`

Hosts:
- The pod VMs (`pod_vms`) run Debian 13, except pod-3 ([0047](0047-pod-3-on-rocky-linux-10.md)), and rootless Podman only, Docker is purged in place (no rebuild)
- A rebuild from tofu stays the disaster path

- Replaces [0002](0002-generic-docker-app-role.md) (`docker_app` role) and [0006](0006-latest-images-notify-only.md) (`:latest` + Diun): every app runs as quadlets + `AutoUpdate`
- Enforced by: `argument_specs` on every deploy, `scripts/check_wiring.py` and ansible-lint in pre-commit (so `just check` and CI)

## Consequences

- Easier: no root daemon, a compromised app stays inside its own user
- Easier: updates and rollbacks happen without manual pulls, and failures land in ntfy
- Easier: systemd owns the start order, the restarts and the mount dependencies

- Harder: rootless apps can't share a container network. App-to-app traffic goes over `<host ip>:<port>`, with a firewall rule for each caller
- Harder: more files per app (one unit per container and pod) instead of one compose file
- Harder: keep-id needs a re-owned copy of every image it runs, so those images take twice the disk (paperless: about 7 GB more)

- Accepted: the transcode tmpfs counts against pod-3's RAM
- Accepted: an update can still break a service between two weekly runs. Health checks and rollback limit the damage, and ntfy reports it
- Accepted: a database update restarts its app with it, Sunday midday, for up to a minute
- Accepted: an in-place purge keeps the VM's history (old packages, cloud-init state) that a rebuild would clear

- Related: [0002](0002-generic-docker-app-role.md), [0006](0006-latest-images-notify-only.md), [0017](0017-smb-shares-to-docker-vms.md) (CIFS mounts), [0024](0024-ansible-run-os-updates.md) (OS updates), [0025](0025-debian-guests-until-x86-64-v3.md) (superseded), [0026](0026-ufw-as-guest-firewall.md) (firewall), [0027](0027-gatus-generated-from-apps-map.md) (gatus), [0031](0031-semaphore-on-a-single-board-computer.md) (Semaphore on ctl-1), [0033](0033-no-kubernetes.md) (why not K8s), [0047](0047-pod-3-on-rocky-linux-10.md) (pod-3 on Rocky Linux), [0048](0048-searxng-egress-through-mullvad.md) (SearXNG egress), [0062](0062-podlet-drafts-for-new-apps.md) (podlet drafts), [0063](0063-sandbox-vm-for-compose-trials.md) (sandbox for compose trials), [0069](0069-kubeadm-cri-o-and-cilium-on-bootc-nodes.md) (tier 0 and 1 move to Kubernetes)
