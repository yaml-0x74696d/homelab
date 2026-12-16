# ctl-1 as the jumpbox

ctl-1 does everything ctl-0 does for the lab, reached from outside over NetBird ([ADR 0061](adr/0061-ctl-1-as-the-remote-jumpbox.md)). Secrets sit on it encrypted only. gpg-agent unlocks them for a session: 1 h without use, 4 h at most. The heavy work (nix, pre-commit) runs one hop further on the build VM, [below](#working-on-build).

| On ctl-1 | Where | Made by |
|---|---|---|
| Work clone | `~/homelab-work` (`testing`) | `ctl-preparation.yml -t jumpbox` |
| Admin key | in gpg-agent (`~/.gnupg/private-keys-v1.d`) | by hand, step 2 |
| Vault password | `~/.config/homelab/vault-pass.gpg` | by hand, step 4 |
| vault.yml, private.yml | `~/homelab-private/vars`, Syncthing with ctl-0's `~/homelab-sync/vars`, both clones link to it | Syncthing |
| Tofu state, tfvars | `~/homelab-tofu/*.gpg`, plain in `/run/user/<uid>/homelab-tofu` | `just tofu` (`scripts/tofu-sync.sh`) |
| AIDE hashes, overlays | Semaphore's dirs, Syncthing with ctl-0 | as before ([ADR 0039](adr/0039-syncthing-between-ctl-0-and-ctl-1.md)) |
| ssh host names | `~/.ssh/config.d/homelab`, from the inventory | the role |
| GitHub keepalive | `~/.ssh/config.d/github` | the role (`ctl_tools`) |

## Setup, once

0. vault.yml and private.yml move into Syncthing, on ctl-0 (`P` is the secure storage's `homelab` dir):
   ```
   mkdir ~/homelab-sync/vars
   cp -a $P/vault.yml $P/private.yml ~/homelab-sync/vars/
   ln -sfn ~/homelab-sync/vars/vault.yml ansible/group_vars/all/vault.yml
   ln -sfn ~/homelab-sync/vars/private.yml ansible/group_vars/all/private/private.yml
   ```
   The secure storage keeps the daily copy in `sync-copy/` (the copy timer). The old files there can go once that copy has run
1. From ctl-0, the role's part:
   ```
   ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t jumpbox,syncthing --check --diff
   ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t jumpbox,syncthing
   ```
   Syncthing on ctl-0 then accepts the folders `homelab-vars` (path `~/homelab-sync/vars`) and `homelab-tofu` (path `~/homelab-sync/tofu`), "Ignore Permissions" on both. Once `vars` is synced, the clones switch to links: `ctl-preparation.yml -l ctl-1 -t private-files`. A change to vault.yml or private.yml on either side reaches the other in seconds
2. On ctl-1, a new login (the shell part only loads in a new one), then the key:
   ```
   ssh-keygen -t ed25519 -f ~/.ssh/id_ctl1 -C admin@ctl-1
   ssh-add ~/.ssh/id_ctl1
   rm ~/.ssh/id_ctl1
   ```
   `ssh-add` asks for the key's passphrase, then for the one gpg-agent protects it with from now on. After that gpg-agent's copy is the only one. A lost one is replaced by a new key, not restored
3. The public key (`~/.ssh/id_ctl1.pub`) on ctl-0:
   - into `private.yml` as `ctl1_ssh_pubkey`, and into `admin_ssh_pubkeys` for edge
   - `ansible-playbook playbooks/push-keys.yml`
   - edge: `nixos/update.sh edge` ([nixos-layout.md](nixos-layout.md))
   - GitHub: Settings → SSH keys, as an account key. Its own entry, so it can be deleted alone
   - Then on ctl-1 an older plain key for GitHub goes: its file and its `Host github.com` block in `~/.ssh/config`. Test with `ssh -T git@github.com`
4. The vault password, on ctl-1 (typed, not shown):
   ```
   read -rs P
   printf '%s' "$P" | gpg -c -o ~/.config/homelab/vault-pass.gpg
   unset P
   ```
   gpg asks for a passphrase. The same one as in step 2 is fine, gpg-agent still asks for each separately
5. Tofu, ctl-0's half: `set -Ux TOFU_SYNC_DIR ~/homelab-sync/tofu`, then `scripts/tofu-sync.sh push` (the shared passphrase, it's in Vaultwarden)
6. Tofu, ctl-1's half:
   ```
   cd ~/homelab-work
   scripts/tofu-sync.sh pull
   cd tofu && tofu init
   ```
   `tofu init` once per clone, `just tofu` doesn't run it
   `just tofu plan` must show the same as on ctl-0. A change to the `keys` in every VM's `initialization` means the two controllers hand over different keys: `admin_ssh_pubkey` in `private.yml` must be the content of ctl-0's `admin_ssh_pubkey_file`
7. `just setup` in `~/homelab-work` (pre-commit hooks and the collections). The first commit fetches the linters, slow on the board

## Every session

```
ssh ctl-1
cd ~/homelab-work && git pull
ansible-playbook playbooks/<name>.yml --check --diff
```

- The first ssh to a host asks for the key's passphrase, the first playbook for the vault password's
- `ssh pve-1`, `ssh pod-2` and so on work by name
- Tofu, targeted only, always through `just` (on ctl-0 too):
  ```
  just tofu plan -target=<resource>
  just tofu apply -target=<resource>
  ```
  It pulls the synced state first and pushes it after, also after a failed apply. Before the pull it waits until Syncthing caught up with the peers that are on, after the push until each of them has it
- A peer offline is a warning, not a stop, and it names the peer: "<peer> is offline: its last apply may not be here yet" means anything it applied before going off isn't here. "<peer> wrote the last state and is offline" is the same, louder: the newest state came from the box that is off now. "keep this one running" means the new state waits on this side until both are on. Back at ctl-0 after working on ctl-1: boot it, `just tofu plan` waits for the sync by itself
- ctl-1 is the hub: ctl-0 and the build VM each only see ctl-1. A state pushed on the build VM reaches ctl-0 through ctl-1, so ctl-1 has to be on (it always is)
- The "wrote the last state" check only knows direct peers. On ctl-1 it names ctl-0 or build. On ctl-0 and build the writer behind ctl-1 is invisible: ctl-0 off with an apply ctl-1 never got gives no warning on build. Check `just tofu plan` for surprises when ctl-0 was used last
- Run by hand, `scripts/tofu-sync.sh` refuses a stale pull or push: "push first", "pull first", "conflict"
- A new VM: tofu puts the admin key and ctl-1's on it, `push-keys.yml` afterwards for the rest
- `gpg-connect-agent reloadagent /bye` locks everything again before the TTL

## Working on build

The build VM (VM 198 on pve-3, NixOS, `build_ip`, `nixos/build`, [roles/build](../ansible/roles/build/README.md), [ADR 0068](adr/0068-build-box-as-a-nixos-vm.md)) is where git, pre-commit, ansible, tofu, nix and the k8s kit's image builds run. ctl-1 stays the jumpbox: the key stays in its gpg-agent and comes along with `ssh -A`, nothing secret lands on the VM.

| On build | Where | Made by |
|---|---|---|
| Work clone | `~/homelab-work` (`testing`), pushed to `ssh.github.com:443` through squid | `deploy-build.yml` |
| Admin key | none, ctl-1's agent forwarded, `~/.ssh/agent.sock` points at it | `ssh -A` |
| Vault password | none, `ansible/.vault_pass` asks on the terminal every run | the role |
| vault.yml, private.yml, overlays | `~/homelab-private/{vars,apps}`, Syncthing with ctl-1 | Syncthing |
| Tofu state, tfvars | `~/homelab-tofu/*.gpg` (Syncthing with ctl-1), plain in the clone's `tofu/` | `just tofu` |
| System, packages, nix, podman | NixOS, `autoUpgrade` from `main` at `build_upgrade_time` | `nixos/build` |

### What works where

| Task | On build | Else | Why |
|---|---|---|---|
| Edit, commit, push, the hooks | yes | ctl-0 | ctl-1 is too small for pre-commit |
| Playbooks, `just deploy-app` | yes | ctl-0, ctl-1 | |
| `just tofu` | yes | ctl-0, ctl-1 | the state goes through ctl-1 (Syncthing hub) |
| Edge: `nixos/update.sh edge` | yes | ctl-0 | ctl-1 has no nix |
| AIDE plays (`aide.yml`, `aide-accept.yml`) | no | ctl-0, ctl-1 | the hash dir `ansible/aide` isn't synced here |
| Kit image builds (`image/build.sh`), the lab registry `build_ip:5000` for `just upgrade` | yes | | `sudo podman` is the admin's only sudo. `os.pin_repos: true` in the kit's `cluster.yaml`, squid only knows fixed hosts |
| Other `sudo`, the system journal | no | the log CT, Loki | build's logs: `/var/log/remote/build/` on the log CT, `{host="build"}` in Loki |
| Pull requests | `gh` with GitHub API authentication | GitHub, `gh` on ctl-0 | Git pushes still use the forwarded SSH agent |

### Setup, once

1. In `private.yml`, add `build_ip` to `admin_hosts` for access to the PVE nodes, set `admin_ssh_pubkey` for OpenTofu, and set `build_extra_routes` for lab nets behind a PVE node. Proxmox assigns the MAC. NixOS sets the static IP on the single VirtIO NIC
2. From ctl-0 (a first install, NixOS needs a nix box next to it, build has none yet): the empty Debian VM, its firewall, then NixOS over it like edge ([bootstrap step 4](bootstrap.md#4-the-netbird-vm-rocky-and-edge-nixos), `H=build`):
   ```
   just tofu apply -target=proxmox_virtual_environment_vm.build
   ansible-playbook playbooks/deploy-pve-firewall.yml
   ansible-playbook playbooks/deploy-squid.yml
   # bootstrap step 4 with H=build: nix build, nixos-secrets.yml, nixos-anywhere
   ansible-playbook playbooks/deploy-build.yml
   ```
3. Use these commands to get `syncthing_ctl1_id` and `syncthing_build_id` for `private.yml`:
   ```bash
   ssh ctl-1 syncthing --device-id
   ssh build 'syncthing device-id --home="$HOME/.local/state/syncthing"'
   ```
   After updating `private.yml`, run:
   ```bash
   ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t syncthing
   ansible-playbook playbooks/deploy-build.yml
   ```
   Both sides add each other and share `homelab-private`, `homelab-tofu`, `homelab-vars`. The links in the clone work once `vars` arrived
4. In PVE under Datacenter → Backup, schedule VM 198 to storage `pbs` every Sunday at 15:00 in snapshot mode ([ADR 0068](adr/0068-build-box-as-a-nixos-vm.md)). From `ansible/`, run `base.yml -l log` to update log routing, then use `deploy-app.yml` for `prometheus`, `gatus`, and `homepage`. Prometheus and Gatus use the `nixos_vms` inventory group. Homepage renders its Build tile from the shared VM ID and host address. Check that the tile shows build on pve-3 as VM 198. Initialize AIDE with `nixos/aide-accept.sh build` from the repo root.
5. On build, a first session:
   ```
   ssh -A ctl-1
   ssh -A build
   cd ~/homelab-work && just setup
   ssh -T git@github.com
   cd tofu && tofu init
   ```
   While `just setup` and the first `pre-commit install-hooks` run, watch squid for denials from the VM: `ssh squid tail -f /var/log/squid/access.log | grep -E 'TCP_DENIED|terminate'`. A name the hooks need that isn't in a set (a Go module mirror redirecting to another host, say) shows up there and goes into `squid_sets`.
   `ssh -T` must greet the account through squid
6. The kit: its `cluster.yaml` gets `os.pin_repos: true`, the first image build is watched the same way (the quay CDN names are a guess until then)

### Every session

```
ssh -A ctl-1
ssh -A build
tmux new -A -s work
cd ~/homelab-work && git pull
```

- `ssh -A` on both hops: ctl-1 hands its own agent on, the VM never holds the key. The first ssh to GitHub or a host asks for its passphrase on ctl-1's side
- `tmux new -A -s work` attaches to the session if it's still there. Its shells use `~/.ssh/agent.sock`, which every new login points at its agent, so a reattached tmux keeps working
- Every playbook asks for the vault password, `just tofu` for the tofu passphrase (gpg-agent keeps it 5 minutes, one run)

### Daily work

A small fix, straight to `testing`:
```
git switch testing && git pull
# edit
git commit -am "short plain line"
git push
```
The hooks run on commit and push. A failing hook stops it, fix and commit again.

A feature, on its own branch:
```
git switch testing && git pull && git switch -c <name>
# commits
git switch testing && git merge <name> && git push
```
Then open the PR from `testing` to `main` on GitHub or with `gh` on ctl-0 or build. Semaphore's `repo-pull` takes `main` at 11:45, then `apps-converge` and `docs-publish` run ([ADR 0065](adr/0065-pull-based-rollout-from-main.md)).

A playbook, dry run first:
```
cd ansible
ansible-playbook playbooks/<name>.yml --check --diff
ansible-playbook playbooks/<name>.yml
```
`--diff` only where no secret is in the file. `just deploy-app <app>` for one podman app.

Tofu, targeted only:
```
just tofu plan -target=<resource>
just tofu apply -target=<resource>
```
It pulls the synced state first and pushes it after, like on ctl-1 ([above](#every-session)).

Edge, after a change in `nixos/` or `apps.yml`:
```
nixos/update.sh edge
```
It builds here and switches edge over ssh. Without it edge builds `main` at night by itself. build itself the same way: `nixos/update.sh build`, or it takes `main` at `build_upgrade_time`.

The lint hooks by hand: `just check` (all, as in CI), `pre-commit run <hook> --all-files` (one).

### Troubleshooting

- **A download hangs or fails with a certificate error**: squid blocked a name, its error page is the self-signed cert. Watch it from ctl-0 or ctl-1:
  ```
  ssh squid 'tail -f /var/log/squid/access.log' | grep -E 'TCP_DENIED|terminate'
  ```
  A `TCP_DENIED` for a name the tool really needs (often a redirect to a CDN) goes into its set in `squid_sets` (`group_vars/all/squid.yml`), a new set also into `squid_clients.build.allow`, then `deploy-squid.yml`. Not everything denied is needed
- **`Permission denied (publickey)` inside tmux**: the login behind the link is gone. Log in again with `ssh -A`, the new login renews `~/.ssh/agent.sock`
- **`ssh -T git@github.com` asks about a host key**: GitHub changed its keys, update `roles/ctl_tools/files/github_host_keys` from `https://api.github.com/meta` and run `deploy-build.yml`
- **`just tofu` waits or refuses**: Syncthing hasn't caught up, ctl-1 has to be on. The messages are explained [above](#every-session)
- **Vault or private.yml missing**: the links in the clone point into `~/homelab-private/vars`. Empty means Syncthing hasn't synced yet, `syncthing cli show connections` shows if ctl-1 is connected
- **Is nix's sandbox on?** `nix config show sandbox` says `true`, NixOS sets it with `sandbox-fallback = false` (`nixos/build`)

### Maintenance

- System and packages: NixOS `autoUpgrade` from `main` at `build_upgrade_time`, a reboot only inside `build_reboot_window`. Not in `update.yml`
- The nix store: `nix.gc` from `nixos/base`
- Hook environments: `pre-commit gc` drops the unused ones, `pre-commit clean` all of them (the next commit builds them again)
- After a change to the role or `ctl_tools`: `deploy-build.yml` from ctl-0 or ctl-1. After one in `nixos/`: `nixos/update.sh build`
- build lost while away: restore VM 198 from its weekly vzdump (PVE UI, storage `pbs`), `autoUpgrade` catches the system up, Syncthing and `git pull` the rest. Without a usable image: [Setup, once](#setup-once-1) from step 2 on ctl-0, `ssh-keygen -R <build_ip>` on ctl-0 and ctl-1, new Syncthing id (`syncthing_build_id`, step 3)
- ctl-1 down while away: ctl-0's admin key from the secure storage on a device with NetBird, ssh straight to build or the hosts (the routing peers may). Last way in: `qm terminal 198` from a PVE shell (the node shell in the PVE UI works), root without a password. Not the noVNC console, it garbles Shift symbols
- ctl-1 rebuilt (new Syncthing id): `syncthing_ctl1_id` in `private.yml`, then step 3

## If ctl-1 is lost

From ctl-0:
1. GitHub: delete ctl-1's SSH key (Settings → SSH keys)
2. The key off every host: empty `ctl1_ssh_pubkey`, then
   ```
   ansible all:!appliances -m ansible.posix.authorized_key -a "user={{ ansible_user }} state=absent key='<ctl-1 pubkey>'"
   ```
   and the line out of `/etc/pve/priv/authorized_keys` on one PVE node. Edge: out of `admin_ssh_pubkeys`, `nixos/update.sh edge`
3. A new passphrase for the tofu files: `scripts/tofu-sync.sh push` after deleting `~/homelab-sync/tofu/*.gpg`
4. The vault password, if the gpg passphrase was weak: a new one with `ansible-vault rekey`, then in Semaphore's key store
