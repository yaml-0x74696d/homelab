# build

- CT 304 on pve-3, the box the admin works on from outside: git, pre-commit, ansible, tofu and the nix build of edge. Reached from ctl-1 with `ssh -A`, so the key never lands here ([ADR 0061](../../../docs/adr/0061-ctl-1-as-the-remote-jumpbox.md))
- ctl-1 stays the jumpbox, this CT is where the heavy work runs (1 GB and arm64 on the board are too small for nix and pre-commit)

## Runs on

- The host `build`, in the group `build_ct` (a child of `lxc_containers`), `playbooks/deploy-build.yml`, after `base.yml` and `deploy-squid.yml`

## How it works

1. `build_packages`: sudo and acl (Ansible logs in as root and becomes the admin for its files), tmux (no auto-attach), `nix-setup-systemd` (Debian's nix with the daemon and the `nixbld` users)
2. The admin user, in `nix-users`, with the admin key and ctl-1's in `authorized_keys`
3. nix: `experimental-features = nix-command flakes` and `sandbox-fallback = false` in `/etc/nix/nix.conf` (Debian's file only has `sandbox = true`), then `nix config show` checks both. Without a working sandbox nix stops instead of building without one. `nix-gc.timer` runs `nix-collect-garbage --delete-older-than build_nix_gc_keep` every `build_nix_gc_calendar`. The daemon's proxy comes from `squid_client` (`units` in `squid_clients.build`)
4. [`ctl_tools`](../ctl_tools/README.md): the controller tools, the work clone `~/homelab-work` on `testing`, ssh host names, the commit author, and ssh to GitHub as `ssh.github.com:443` through squid with the host keys pinned. The clone links `vault.yml` and `private.yml` to the synced vars and `ansible/.vault_pass` to a script that asks on the terminal. The tofu files stay plain in the clone (`tofu/`, gitignored), `scripts/tofu-sync.sh` fills them
5. Shell (`~/.bashrc` block): `GPG_TTY`, `HOMELAB_PRIVATE_DIR`, `TOFU_SYNC_DIR`, and `~/.ssh/agent.sock`: every login with a forwarded agent points the link at it, so shells in a tmux from an older login keep working. Nothing here sets `SSH_AUTH_SOCK` to a local agent
6. gpg-agent only for the tofu passphrase: pinentry-tty, no ssh support, forgets it after `build_gpg_cache_ttl`. No vault password file on disk, no key
7. Syncthing (`ctl_tools`, `tasks_from: syncthing`) with ctl-1 only: `homelab-private`, `homelab-tofu`, `homelab-vars`, at the same paths as on ctl-1. ctl-1 relays to ctl-0. Not `homelab-aide`, `ansible/aide` doesn't exist here

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `build_user` | `admin_user` | The admin's login on the CT, `admin_user` |
| `build_home` | `/home/{{ build_user }}` | Its home |
| `build_packages` | `[sudo, acl, tmux, nix-setup-systemd]` | Packages on top of the controller tools (sudo and acl for ansible's become, tmux, nix) |
| `build_admin_keys` | see `defaults/main.yml` | Keys that may log in as the admin, the admin key and ctl-1's |
| `build_nix_group` | `nix-users` | Group that may use the nix daemon, the admin joins it |
| `build_nix_conf` | `/etc/nix/nix.conf` | nix's system config |
| `build_nix_features` | `nix-command flakes` | experimental-features in it, flakes for edge |
| `build_nix_gc_calendar` | `weekly` | When the store gc runs (systemd OnCalendar) |
| `build_nix_gc_keep` | `14d` | Generations older than this go first (nix-collect-garbage --delete-older-than) |
| `build_private_dir` | `semaphore_private_dir` | The synced copy of private_dir, same path as on ctl-1 |
| `build_vars_dir` | `{{ build_private_dir }}/vars` | Syncthing folder with vault.yml (encrypted) and private.yml, the clone links to it |
| `build_private_excludes` | `[.git]` | Patterns syncthing ignores in the overlays (.stignore) |
| `build_tofu_sync_dir` | `{{ build_home }}/homelab-tofu` | Syncthing folder with the gpg -c tofu files (scripts/tofu-sync.sh) |
| `build_syncthing_peer_id` | `syncthing_ctl1_id \| default('')` | ctl-1's syncthing device id from private.yml. empty = no device or folders yet |
| `build_vault_pass_script` | `{{ build_home }}/.local/bin/homelab-vault-pass` | Script that asks for the vault password on the terminal, the clone's ansible/.vault_pass links to it |
| `build_gpg_cache_ttl` | `300` | Seconds gpg-agent keeps the tofu passphrase, about one `just tofu` run |
| `build_agent_link` | `{{ build_home }}/.ssh/agent.sock` | Link to the forwarded agent's socket, renewed on every ssh -A login |
<!-- settings:end -->

## Notes

- Egress: apt, logins (`/etc/environment`) and `nix-daemon` go through squid (`squid_clients.build`), the LAN stays direct (`squid_no_proxy`). pre-commit downloads node (nodeenv) and go itself, there is no apt nodejs or go on purpose: Debian's node is older than likec4 wants, and with node on the PATH pre-commit would take it
- The ansible-lint hook sets `HOMELAB_VAULT_DUMMY=1`, the prompt script then answers `dummy`: lint loads the password file once per playbook and never needs the vault (vault.yml is gitignored, lint skips it). `apps-schema` (manual stage) does read group_vars and asks
- `admin_ssh_pubkey` must be set in `private.yml`: `build_admin_keys` and tofu fall back to `admin_ssh_pubkey_file`, which only exists on ctl-0
- nix's sandbox works in the CT (unprivileged, nesting), tested 2026-12-11 with the check in [docs/jumpbox.md](../../../docs/jumpbox.md#troubleshooting). `--option sandbox-fallback false` on the command line is ignored, the admin isn't a trusted nix user
- The guest firewall is `build.fw` (`roles/pve_firewall`), AIDE skips `/nix`, the clone and the tool caches (`aide_excludes_by_group.build_ct`). Run `aide.yml`, `aide-accept.yml` and the other AIDE plays from ctl-0 or ctl-1, not from the CT: `ansible/aide` (the hash dir) isn't synced here

## Related

- `ctl_tools`, `ctl_base`, `squid_client`, [docs/jumpbox.md](../../../docs/jumpbox.md)
