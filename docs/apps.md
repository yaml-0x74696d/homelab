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
   - Optional, from a compose file ([0062](adr/0062-podlet-drafts-for-new-apps.md) was declined, the helper stays): try the app with compose first, then `just podlet <compose file>` (`--pod` for more than one service) prints quadlet drafts. Port them by hand: ports to `{{ podman_app_entry.port }}`, passwords to `Secret=` and the vault, volumes to `{{ podman_app_dir }}`, health checks and restarts out (the entry and the role's drop-ins do those). Compose is only for trying, the `.j2` units are the source
   - `health_cmd` per container in the entry: a check the image can run (or `healthcheck: false` with the reason). `vital: true` on the entry for checks every minute instead of every 5. In the unit only a `HealthStartPeriod=` if the first start is slow
   - `AddHost=auth.{{ domain }}:{{ app_sources.edge }}` if it logs in through Authentik
3. **Secrets** into the vault, from `ansible/`: `ansible-vault edit group_vars/all/vault.yml`, and the key with a placeholder in `vault.yml.example`
4. **Config files** in `ansible/apps/<name>/config/`, private ones (logos, anything not for the public repo) in `<private_dir>/apps/<name>/config/`
5. **Backups**: a `pbs_jobs` line in `host_vars/<host>.yml` for its database (`type: sqlite` with `path`, or `type: postgres` with `container`, `data_dir`, `app`), `pbs_exclude` for caches
6. **Order**: a `deploy-app.yml` import with `vars: {app: <name>}` in `playbooks/site.yml`
7. **Check, render, commit**: `just check`. It validates the entry against the schema, the wiring (ports, uids, tiles, pbs jobs, units) and renders the example into `rendered_config/example/<name>/` for review
8. **Deploy**: `just deploy-app <name>`
9. **Edge**: the new route and its DNS rewrite come from `apps.yml`. Edge builds from the default branch every night, or now: `nixos/update.sh edge`
10. **Afterwards**: Gatus and Homepage pick the app up from `apps.yml` on their next deploy (`just deploy-app gatus`, `just deploy-app homepage`). OIDC: a provider and application in Authentik ([adding a provider](authentik.md#adding-a-provider)), the client ID and secret into the vault (a public client like OpenCloud's has no secret, see [OpenCloud](#opencloud)). AIDE accept on the host: `ansible-playbook playbooks/aide-accept.yml -l <host>`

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
   loginctl terminate-user svc-<app>               # the user manager outlives the linger, userdel refuses while it runs
   userdel -r svc-<app>                            # home with quadlets, images, podman secrets
   grep svc-<app> /etc/subuid /etc/subgid          # nothing left, or remove the line
   rm -rf /srv/apps/<app>
   ufw status numbered                             # debian: delete the app's port rules, highest number first
   ```
   - EL hosts (pod-3) have firewalld, one rich rule per source: `firewall-cmd --permanent --list-rich-rules | grep -w <port> | while read -r r; do firewall-cmd --permanent --remove-rich-rule "$r"; done; firewall-cmd --reload`
   - CIFS (only an app that still uses the fallback): its lines in `/etc/fstab` and `/etc/cifs/<share>.creds`, if no other app on the host uses that share
   - `data_uid`: the extra `svc-<app>:102900:1` line in `/etc/subuid` and `/etc/subgid` goes with the user (`userdel` leaves it, remove it)
3. In the repo: the `apps.yml` entry, `ansible/apps/<name>/`, its `site.yml` import, its `pbs_jobs` and `pbs_exclude` lines, its vault keys (vault and example). `just check` removes its rendered example
4. Edge, Gatus and Homepage follow `apps.yml`: `nixos/update.sh edge` (or the nightly build), `just deploy-app gatus`, `just deploy-app homepage`
5. Semaphore: delete its template, if it had one
6. AIDE accept on the host: `ansible-playbook playbooks/aide-accept.yml -l <host>`

## Donetick and ntfy

[ADR 0066](adr/0066-donetick-for-household-chores.md). Donetick (`done.<domain>`) is for household chores: a chore repeats from its due date or from when it was done, and can rotate between people. It logs in through Authentik only, ntfy (`ntfy.<domain>`) is LAN only without accounts and carries its reminders. The lab's own alerts stay on ntfy.sh.

- Config: `apps/donetick/config/selfhosted.yaml.j2`, mounted as `/config/selfhosted.yaml` (`DT_ENV=selfhosted`). The secrets in it stay empty, the quadlet sets them as `DT_DATABASE_PASSWORD`, `DT_JWT_SECRET` and `DT_OAUTH2_CLIENT_SECRET` (Donetick reads `DT_` + the yaml path with `_`)
- One household: `single_circle_instance` puts every user into one shared circle, nobody makes or joins circles
- Authentik provider by hand ([adding a provider](authentik.md#adding-a-provider)): slug `donetick`, confidential, redirect URI `https://done.<domain>/auth/oauth2`, scopes `openid`, `profile`, `email`. Bindings: the groups `donetick-admins` and `donetick-users`. Client id and secret go in the vault as `donetick_oidc_id` and `donetick_oidc_secret`
- SSO only: `disable_password_auth` hides the password form, `is_user_creation_disabled` closes sign-up. A user is made on the first SSO login and joins the household circle as a member. `donetick-admins` makes a user circle admin (`admin_groups`, set again on every login), only an admin can set the circle webhook
- Reminders: the circle webhook (Settings, Webhooks, admins only), each user picks it under Custom Notification. Target `https://ntfy.<domain>/<topic>`. The pod pins `ntfy.<domain>` to edge (`AddHost=`)
- API: the eAPI with long-lived tokens (made in the user settings) is the one for scripts and Home Assistant
- ntfy runs without `upstream-base-url`: no relay through ntfy.sh, so no iOS push. Android clients poll or hold a connection

## Parked apps

A parked app isn't deployed, but its files stay in the repo: `apps/<name>/` keeps the unit templates, and its old `apps.yml` entry sits in `apps/<name>/apps-entry.yml`, which nothing loads. To bring one back, paste the entry under `apps:` in `group_vars/all/apps.yml`, add its play to `site.yml` (and its pg_dump line in `host_vars`, if it has a database), put its vault keys back (listed in the file's header), then `just deploy-app <name>`.

- **Vikunja** (`todo.`), parked for Donetick ([ADR 0067](adr/0067-park-vikunja.md)). Its data on pod-3 was removed without a dump. Coming back means a new Authentik provider (slug `vikunja`, redirect URI `https://todo.<domain>/auth/openid/authentik`), webhooks to ntfy per project, events `task.reminder.fired` and `task.overdue`, templated with ntfy's `?template=`

## Docmost: the repo docs as a wiki space

A one-way copy, git stays the source. Edits made in the wiki are lost on the next sync.

- The ZIP: `just wiki-zip` builds `dist/wiki-homelab.zip` from the local clone: README as "Start here", the docs sorted into Operate and Build, the ADRs grouped by status, one page per role README, the generated app and host pages, `docs/img` as attachments. Links that leave the bundle turn into the repo path as code text, nothing points at GitHub. A doc that isn't sorted into a section (`OPERATE`/`BUILD` in `scripts/wiki_zip.py`) is left out, the script names it
- The sync: `playbooks/docs-publish.yml` (Semaphore, daily after repo-pull, together with the docs hub) runs `scripts/wiki_sync.py`. It logs in as a local Docmost user, imports the ZIP into the space `homelab`, waits for the import, then deletes the top-level pages from before. A failed import leaves the old copy. Page links change on every sync
- Docmost's REST API is in the paid edition, so the script uses the endpoints Docmost's own web app calls (`auth/login`, `spaces`, `pages/sidebar-pages`, `pages/import-zip`, `file-tasks/info`, `pages/delete`). A Docmost update can break that: the job fails, nothing is lost
- It talks to the app port on pod-3, past the forward-auth on the route: `ctl-1` is in Docmost's `allow_from`
- Once, by hand: the space Homelab (slug `homelab`), a local user that is a member of the workspace and space admin of Homelab only (permanent delete needs space admin), its login in the vault as `docmost_bot_email` and `docmost_bot_pass`, the Semaphore template `docs-publish`

## Retired apps

An app that is removed from `apps.yml` is only in git history, there is no switch for it (an optional-apps mechanism may come later). To bring one back, restore its entry and its `apps/<name>/` folder from the commit before the removal.

- **Nextcloud** went with the move to virtiofs ([ADR 0053](adr/0053-virtiofs-for-pod-3-data.md)): its entry, units, `cloud.` route, Gatus check, Homepage tile, vault keys and Samba share are gone. Its few files are exported before the swap and put into OpenCloud's personal space by hand ([new-hardware](new-hardware.md#phase-c2-pod-3s-data-virtiofs))
- **`cloud.`** is gone with it, nothing points at that name any more. The drive is `drive.` ([OpenCloud](#opencloud))

## Authentik groups

Moved to [authentik.md](authentik.md#authentik-groups), the one table of groups and roles.

## OpenCloud

The drive, at `drive.<domain>` ([ADR 0054](adr/0054-opencloud-as-the-drive.md)). One container on pod-3, image `docker.io/opencloudeu/opencloud-rolling` pinned in `apps.yml`.

- **Data**: its own state (idm with the users, NATS, the search index, the thumbnail cache, `opencloud.yaml` with the secrets from `opencloud init`) is on pod-3's disk under `/srv/apps/opencloud` (`data/`, `etc/`). The files are plain folders on virtiofs: the pool's `data/opencloud` is the storage root (`/storage`), the Archive and ISO space roots are bound over `spaces/archive` and `spaces/iso` from the bay (`opencloud_bay_spaces`, `opencloud_bay_binds`). Space folders are `spaces/<lowercase name>`, made by OpenCloud in the UI ([Phase C2 step 6](new-hardware.md#phase-c2-pod-3s-data-virtiofs))
- **Users**: Authentik only, web client. A user is created on the first login. The role comes from the `roles` claim, no claim value, no login. Nobody is shared with before their first login
- **Image**: rolling track (every three weeks), pinned, bumped by hand, `auto_update: false`: every restart rescans the tree (hours with the disks spinning). Read the [release notes](https://docs.opencloud.eu/opencloud_release_notes.html), change `tag` in `apps.yml`, `just deploy-app opencloud`. The compose project keeps its thumbnails in a second container, here they run in the main one
- **Previews** are on, cached under `data/thumbnails` on the SSD. Browsing a folder of photos reads them once and wakes the disk
- **No vault keys**: the public client has no secret and `opencloud init` makes the rest on the first start

### Authentik provider (by hand, like every provider here)

The steps are in [authentik.md](authentik.md#opencloud-provider): groups, the `opencloud roles` scope mapping, a public client `web`, bindings, the CORS check. Then the tests: [virtiofs-tests 14](virtiofs-tests.md#14-login-role-mapping-sharing-opencloud-branch)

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
