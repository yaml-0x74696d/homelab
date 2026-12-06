# ctl_base

- What ctl-1 needs on top of `vm_base` + `podman_base`: static address, ufw, the git clone Semaphore runs from, a copy of the private overlay dir, and the controller tools for work from outside (jumpbox, [ADR 0061](../../../docs/adr/0061-ctl-1-as-the-remote-jumpbox.md))
- ctl-1 is a single-board computer on a Debian-based arm64 OS (trixie) outside the cluster, always on, running the Semaphore app (`apps/semaphore`)

## Runs on

- `podman_hosts` (ctl-1), in `playbooks/ctl-preparation.yml`

## How it works

1. Static address: a NetworkManager keyfile (`ctl_base_connection`) with address, gateway and DNS. With it in place NetworkManager doesn't create its in-memory "Wired connection 1". Never reloaded, so the address changes at the next boot
2. DNS is the gateway only: the hosts are reached by IP, and `auth.<domain>` is pinned in the quadlet (`AddHost=`)
3. ufw: deny in, ssh rate-limited from the LAN, node-exporter from Prometheus only, Syncthing (`syncthing_port`) from the LAN. Semaphore's port comes from `podman_app` (`allow_from`)
4. The clone: `ctl-preparation.yml` clones once, after that `playbooks/repo-pull.yml` pulls (a Semaphore template). Semaphore's vault password lives in its key store. The jumpbox has its own clone (point 11)
5. Private files: `vault.yml` (encrypted) and `private.yml` are gitignored. Syncthing keeps them in `ctl_base_vars_dir` (folder `homelab-vars`, ctl-0's `~/homelab-sync/vars`), the clone links to them. `-t private-files` sets the links once the folder is synced, and stops when it isn't ([ADR 0061](../../../docs/adr/0061-ctl-1-as-the-remote-jumpbox.md)). The vars dir sits in the private dir, so Semaphore has it mounted at the same path
6. Private dir: the controller's `<private_dir>/apps` (the app roles' config overlays) syncs both ways with `<ctl_base_private_dir>/apps` through Syncthing, deletions included. Only `apps/`: `private_dir` also holds the vault password, keys and tofu state, which stay on the controller. So a Semaphore deploy lays the same private files over the public ones and doesn't drop them as stale. The quadlet mounts it read-only at the same path and sets `HOMELAB_PRIVATE_DIR` to it: `private.yml`'s `~/...` would expand to the container user's home there, `podman_app` reads the env var first
7. Vault password: `ansible.cfg`'s `vault_password_file` has to exist, so the clone gets a `dummy` one (`ctl_base_vault_pass_dummy`), like CI. Ansible tries every vault secret, the real one comes from Semaphore's key store. Every template needs that key set, a new one too, or its run stops at the first vault value
8. Owner: the clone, the private files and the overlay copy belong to `admin_user` (`ansible_become: false` on those tasks, the inventory's become would beat the keyword). Root only sets the ACLs
9. Checkout access: the home dir gets `g:<svc-semaphore gid>:x`, the clone and the private dir `rX` plus a default ACL that covers later pulls. The `rX` pass reruns with `-t private-files`. Syncthing runs with `ignorePerms`, so it never touches the mask. Set by gid, so it works before the group exists. In the rootless container that gid is gid 0, which the image's `semaphore` user runs as
10. AIDE hashes: Semaphore keeps them in its own rw dir (`/srv/apps/semaphore/aide`, `AIDE_CHECKSUM_DIR` in the quadlet, passed to tasks through `SEMAPHORE_FORWARDED_ENV_VARS`), the reference for every host. Syncthing keeps it and ctl-0's `ansible/aide` the same, both ways: an accept on either side reaches the other within seconds. The ACLs give `admin_user` (Syncthing) and Semaphore's container user (`ctl_base_semaphore_uid`) write access

11. Jumpbox (`tasks/jumpbox.yml`, tag `jumpbox`): ansible, just, pre-commit, jq and tofu, a work clone at `ctl_base_work_dir` pushed over ssh, gpg-agent as the ssh agent with the TTLs, a script that decrypts the vault password for ansible, ssh host names from the inventory and a third Syncthing folder for the tofu files. The key and the encrypted vault password are made by hand: [docs/jumpbox.md](../../../docs/jumpbox.md)

## First setup, by hand

1. Flash a Debian trixie arm64 image: hostname `ctl-1`, user `admin_user` with the vault's `sudo_pass`, ssh on
2. From the controller, the key and a first run on the DHCP address:
   ```
   ssh-copy-id <admin_user>@<dhcp ip>
   ansible-playbook playbooks/ctl-preparation.yml -e ansible_host=<dhcp ip>
   ```
   Then reboot ctl-1: it comes back on `ctl1_ip`. `vm_base` turns password logins off
3. `base.yml -l ctl-1`, then `deploy-app.yml -e app=semaphore`
4. `ctl-preparation.yml` clones `ctl_base_repo_url` (branch `ctl_base_repo_version`), links the gitignored `ctl_base_private_files` to the synced vars and sets up Syncthing (below)
5. AIDE hashes and overlays: Syncthing brings them over once ctl-0 is paired (below)

## Syncthing with ctl-0

ctl-1's side is this role (`tasks/syncthing.yml`, tag `syncthing`): the Debian package as `syncthing@<admin_user>`, LAN only (no global discovery, relays, NAT traversal or usage reports), GUI and API on `127.0.0.1:8384`. Four folders, both send and receive:

| Folder id | ctl-1 | ctl-0 |
|---|---|---|
| `homelab-aide` | `/srv/apps/semaphore/aide` | `~/homelab-sync/aide` (`ansible/aide` links here) |
| `homelab-private` | `<ctl_base_private_dir>/apps` | `~/homelab-sync/apps` (`private_dir`) |
| `homelab-tofu` | `ctl_base_tofu_sync_dir` | `~/homelab-sync/tofu` (`TOFU_SYNC_DIR`), gpg -c copies only |
| `homelab-vars` | `ctl_base_vars_dir` | `~/homelab-sync/vars`, vault.yml (encrypted) and private.yml |

On ctl-0 both folders live in `~/homelab-sync`, outside the secure storage: Syncthing never touches the folder with the vault password, keys and tofu state. A daily rsync on ctl-0 copies the folder into the secure storage, one way (step 8). `private_dir` points at it, `ansible/aide` is a symlink into it.

ctl-0 by hand, once:
1. `mkdir -p ~/homelab-sync/{apps,aide}`, move the overlays and hashes in, `private_dir: ~/homelab-sync` in `private.yml`, `ln -sfn ~/homelab-sync/aide ~/homelab/ansible/aide`
2. `sudo pacman -S syncthing`, then `systemctl --user enable --now syncthing`
3. `syncthing device-id` (2.x, `--device-id` on 1.x) into `private.yml` as `syncthing_ctl0_id`, then `ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t syncthing`, and after step 6 `-t private-files`
4. GUI on `http://127.0.0.1:8384`, Settings → Connections: global discovery, local discovery, relays and NAT traversal off
5. Add device: ctl-1's id (`ssh ctl-1 syncthing --device-id`, Debian ships 1.x), address `tcp://<ctl1_ip>:22000`
6. Accept the two folders ctl-1 offers, with the paths from the table, "Ignore Permissions" on. On `homelab-aide`: File Versioning → Simple, so every overwritten hash stays in `.stversions` ([ADR 0039](../../../docs/adr/0039-syncthing-between-ctl-0-and-ctl-1.md))
7. `.stignore` with `.git` in `<private_dir>/apps`, Syncthing never syncs that file itself
8. The off-site copy: `cp ansible/roles/ctl_base/files/ctl-0/homelab-sync-copy.{service,timer} ~/.config/systemd/user/`, `~/.config/homelab-sync-copy.env` with `SYNC_COPY_DEST=<secure storage>/homelab/sync-copy`, then `systemctl --user enable --now homelab-sync-copy.timer`. Daily at 21:00, rsync mirrors `~/homelab-sync` into `<secure storage>/homelab/sync-copy`, one way, without Syncthing's own files. The secure storage keeps the versions

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `ctl_base_iface` | `eth0` | The LAN interface |
| `ctl_base_connection` | `lan` | NetworkManager profile name |
| `ctl_base_ip` | `ctl1_ip` | Static address, prefix from lan_cidr |
| `ctl_base_dns` | `['{{ gateway_ip }}']` | Resolvers in the profile, internet names only |
| `ctl_base_repo_dir` | `semaphore_repo_dir` | Git clone Semaphore runs from (`/home/<admin_user>/homelab`) |
| `ctl_base_repo_url` | `semaphore_repo_url` | Repo to clone |
| `ctl_base_repo_version` | `semaphore_repo_version` | Branch of the first clone, repo-pull.yml keeps following it |
| `ctl_base_repo_gid` | `apps['semaphore'].uid` | Gid that may read the repo (svc-semaphore's) |
| `ctl_base_private_files` | see `defaults/main.yml` | Gitignored files copied from the controller's checkout, relative to the repo root |
| `ctl_base_private_dir` | `semaphore_private_dir` | ctl-1's copy of private_dir (`/home/<admin_user>/homelab-private`), readable by svc-semaphore, mounted into semaphore at the same path |
| `ctl_base_private_excludes` | `[.git]` | Patterns syncthing ignores in the overlays (.stignore) |
| `ctl_base_syncthing_peer_id` | `syncthing_ctl0_id \| default('')` | ctl-0's syncthing device id from private.yml. empty = syncthing runs without a device or folders |
| `ctl_base_syncthing_home` | `/home/{{ admin_user }}/.local/state/syncthing` | Syncthing's state dir for the admin user, holds config.xml with the api key |
| `ctl_base_syncthing_api` | `http://127.0.0.1:8384/rest` | Syncthing's rest api on ctl-1, localhost only |
| `ctl_base_syncthing_start_timeout` | `60` | Seconds to wait for syncthing's first config.xml |
| `ctl_base_syncthing_aide_dir` | `{{ podman_apps_root }}/semaphore/aide` | Semaphore's aide hash dir, synced with ctl-0's ansible/aide |
| `ctl_base_semaphore_uid` | `apps['semaphore'].uid * 65536 + 1000` | Semaphore's container user as seen on the host, gets write access to the aide dir |
| `ctl_base_vars_dir` | `{{ ctl_base_private_dir }}/vars` | Syncthing folder with vault.yml (encrypted) and private.yml, the clones link to it |
| `ctl_base_vault_pass_dummy` | `ansible/.vault_pass` | Placeholder for ansible.cfg's vault_password_file, relative to the repo root |
| `ctl_base_work_dir` | `/home/{{ admin_user }}/homelab-work` | The admin's own clone for work on ctl-1 (jumpbox, ADR 0061) |
| `ctl_base_work_version` | `testing` | Branch of the work clone's first checkout |
| `ctl_base_work_push_url` | see `defaults/main.yml` | Push url of the work clone, over ssh with the key in gpg-agent |
| `ctl_base_jumpbox_packages` | see `defaults/main.yml` | Controller tools from apt (tofu from the opentofu repo) |
| `ctl_base_tofu_apt_uri` | `https://packages.opentofu.org/opentofu/tofu/any/` | OpenTofu's apt repo |
| `ctl_base_tofu_apt_key_url` | `https://packages.opentofu.org/opentofu/tofu/gpgkey` | Key that signs OpenTofu's repo, kept in /etc/apt/keyrings |
| `ctl_base_gpg_cache_ttl` | `3600` | Seconds without use before gpg-agent forgets a passphrase or the ssh key |
| `ctl_base_gpg_cache_ttl_max` | `14400` | Seconds after the unlock, forgotten either way |
| `ctl_base_vault_pass_gpg` | `/home/{{ admin_user }}/.config/homelab/vault-pass.gpg` | The gpg -c encrypted vault password, made by hand (docs/jumpbox.md) |
| `ctl_base_vault_pass_script` | `/home/{{ admin_user }}/.local/bin/homelab-vault-pass` | Script that decrypts it, the work clone's ansible/.vault_pass links to it |
| `ctl_base_tofu_sync_dir` | `/home/{{ admin_user }}/homelab-tofu` | Syncthing folder with the gpg -c copies of the tofu state and tfvars (scripts/tofu-sync.sh) |
<!-- settings:end -->

## Notes

- `vm_base` runs with `vm_base_guest_agent: false` and `vm_base_cockpit: false` here (`host_vars/ctl-1.yml`)
- The journal is volatile and goes to the log CT (`base.yml`: journald + rsyslog), so the SD card only sees Semaphore's SQLite
- No backup: the PBS client is amd64-only. Projects and templates are a few clicks to redo, run history is lost with the card. The AIDE hashes survive as ctl-0's copy
- Semaphore's own ssh key lives in its key store. Its public key goes into `authorized_keys` on the hosts like the controller's (`push-keys.yml`, on pve once into the cluster-wide `/etc/pve/priv/authorized_keys`)

## Related

- [ADR 0031: Semaphore on a single-board computer](../../../docs/adr/0031-semaphore-on-a-single-board-computer.md)
- [ADR 0039: Syncthing between ctl-0 and ctl-1](../../../docs/adr/0039-syncthing-between-ctl-0-and-ctl-1.md)
- `vm_base`, `podman_base` roles (run before this one), `apps/semaphore`
