# build

- The admin's files on the build VM (VM 198 on pve-3, NixOS): the box the admin works on from outside, git, pre-commit, ansible, tofu, nix and the k8s kit's image builds. Reached from ctl-1 with `ssh -A`, so the key never lands here ([ADR 0061](../../../docs/adr/0061-ctl-1-as-the-remote-jumpbox.md), [ADR 0068](../../../docs/adr/0068-build-box-as-a-nixos-vm.md))
- NixOS owns the system (`nixos/build/configuration.nix`): packages, nix, podman, Syncthing's service, the proxy, sudo for podman. This role only does what lives in the admin's home

## Runs on

- The host `build`, in the group `nixos_vms`, `playbooks/deploy-build.yml`, after nixos-anywhere

## How it works

1. [`ctl_tools`](../ctl_tools/README.md) with `ctl_tools_system: false` (no apt): the work clone `~/homelab-work` on `testing`, ssh host names, the commit author, and ssh to GitHub as `ssh.github.com:443` through squid with the host keys pinned. The clone links `vault.yml` and `private.yml` to the synced vars and `ansible/.vault_pass` to a script that asks on the terminal. The tofu files stay plain in the clone (`tofu/`, gitignored), `scripts/tofu-sync.sh` fills them
2. Shell (`~/.bashrc` block): `GPG_TTY`, `HOMELAB_PRIVATE_DIR`, `TOFU_SYNC_DIR`, and `~/.ssh/agent.sock`: every login with a forwarded agent points the link at it, so shells in a tmux from an older login keep working. Nothing here sets `SSH_AUTH_SOCK` to a local agent
3. gpg-agent only for the tofu passphrase: pinentry-tty, no ssh support, forgets it after `build_gpg_cache_ttl`. No vault password file on disk, no key
4. Syncthing's devices and folders (`ctl_tools`, `tasks_from: syncthing`) with ctl-1 only: `homelab-private`, `homelab-tofu`, `homelab-vars`, at the same paths as on ctl-1. ctl-1 relays to ctl-0. Not `homelab-aide`, `ansible/aide` doesn't exist here

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `build_user` | `admin_user` | The admin's login on the VM, `admin_user` |
| `build_home` | `/home/{{ build_user }}` | Its home |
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

- Ansible logs in as root (`group_vars/nixos_vms.yml`, python from `/run/current-system/sw/bin`) and becomes the admin for its files
- Egress: NixOS sets the proxy (`networking.proxy`, nix-daemon included), the LAN and `build_extra_routes` stay direct. pre-commit downloads node (nodeenv) and go itself
- The ansible-lint hook sets `HOMELAB_VAULT_DUMMY=1`, the prompt script then answers `dummy`: lint loads the password file once per playbook and never needs the vault (vault.yml is gitignored, lint skips it). `apps-schema` (manual stage) does read group_vars and asks
- `admin_ssh_pubkey` must be set in `private.yml`: tofu falls back to `admin_ssh_pubkey_file`, which only exists on ctl-0
- The guest firewall is `build.fw` (`roles/pve_firewall`), AIDE is the NixOS module (`homelab.aideExcludes` in the flake). Run the ansible AIDE plays from ctl-0 or ctl-1, `ansible/aide` (the hash dir) isn't synced here

## Related

- `ctl_tools`, `ctl_base`, [docs/jumpbox.md](../../../docs/jumpbox.md)
