# ctl-1 as the jumpbox

ctl-1 does everything ctl-0 does for the lab, reached from outside over NetBird ([ADR 0061](adr/0061-ctl-1-as-the-remote-jumpbox.md)). Secrets sit on it encrypted only. gpg-agent unlocks them for a session: 1 h without use, 4 h at most. The heavy work (nix, pre-commit) runs one hop further on the build LXC, [below](#working-on-build).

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
- ctl-1 is the hub: ctl-0 and the build LXC each only see ctl-1. A state pushed on the build LXC reaches ctl-0 through ctl-1, so ctl-1 has to be on (it always is)
- The "wrote the last state" check only knows direct peers. On ctl-1 it names ctl-0 or build. On ctl-0 and build the writer behind ctl-1 is invisible: ctl-0 off with an apply ctl-1 never got gives no warning on build. Check `just tofu plan` for surprises when ctl-0 was used last
- Run by hand, `scripts/tofu-sync.sh` refuses a stale pull or push: "push first", "pull first", "conflict"
- A new VM: `ansible-playbook playbooks/push-keys.yml` afterwards, tofu only puts the admin key on it, not ctl-1's
- `gpg-connect-agent reloadagent /bye` locks everything again before the TTL

## Working on build

The build LXC (CT 304 on pve-3, `build_ip`, [roles/build](../ansible/roles/build/README.md)) is where git, pre-commit, ansible, tofu and the nix build of edge run. ctl-1 stays the jumpbox: the key stays in its gpg-agent and comes along with `ssh -A`, nothing secret lands on the CT.

| On build | Where | Made by |
|---|---|---|
| Work clone | `~/homelab-work` (`testing`), pushed to `ssh.github.com:443` through squid | `deploy-build.yml` |
| Admin key | none, ctl-1's agent forwarded, `~/.ssh/agent.sock` points at it | `ssh -A` |
| Vault password | none, `ansible/.vault_pass` asks on the terminal every run | the role |
| vault.yml, private.yml, overlays | `~/homelab-private/{vars,apps}`, Syncthing with ctl-1 | Syncthing |
| Tofu state, tfvars | `~/homelab-tofu/*.gpg` (Syncthing with ctl-1), plain in the clone's `tofu/` | `just tofu` |
| nix | Debian's `nix-setup-systemd`, flakes on, the store gc weekly | the role |

### Setup, once

1. From ctl-0 (or ctl-1), in this order:
   ```
   just tofu apply -target=proxmox_virtual_environment_container.build
   ansible-playbook playbooks/deploy-pve-firewall.yml
   ansible-playbook playbooks/base.yml -l build
   ansible-playbook playbooks/push-keys.yml -l build
   ansible-playbook playbooks/deploy-squid.yml
   ansible-playbook playbooks/deploy-build.yml
   ```
   `admin_hosts` in `private.yml` gets `build_ip` first (the PVE nodes let it in for ansible and tofu). `admin_ssh_pubkey` must be set there too: the CT has no key file, the agent is forwarded, and tofu (`locals.tf`) and `deploy-build.yml` fall back to the file otherwise. The MAC is Proxmox's own, nothing to pin
2. Syncthing ids into `private.yml`: `ssh ctl-1 syncthing --device-id` as `syncthing_ctl1_id`, `ssh build sudo -u <admin_user> syncthing --device-id` as `syncthing_build_id`. Then:
   ```
   ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t syncthing
   ansible-playbook playbooks/deploy-build.yml
   ```
   Both sides add each other and share `homelab-private`, `homelab-tofu`, `homelab-vars`. The links in the clone work once `vars` arrived
3. After that: `base.yml -l log` (the log CT files a source by its ip, a new one lands in `unknown/` until then), `aide.yml -l build`, `deploy-app.yml -e app=prometheus` and `-e app=gatus` (the scrape and the ping come from `lxc_containers`), `deploy-app.yml -e app=homepage`
4. On build, a first session:
   ```
   ssh -A ctl-1
   ssh -A build
   cd ~/homelab-work && just setup
   ssh -T git@github.com
   cd tofu && tofu init && cd ../nixos
   P=$(mktemp -d); cp "$(realpath ../ansible/group_vars/all/private/private.yml)" $P/
   nix build --no-link --option sandbox-fallback false --override-input private path:$P .#nixosConfigurations.edge.config.system.build.toplevel
   ```
   While `just setup` and the first `pre-commit install-hooks` run, watch squid for denials from the CT: `ssh squid tail -f /var/log/squid/access.log | grep -E 'TCP_DENIED|terminate'`. A name the hooks need that isn't in a set (a Go module mirror redirecting to another host, say) shows up there and goes into `squid_sets`.
   `ssh -T` must greet the account through squid. The `nix build` must work with the sandbox forced on, otherwise nix's sandbox doesn't run in this CT and quietly builds without it

### Every session

```
ssh -A ctl-1
ssh -A build
tmux new -A -s work
cd ~/homelab-work && git pull
```

- `ssh -A` on both hops: ctl-1 hands its own agent on, the CT never holds the key. Inside tmux the shells use `~/.ssh/agent.sock`, which every new login points at its agent, so a reattached tmux keeps working
- Every playbook asks for the vault password, `just tofu` for the tofu passphrase (gpg-agent keeps it 5 minutes, one run). The ansible-lint hook gets a dummy (`HOMELAB_VAULT_DUMMY`), it never needs the vault
- AIDE plays (`aide.yml`, `aide-accept.yml`) run from ctl-0 or ctl-1: the hash dir isn't synced to the CT
- Commit and push from here, the hooks run on the CT. Back on ctl-1 `git pull` in its clone
- Edge: `nixos/update.sh edge` from the clone, it builds on the CT and switches edge over ssh. Its `nix run nixpkgs#...` reads the global flake registry from channels.nixos.org, which is in the build CT's `nix` set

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
