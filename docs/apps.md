# Adding, changing and removing an app

Every app is an entry in `ansible/group_vars/all/apps.yml` plus a folder `ansible/apps/<name>/`. Where each piece goes is in [podman-layout.md](podman-layout.md), the fields in `roles/podman_app/meta/argument_specs.yml`.

## Add an app

1. **The entry** in `apps.yml`:
   - `host`, a free `uid` (the next after the highest, 2000 to 65534), `port`
   - `allow_from`: who may reach the port, usually `[edge, netbird, homepage]`
   - `secrets`: each from a vault key (`vault:`) or a template in the app folder (`template:`)
   - `dirs` for data, with `owner` when the image doesn't run as root and `mode: "0700"` for Postgres
   - `pool` for folders of pve-3's virtiofs shares (`{disk: pool|bay, path, target, ro}`), each container lists the paths it mounts in its own `pool`. The folder has to exist with the right owner: add it to `pve_virtiofs_pool_dirs` or `pve_virtiofs_bay_dirs`. An app that must read or write what OpenCloud keeps there takes `data_uid: ocdata` (and a `container_uid`, mapped onto the shared data user), any other app keeps its own uid on its own folder (Immich's `photos`)
   - `containers`: fully qualified image, a tag. More than one container makes a pod: the main one is named like the app, the rest `<name>-<role>`, databases and caches pin their major and auto-update, only Immich's Postgres gets `auto_update: false`
   - `routes` (the hostname edge serves) and a `homepage` block for the tile
2. **The units** in `ansible/apps/<name>/`: `<container>.container.j2` per container, `<name>.pod.j2` for a pod (ports and `AddHost=` go there). Copy a similar app: single container `vaultwarden`, pod with Postgres `paperless` or `authentik`
   - A `HealthCmd=` the image can run, and a `HealthStartPeriod=` if the first start is slow
   - `AddHost=auth.{{ domain }}:{{ app_sources.edge }}` if it logs in through Authentik
3. **Secrets** into the vault, from `ansible/`: `ansible-vault edit group_vars/all/vault.yml`, and the key with a placeholder in `vault.yml.example`
4. **Config files** in `ansible/apps/<name>/config/`, private ones (logos, anything not for the public repo) in `<private_dir>/apps/<name>/config/`
5. **Backups**: a `pbs_jobs` line in `host_vars/<host>.yml` for its database (`type: sqlite` with `path`, or `type: postgres` with `container`, `data_dir`, `app`), `pbs_exclude` for caches
6. **Order**: a `deploy-app.yml` import with `vars: {app: <name>}` in `playbooks/site.yml`
7. **Check, render, commit**: `just check`. It validates the entry against the schema, the wiring (ports, uids, tiles, pbs jobs, units) and renders the example into `rendered_config/example/<name>/` for review
8. **Deploy**: `just deploy-app <name>`
9. **Edge**: the new route and its DNS rewrite come from `apps.yml`. Edge builds from the default branch every night, or now: `nixos/update.sh edge`
10. **Afterwards**: Gatus and Homepage pick the app up from `apps.yml` on their next deploy (`just deploy-app gatus`, `just deploy-app homepage`). OIDC: a provider and application in Authentik, the client ID and secret into the vault (a public client like OpenCloud's has no secret, see [OpenCloud](#opencloud)). AIDE accept on the host: `ansible-playbook playbooks/aide-accept.yml -l <host>`

What `just deploy-app` does (step 8):

![](img/deploy-app.svg)

## Change an app

- Any change to its entry, units, config or secrets: `just deploy-app <name>`. The role restarts the app only when something changed
- A new image tag: see [updates.md](updates.md#pinned-images)
- A new port or `allow_from`: the deploy adds the new ufw rules and removes the app's stale ones
- Move to another host: stop it, deploy on the new host (new `host:` in `apps.yml`), copy the data with the owner mapping ([troubleshooting](troubleshooting.md#moving-data-between-hosts-or-apps)), start, then remove it from the old host (below)

## Remove an app

The role only builds apps, it has no remove path (`state: absent` is refused). By hand:

1. A last backup: `ssh <host> sudo systemctl start pbs-backup.service`
2. Stop and delete it on the host, as root:
   ```bash
   cd /
   systemctl --user -M svc-<app>@ stop <app>       # or <app>-pod for a pod
   loginctl disable-linger svc-<app>
   userdel -r svc-<app>                            # home with quadlets, images, podman secrets
   grep svc-<app> /etc/subuid /etc/subgid          # nothing left, or remove the line
   rm -rf /srv/apps/<app>
   ufw status numbered                             # delete the app's port rules, highest number first
   ```
   - CIFS (only an app that still uses the fallback): its lines in `/etc/fstab` and `/etc/cifs/<share>.creds`, if no other app on the host uses that share
   - `data_uid`: the extra `svc-<app>:102900:1` line in `/etc/subuid` and `/etc/subgid` goes with the user (`userdel` leaves it, remove it)
3. In the repo: the `apps.yml` entry, `ansible/apps/<name>/`, its `site.yml` import, its `pbs_jobs` and `pbs_exclude` lines, its vault keys (vault and example). `just check` removes its rendered example
4. Edge, Gatus and Homepage follow `apps.yml`: `nixos/update.sh edge` (or the nightly build), `just deploy-app gatus`, `just deploy-app homepage`
5. Semaphore: delete its template, if it had one
6. AIDE accept on the host: `ansible-playbook playbooks/aide-accept.yml -l <host>`

## Retired apps

An app that is removed from `apps.yml` is only in git history, there is no switch for it (an optional-apps mechanism may come later). To bring one back, restore its entry and its `apps/<name>/` folder from the commit before the removal.

- **Nextcloud** went with the move to virtiofs ([ADR 0053](adr/0053-virtiofs-for-pod-3-data.md)): its entry, units, `cloud.` route, Gatus check, Homepage tile, vault keys and Samba share are gone. Its few files are exported before the swap and put into OpenCloud's personal space by hand ([new-hardware](new-hardware.md#phase-c2-pod-3s-data-virtiofs))
- **`cloud.`** is gone with it, nothing points at that name any more. The drive is `drive.` ([OpenCloud](#opencloud))

## Authentik groups

Groups that decide who gets into an app and with which role. Made by hand in Authentik (Directory, Groups), like the providers. An app that maps groups to roles lists them here, so the whole picture is in one place.

| Group | App | Gives | Members |
|---|---|---|---|
| `opencloud-admins` | OpenCloud | `opencloudAdmin`: users, spaces, settings | the admin user |
| `opencloud-space-admins` | OpenCloud | `opencloudSpaceAdmin`: makes and manages spaces | nobody yet |
| `opencloud-users` | OpenCloud | `opencloudUser`: own space, shares | the household |

- A role is mapped from the group by a scope mapping on the provider (OpenCloud: `opencloud roles`). A user in none of an app's groups can't log in there
- One group per role is enough: OpenCloud takes the highest role it finds, the admin needs no second membership in `opencloud-users`
- A new app with roles: its groups as `<app>-<role>`, a line in this table

## OpenCloud

The drive, at `drive.<domain>` ([ADR 0054](adr/0054-opencloud-as-the-drive.md)). One container on pod-3, image `docker.io/opencloudeu/opencloud-rolling` pinned in `apps.yml`.

- **Data**: its own state (idm with the users, NATS, the search index, the thumbnail cache, `opencloud.yaml` with the secrets from `opencloud init`) is on pod-3's disk under `/srv/apps/opencloud` (`data/`, `etc/`). The files are plain folders on virtiofs: the pool's `data/opencloud` is the storage root (`/storage`), the Archive and ISO space roots are bound over `spaces/archive` and `spaces/iso` from the bay (`opencloud_bay_spaces`, `opencloud_bay_binds`). Space folders are `spaces/<lowercase name>`, made by OpenCloud in the UI ([Phase C2 step 6](new-hardware.md#phase-c2-pod-3s-data-virtiofs))
- **Users**: Authentik only, web client. A user is created on the first login. The role comes from the `roles` claim, no claim value, no login. Nobody is shared with before their first login
- **Image**: rolling track (every three weeks), pinned, bumped by hand, `auto_update: false`: every restart rescans the tree (hours with the disks spinning). Read the [release notes](https://docs.opencloud.eu/opencloud_release_notes.html), change `tag` in `apps.yml`, `just deploy-app opencloud`. The compose project keeps its thumbnails in a second container, here they run in the main one
- **Previews** are on, cached under `data/thumbnails` on the SSD. Browsing a folder of photos reads them once and wakes the disk
- **No vault keys**: the public client has no secret and `opencloud init` makes the rest on the first start

### Authentik provider (by hand, like every provider here)

Per the [official guide](https://integrations.goauthentik.io/chat-communication-collaboration/opencloud/), web only (no desktop or mobile clients):

1. Groups `opencloud-admins`, `opencloud-space-admins` and `opencloud-users` ([Authentik groups](#authentik-groups)). A user in none of them can't log in
2. Customization, Property mappings, a scope mapping: name `opencloud roles`, scope name `roles`, expression:

   ```python
   names = [g.name for g in request.user.ak_groups.all()]
   roles = []
   if "opencloud-admins" in names:
       roles.append("opencloudAdmin")
   if "opencloud-space-admins" in names:
       roles.append("opencloudSpaceAdmin")
   if "opencloud-users" in names:
       roles.append("opencloudUser")
   return {"roles": roles}
   ```

   OpenCloud takes the first match in its own order (admin, space admin, user), so a user in several groups gets the highest
3. Applications, New: name OpenCloud, slug `opencloud` (`opencloud_oidc_slug`), provider type OAuth2/OpenID
   - Client type **Public**, client ID `web`
   - Redirect URIs, all `Strict`: `https://drive.<domain>/oidc-callback.html`, `https://drive.<domain>/oidc-silent-redirect.html`, `https://drive.<domain>/`
   - Scopes: `openid`, `profile`, `email` and the mapping `opencloud roles` (`opencloud_oidc_scopes` names the same four)
   - Advanced protocol settings: Logout URI `https://drive.<domain>/backchannel_logout`, method Back-channel
4. Check: `curl -s https://auth.<domain>/application/o/opencloud/.well-known/openid-configuration | grep -c issuer` is not 0. Then the tests: [virtiofs-tests 14](virtiofs-tests.md#14-login-role-mapping-sharing-opencloud-branch)

### WebDAV mounts on ctl-0

ctl-0 mounts the spaces over WebDAV with an app token, not Samba. Nothing in this repo manages ctl-0's mounts (it is the controller, `ctl_base` is for ctl-1), so it is by hand. rclone over davfs2: it runs as the user (no root, no `/etc/davfs2/secrets`), keeps its token obscured in `~/.config/rclone/rclone.conf` outside git, and its write cache copes with large files.

1. In the web UI: account menu, Manage account, App tokens, create one (shown once). Preferences, View options, "Show WebDAV information", then each space's info panel has the WebDAV URL with the space id
2. One remote per space, the token not in the shell history or a file in git:

   ```bash
   read -rs OC_TOKEN
   rclone config create oc-media webdav url='https://drive.<domain>/remote.php/dav/spaces/<space id>/' vendor=other user=<your opencloud username> pass="$OC_TOKEN" --obscure   # check: vendor=other, the flag
   unset OC_TOKEN
   ```

3. `~/.config/systemd/user/oc-media.service` (the same per space, name and path changed), then `systemctl --user enable --now oc-media`:

   ```ini
   [Unit]
   Description=OpenCloud space Media
   After=network-online.target

   [Service]
   Type=notify
   ExecStartPre=/usr/bin/mkdir -p %h/opencloud/media
   ExecStart=/usr/bin/rclone mount oc-media: %h/opencloud/media --vfs-cache-mode writes --dir-cache-time 30s
   ExecStop=/usr/bin/fusermount3 -u %h/opencloud/media
   Restart=on-failure

   [Install]
   WantedBy=default.target
   ```

- Writes go through OpenCloud, so its watcher and the scan see them, unlike a write to the disk behind its back. Don't write to `/mnt/storage` on pve-3 by hand while it runs
- A revoked or expired token shows as 401 in `journalctl --user -u oc-media`: make a new one and `rclone config update oc-media pass=...`

## Jellyfin and pod-3's RAM

Jellyfin has no memory cap, so pod-3's page cache holds the films it reads from the virtiofs share.

- Transcodes: `/cache/transcodes` (Jellyfin's default) is a tmpfs of `jellyfin_transcode_size` (`app_settings.yml`, 6G). It counts against pod-3's RAM, nothing reaches the disk. Check in Jellyfin: Dashboard > Playback > Transcoding, the transcode path must be empty or `/cache/transcodes`, otherwise the tmpfs is not used
- Read-ahead: virtiofs has no `rsize` or `rasize`. The guest's page cache and the host's read-ahead on the pool disk (`pool_read_ahead_kb`, the pool role on pve-3) do the work. With `cache=auto` the guest caches data. If films buffer, test is test 12 in [virtiofs-tests](virtiofs-tests.md)
- Not built: a pre-read on playback start. Jellyfin's webhook plugin sends the item id, not the file path, so a listener would need a Jellyfin API key to look the path up. A later option if films still buffer

Test it:
- Play a film, the Jellyfin dashboard shows direct play or transcode per stream
- `free -h` on pod-3: buff/cache grows while it plays
- `findmnt /srv/data -o OPTIONS` shows `virtiofs` with the `context=`
- Transcode dir, as `svc-jellyfin`: `podman exec jellyfin df -h /cache/transcodes`
