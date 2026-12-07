# podman_app

- Deploys one rootless Podman app from its entry in `group_vars/all/apps.yml` and its unit templates in `apps/<name>/`
- One user per app (`svc-<name>`), quadlets in that user's `~/.config/containers/systemd/`, data in `/srv/apps/<name>`
- Built: single- and multi-container apps (one pod), secrets, pool shares over virtiofs (and CIFS as the fallback), keep-id or a mapping onto a shared data uid, devices. No per-app `.network` or init containers. The role refuses an entry that needs more

## Runs on

- The app's `host:` from the map, through `playbooks/deploy-app.yml`:
  ```
  ansible-playbook playbooks/deploy-app.yml -e app=gatus
  ```
- Needs `roles/podman_base` on that host first

## How it works

1. Checks the entry: `runtime: podman`, `state: present`, the right host (a `hosts:` entry: no port, routes, tiles or sources), unique container names, one named like the app and the rest `<name>-<role>`, `after`/`binds_to`/`cifs`/`pool` only naming what the entry has, `user` on every container with `container_uid`, a password per CIFS user, `pool` folders on a known disk and plain relative (not in `podman_apps_root`) with an absolute target, a `data_uid` that is in `storage_data_uids` and comes with a `container_uid`, one source per secret, a template per container (+ `<name>.pod.j2` for a pod), known `allow_from` names (single-host apps only)
2. Writes `svc-<name>:<uid*65536>:65536` to `/etc/subuid` and `/etc/subgid` before creating the user, so useradd doesn't add a second range. With `data_uid` a second line `svc-<name>:<data uid>:1` goes in (the first line's regexp leaves it alone). Then checks there are exactly the expected lines, one or two each
3. Creates group + user `svc-<name>` with the map's `uid`: locked password, `nologin`, member of `svc-apps` (may read the ntfy env file) and of each `devices` entry's group on the host (`render` for `/dev/dri/renderD128`, never `root`)
4. Linger, then starts `user@<uid>.service`. A range change on an existing user runs `podman system migrate`
5. Data dir `/srv/apps/<name>` (+ `dirs`), owned by `svc-<name>`. A dir with `owner: <uid>` belongs to that uid inside the container instead (host id `uid*65536 + owner - 1`, with keep-id or `data_uid` see Owner mapping below), and the app dir becomes `0711` so the uid can pass through. With `data_uid` the dirs that belong to `container_uid` are owned by the data uid (numeric) and the app dir is `0711` too
6. Pool shares over virtiofs (`pool`): nothing is mounted here, `pod_virtiofs` did that. Each `pool` entry a container lists becomes a `Volume=<mount of disk>/<path>:<target>[:ro]` in its drop-in and a start gate (below)
7. Pool shares over CIFS (`cifs`, the fallback, no app uses it now): `cifs-utils`, `/etc/cifs/<share>.creds` (root, `0600`, password from `smb_passwords`), an fstab line at `cifs_mount_root/<path>` with `uid`/`gid` = `svc-<name>`, `seal`, `nofail` and `x-systemd.automount` (EL: plus `context=`, see below), then the automount unit started. A changed line unmounts the share so the next access mounts the new options, and restarts the app
8. Unit files for each container:
   - `container.d/10-homelab.conf`: house rules (`Notify=healthy`, `HealthOnFailure=kill`, restart with backoff, start timeout, `WantedBy=default.target`)
   - `<container>.container.d/50-map.conf`: what the map says (image + tag, `AutoUpdate=registry` unless `auto_update: false`, `Pod=`, `UserNS=keep-id` or `UIDMap=`/`GIDMap=` (`data_uid`), `User=`, `StopTimeout=`, the health checks from `health_cmd` (`HealthCmd=`, `HealthInterval=` by `vital`, a `HealthStartupCmd=` until the first success) or `Notify=false` + `HealthOnFailure=none` for `healthcheck: false`, `NoNewPrivileges=`, caps, `ReadOnly=`, `AddDevice=` + `GroupAdd=keep-groups`, `Requires=` + `After=` for `after`, `BindsTo=` + `After=` for `binds_to`, the `Volume=` lines of `pool`, the mount gates for `cifs` and `pool`)
   - `<container>.container`: rendered from `apps/<name>/<container>.container.j2` (volumes, ports, env, health)
   - a pod also gets `<name>.pod` from `apps/<name>/<name>.pod.j2` (ports, `AddHost=`) and `<name>.pod.d/50-map.conf` (`PodName=`, `UserNS=keep-id` or `UIDMap=`/`GIDMap=`)
9. Config: `apps/<name>/config/` mirrored to `/srv/apps/<name>/config/`, `*.j2` rendered, the rest copied, files gone from the repo removed. With `private_dir` set (in `private.yml`), `<private_dir>/apps/<name>/config/` lays over it: plain files, no templates, a file there replaces the public one with the same path and is never shown in `--diff`. A set `private_dir` without `apps/` fails the deploy, a silent public-only run would drop the private files as stale. Owned by root and world-readable (worker uids land on subuids), so the app can't rewrite it; units mount it `:ro`, without `:Z` (rootless podman can't relabel a root-owned file). On SELinux hosts the files get `setype: container_file_t` instead, so a container reads them; a `restorecon` resets it until the next deploy. A change restarts the app
10. Firewall: one rule per port and `allow_from` source. Debian: ufw rules with the comment `podman <app>`, stale ones dropped by that comment. EL: firewalld rich rules (`rule family="ipv4" source address=... port ... accept`). A rich rule has no comment, so stale ones are found by port: a rule on one of the app's ports that is no longer wanted is dropped. Rules on a port the app no longer uses stay
11. Podman secrets as the user: the value from the vault variable or the rendered template, replaced only when the content differs (`podman secret inspect --showsecret`)
11. Pulls the images as the user (so a pull never eats the start timeout), reloads + restarts on unit changes (a pod as a whole, `<name>-pod.service`), starts the units
12. Enables the user's `podman-auto-update.timer` (schedule + ntfy wrapper from `roles/podman_base`), then `podman image prune -af`: every image the app doesn't run goes, old tags too. Each app has its own user, so this never touches another app's images

## The apps.yml entry

Full schema with defaults: `meta/argument_specs.yml`.

```yaml
apps:
  gatus:
    host: pod-2
    uid: 2010                     # svc-gatus, subuid range 2010*65536
    port: 3001
    allow_from: [edge, netbird, homepage, pod-1, pod-3]   # names from app_sources, or another app
    secrets:
      - name: gatus-config        # rendered from apps/gatus/config.yaml.j2
        template: config.yaml.j2
    dirs:
      - path: data
    containers:
      - name: gatus               # apps/gatus/gatus.container.j2
        image: ghcr.io/twin/gatus
        tag: stable
        healthcheck: false        # scratch image, nothing to run a check with
        add_caps: [NET_RAW]       # runs as root in the container, so pings use raw sockets
    routes:
      - host: status              # read by edge and gatus, not by this role
        middlewares: [authentik]
```

An app with more than one container runs as one pod:

```yaml
  paperless:
    host: pod-3
    uid: 2100
    port: 8083
    allow_from: [edge, netbird, homepage]
    secrets:
      - name: paperless-db-pass
        vault: paperless_db_pass
    container_uid: 1000           # the image drops to 1000
    data_uid: ocdata              # 1000 is the shared data user on the host: UIDMap=+1000:@102900:1, not keep-id
    dirs:
      - path: data
      - path: database
        owner: 70                 # postgres in the alpine image
        mode: "0700"              # initdb sets it, 0750 would flip back each run
    pool:
      - {disk: pool, path: paperless, target: /usr/src/paperless/media}   # /srv/data/paperless on the pod VM
    containers:
      - name: paperless           # the main one is named like the app (apps logs paperless)
        image: ghcr.io/paperless-ngx/paperless-ngx
        tag: latest
        user: "0:0"               # s6 starts as root, then drops to USERMAP_UID
        after: [paperless-db, paperless-redis]
        pool: [paperless]         # gets the Volume=, waits for the share
      - name: paperless-db
        image: docker.io/library/postgres
        tag: 16-alpine
        user: "70:70"
      - name: paperless-redis
        image: docker.io/library/redis
        tag: 8-alpine
        user: "999:1000"
    routes:
      - host: paperless
```

(trimmed: more secrets, two more containers, the homepage tile)

- A pod shares one network: the containers reach each other on `127.0.0.1:<port>`, not by name. `PublishPort=` and `AddHost=` go in `apps/<name>/<name>.pod.j2`, podman refuses them on a pod's container (`scripts/check_wiring.py` checks that)
- `after` waits for the other container's health (`Notify=healthy`), like compose's `service_healthy`. `Requires=` also stops and restarts it with that container
- `binds_to` is `after` for a container that must not outlive the other one: `BindsTo=` also stops it when the other crashes or restarts on its own (searxng and its VPN container, so it never runs while the tunnel's firewall is down).
- `container_uid` sets `UserNS=keep-id:uid=<n>,gid=<n>`, on the pod for a pod. That uid is then `svc-<name>` on the host, so it owns the data dirs without `owner` and the CIFS files. A `dirs` owner below it maps to `uid*65536 + owner`, above it to `uid*65536 + owner - 1` (not so with `data_uid`, see Owner mapping)
- `data_uid: ocdata` replaces keep-id: `container_uid` is the host's shared data user (`storage_data_uids`, 102900), `UIDMap=+<c>:@102900:1` and `GIDMap=` map it, the extra subuid/subgid line allows it, and podman fills the other container ids in around it. Files that container uid writes belong to ocdata on the disk, for every app that maps it. `svc-<name>` itself isn't in the container then
- Keep-id makes `svc-<name>`'s uid the default user, so every container states its `user` (root for images that drop privileges themselves)
- `cifs` mounts the share on the host, the unit template bind-mounts `cifs_mount_root/<path>`. A container listing the path in its own `cifs` waits for it: `ExecStartPre=` `ls` (triggers the automount), then `findmnt -t cifs`, with `Restart=` retrying
- `pool` entries are folders of pve-3's virtiofs shares (`disk: pool` = `/srv/data`, `bay` = `/srv/archive`, `storage_virtiofs_mounts`) with `target` and `ro`. A container listing the path in its own `pool` gets the `Volume=` and waits for its disk: `ExecStartPre=` `findmnt -t virtiofs <mount>`, then `test -e <mount>/.pool-ok` (the marker `pve_virtiofs` writes on the real disk only, so a stub dir under a missing disk fails it), with `Restart=` retrying. A user unit can't `RequiresMountsFor` a system mount. Never `:z` or `:Z` on these volumes
- `devices` adds `AddDevice=` and `GroupAdd=keep-groups`, and puts `svc-<name>` in the device's group on the host (not root's, `/dev/net/tun` is world-accessible)
- `ShmSize=`, `Tmpfs=`, `Exec=` are plain unit keys: they go in the template, not the map. In a pod `ShmSize=` goes in the pod template (one IPC namespace)
- `hosts: [a, b]` instead of `host:` runs one copy on each host (cloudflare-ddns). Only for apps nothing reaches: no port, routes, homepage or `allow_from`, those resolve the app to one host
- Config vs secrets: anything secret goes in `secrets:` (a podman secret), plain config and static files in `apps/<name>/config/`
- A secret's `Secret=` line (env or mount, target) is in the app's unit template, the map only says where the value comes from
- `allow_from` names resolve through `app_sources` (`group_vars/all/app_settings.yml`), an app name to its host's IP

## Owner mapping

Copying data into a rootless app: the files need the owner the container sees, in host ids.

- Without `container_uid` (no keep-id): container root is `svc-<app>`, container uid `n` is `S + n - 1`
- With `container_uid: c`: `c` is `svc-<app>`, `n < c` is `S + n`, `n > c` is `S + n - 1`
- `S` is the svc user's subuid start: `uid × 65536` (`grep svc-<app> /etc/subuid`)
- Check the real owners of the source first: `sudo find <dir> -printf "%u:%g\n" | sort | uniq -c`
- With `data_uid` (`UIDMap=+c:@102900:1`): podman sorts the subuid ranges by host id, so the data line comes ahead of the svc range and the `+` fill starts at the svc user itself. `0` is `svc-<app>`, `0 < n < c` is `S + n - 1`, `n > c` is `S + n - 2`, `c` is the data user's host uid (102900). `podman_app_dir_owner` follows this
- Check: the shift comes from reading podman's `fillIDMap` and containers/storage, not from a run. `docs/virtiofs-tests.md` test 3 shows the real ids, and Postgres (70) is the case that decides
- Example, Authentik (keep-id, uid 2170, `S` = 142213120): postgres 70 → 142213189, authentik 1000 → 142214119
- Example, Paperless (`data_uid`, uid 2100, `S` = 137625600): postgres 70 → 137625669, not 137625670

## Rendered for review

`rendered_config/example/` has every Podman app as this role writes it, filled in with the example values: `<app>.container`, `container.d/10-homelab.conf`, `<app>.container.d/50-map.conf`, `config/` and `secrets/<name>` (what each podman secret holds). Vault values show as `<vault:name>`.

`just render` (`scripts/render_podman.sh example`) rebuilds it from a copy of the repo with the example files in place: `playbooks/render-podman.yml` runs `tasks/render.yml`, the same templates and vars as `main.yml`, without touching a host. CI fails when it's stale.

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `podman_app_name` | `""` | The app's key in apps.yml, also the name of apps/\<name>/ and svc-\<name>. Set by deploy-app.yml |
| `podman_app_entry` | `{}` | The app's entry in apps.yml. Set by deploy-app.yml |
| `podman_app_private_dir` | see `defaults/main.yml` | Root of the private config overlay. Default `$HOMELAB_PRIVATE_DIR`, else `private_dir`. Semaphore sets the env var to its mount of ctl-1's copy (roles/ctl_base). empty = none |
| `podman_app_pool_mounts` | `storage_virtiofs_mounts` | Where the guest mounts each virtiofs disk (pool, bay), `storage_virtiofs_mounts` |
| `podman_app_pool_marker` | `storage_data_marker` | File in each share's root that the start gate needs, `storage_data_marker` |
| `podman_app_data_uids` | `storage_data_uids` | Names of the shared data users and their host uids, `storage_data_uids` |
| `podman_app_cifs_vers` | `3.1.1` | SMB dialect of the pool mounts |
| `podman_app_cifs_seal` | `true` | Add seal to the mount options (SMB3 encryption) |
| `podman_app_cifs_creds_dir` | `/etc/cifs` | Folder of the root-only \<share>.creds files |
| `podman_app_cifs_context` | `system_u:object_r:container_file_t:s0` | EL, SELinux context= of every pool mount, so containers can use it without a relabel |
| `podman_app_user` | `{{ podman_svc_prefix }}{{ podman_app_name }}` | built from the name, not meant to be set |
| `podman_app_home` | `/home/{{ podman_app_user }}` | built from the name, not meant to be set |
| `podman_app_dir` | `{{ podman_apps_root }}/{{ podman_app_name }}` | built from the name, not meant to be set |
| `podman_app_src` | `{{ playbook_dir }}/../apps/{{ podman_app_name }}` | built from the name, not meant to be set |
| `podman_app_quadlet_dir` | `{{ podman_app_home }}/.config/containers/systemd` | built from the name, not meant to be set |
| `podman_app_config_public` | see `defaults/main.yml` | apps/\<name>/config/ as filetree items (path relative, src, state, root), empty when the app has none |
| `podman_app_private_src` | see `defaults/main.yml` | built from the name, not meant to be set |
| `podman_app_config_private` | see `defaults/main.yml` | private config items, built from the name, not meant to be set |
| `podman_app_config_own` | see `defaults/main.yml` | the public items the overlay doesn't replace, then everything |
| `podman_app_config` | `podman_app_config_own + podman_app_config_private` | config file list, built from the name, not meant to be set |
| `podman_app_render_dir` | `""` | render.yml only (playbooks/render-podman.yml): one folder per app goes here |
| `podman_app_subid_count` | `65536` | subuid range = uid * count, so ranges never overlap while uids stay unique |
| `podman_app_start_timeout` | `5min` | TimeoutStartSec= when the entry has no start_timeout, covers health start, images are pulled before |
| `podman_app_stop_timeout` | `10` | StopTimeout= in seconds when a container has no stop_timeout, podman's own default |
| `podman_app_health_interval` | `5min` | HealthInterval= of every container with a check |
| `podman_app_health_interval_vital` | `1min` | HealthInterval= for an entry with vital: true |
| `podman_app_health_startup_interval` | `5s` | the startup check until the first success, Notify=healthy waits for it |
| `podman_app_restart_sec` | `30s` | retry forever with backoff (mount gate, crash loops), silent |
| `podman_app_restart_steps` | `5` | retry forever with backoff: steps |
| `podman_app_restart_max_delay` | `10min` | retry forever with backoff: longest delay |
| `podman_app_data_id` | see `defaults/main.yml` | built from the entry, not meant to be set |
| `podman_app_pod` | `podman_app_entry.containers \| default([]) \| length > 1` | more than one container = one pod: apps/\<name>/\<name>.pod.j2, \<name>-pod.service |
<!-- settings:end -->

Also from group_vars: `podman_apps_root` (`/srv/apps`, data dirs, backed up by `roles/pbs`), `cifs_mount_root` (`/srv`, where the cifs shares are mounted), `storage_virtiofs_mounts`, `storage_data_marker` and `storage_data_uids` (`storage.yml`), `storage_ip` (CT 300, the Samba server), `podman_svc_prefix` (`svc-`) and `podman_svc_group` (`svc-apps`), shared with `roles/podman_base` and the aide excludes.

## Notes

- Unit file rules (drop-in order, health checks, no end-of-line comments): [podman-layout](../../../docs/podman-layout.md#which-unit-file-wins)
- The tasks that need the svc user skip in `--check` until the user exists

## Related

- [ADR 0021: Podman quadlets instead of Docker](../../../docs/adr/0021-podman-quadlets.md)
- [ADR 0026: ufw as the guest firewall, also for Podman](../../../docs/adr/0026-ufw-as-guest-firewall.md)
- [podman-layout](../../../docs/podman-layout.md): where the files land and which unit file wins
- `podman_base` role (once per host)
