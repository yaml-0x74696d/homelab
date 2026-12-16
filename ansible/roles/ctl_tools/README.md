# ctl_tools

- What every box needs that the admin works on besides ctl-0: the controller tools, a work clone, ssh host names, GitHub over ssh, the commit author, and Syncthing for the synced vars and tofu files
- Shared by `ctl_base` (ctl-1, the jumpbox) and `build` (VM 198, NixOS: `ctl_tools_system: false`, no apt), [ADR 0061](../../../docs/adr/0061-ctl-1-as-the-remote-jumpbox.md), [ADR 0068](../../../docs/adr/0068-build-box-as-a-nixos-vm.md)

## Runs on

- ctl-1: `ctl_base`'s `tasks/jumpbox.yml` and `tasks/syncthing.yml` (`playbooks/ctl-preparation.yml`)
- The build VM: `roles/build` (`playbooks/deploy-build.yml`)

## How it works

1. OpenTofu's apt repo (key in `/etc/apt/keyrings`), then `ctl_tools_packages`: git, gnupg, pinentry-tty, ansible, just, pre-commit, jq, curl, tofu. `netcat-openbsd` too when GitHub goes through a proxy
2. `/etc/hosts` pins `nb.<domain>` to the NetBird VM's LAN address for tofu's NetBird provider
3. The admin's files, as the admin (`ctl_tools_become` is true where Ansible logs in as root):
   - `~/.ssh/config.d/homelab`: every inventory host by name, as its `ssh_login_user` where it has one (the build VM: the admin) and its `ansible_user` otherwise. `~/.ssh/config` includes `config.d/*`
   - `~/.ssh/config.d/github`: `ServerAliveInterval` for github.com, so a push survives minutes of pre-push hooks. With `ctl_tools_github_proxy` set, `github.com` goes to `ssh.github.com:443` through squid (`nc -X connect`), and GitHub's host keys are pinned in `known_hosts` as `[ssh.github.com]:443`, the name ssh looks up there
   - The work clone at `ctl_tools_work_dir` on `testing`, cloned once over https, pushed over ssh (`remote.origin.pushurl`)
   - The commit author in `~/.gitconfig` from `git_user_name` / `git_user_email` (private.yml), the same on every controller
   - `ctl_tools_work_links`: the gitignored files in the clone as links (vault.yml, private.yml, `.vault_pass`, the tofu files), given by the caller
4. `tasks_from: syncthing`: the Debian package as `syncthing@<user>`, LAN only (no discovery, relays, NAT traversal or usage reports), then the caller's devices and folders over the REST API. A device whose id isn't in private.yml yet is left out, a folder with no device left too

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `ctl_tools_user` | `admin_user` | Owner of the work files, `admin_user` |
| `ctl_tools_home` | `/home/{{ ctl_tools_user }}` | That user's home |
| `ctl_tools_become` | `ansible_user != ctl_tools_user` | Become that user for its files, true where ansible logs in as someone else (root on the build VM) |
| `ctl_tools_system` | `true` | Install the tools from apt and edit /etc (debian). false where nix owns the system, the build VM |
| `ctl_tools_packages` | see `defaults/main.yml` | Controller tools from apt (tofu from the OpenTofu repo) |
| `ctl_tools_tofu_apt_uri` | `https://packages.opentofu.org/opentofu/tofu/any/` | OpenTofu's apt repo |
| `ctl_tools_tofu_apt_key_url` | `https://packages.opentofu.org/opentofu/tofu/gpgkey` | Key that signs OpenTofu's repo, kept in /etc/apt/keyrings |
| `ctl_tools_apt_cache_valid` | `3600` | Seconds an apt cache counts as fresh |
| `ctl_tools_work_dir` | `{{ ctl_tools_home }}/homelab-work` | The admin's own clone to work in and push from |
| `ctl_tools_work_version` | `testing` | Branch of the work clone's first checkout |
| `ctl_tools_work_repo_url` | `semaphore_repo_url` | Repo the work clone fetches from (https) |
| `ctl_tools_work_push_url` | see `defaults/main.yml` | Push url of the work clone, over ssh |
| `ctl_tools_work_links` | `[]` | Gitignored files in the work clone as links |
| `ctl_tools_git_name` | `git_user_name \| default('')` | Commit author name, `git_user_name` from private.yml, empty = left alone |
| `ctl_tools_git_email` | `git_user_email \| default('')` | Commit author email, `git_user_email` from private.yml, empty = left alone |
| `ctl_tools_private_dir` | `semaphore_private_dir` | The synced copy of `private_dir` (overlays in apps/, vars in vars/) |
| `ctl_tools_vars_dir` | `{{ ctl_tools_private_dir }}/vars` | Syncthing folder with vault.yml (encrypted) and private.yml, the clones link to it |
| `ctl_tools_tofu_sync_dir` | `{{ ctl_tools_home }}/homelab-tofu` | Syncthing folder with the gpg -c copies of the tofu state and tfvars (scripts/tofu-sync.sh) |
| `ctl_tools_github_alive_interval` | `30` | ServerAliveInterval to github in seconds, keeps a push alive through slow pre-push hooks |
| `ctl_tools_github_proxy` | `""` | host:port of an http proxy for ssh to github (squid), empty = direct on port 22 |
| `ctl_tools_github_ssh_host` | `ssh.github.com` | GitHub's ssh-over-443 name, used with the proxy |
| `ctl_tools_github_ssh_port` | `443` | Its port |
| `ctl_tools_github_host_keys` | see `defaults/main.yml` | GitHub's ssh host keys (type and key) from `files/github_host_keys`, pinned in known_hosts for the proxy name |
| `ctl_tools_syncthing_home` | `{{ ctl_tools_home }}/.local/state/syncthing` | Syncthing's state dir for the user, holds config.xml with the api key |
| `ctl_tools_syncthing_api` | `http://127.0.0.1:8384/rest` | Syncthing's rest api, localhost only |
| `ctl_tools_syncthing_start_timeout` | `60` | Seconds to wait for syncthing's first config.xml |
| `ctl_tools_syncthing_devices` | `[]` | The peers. One with an empty id is left out |
| `ctl_tools_syncthing_folders` | `[]` | Folders, send and receive. One whose devices are all left out isn't set up |
<!-- settings:end -->

## Related

- `ctl_base`, `build` roles, [docs/jumpbox.md](../../../docs/jumpbox.md)
