# ctl-1 as the jumpbox

ctl-1 does everything ctl-0 does for the lab, reached from outside over NetBird ([ADR 0061](adr/0061-ctl-1-as-the-remote-jumpbox.md)). Secrets sit on it encrypted only. gpg-agent unlocks them for a session: 1 h without use, 4 h at most.

| On ctl-1 | Where | Made by |
|---|---|---|
| Work clone | `~/homelab-work` (`testing`) | `ctl-preparation.yml -t jumpbox` |
| Admin key | in gpg-agent (`~/.gnupg/private-keys-v1.d`) | by hand, step 2 |
| Vault password | `~/.config/homelab/vault-pass.gpg` | by hand, step 4 |
| vault.yml, private.yml | links to Semaphore's clone | `-t private-files` keeps them current |
| Tofu state, tfvars | `~/homelab-tofu/*.gpg`, plain in `/run/user/<uid>/homelab-tofu` | `scripts/tofu-sync.sh` |
| AIDE hashes, overlays | Semaphore's dirs, Syncthing with ctl-0 | as before ([ADR 0039](adr/0039-syncthing-between-ctl-0-and-ctl-1.md)) |
| ssh host names | `~/.ssh/config.d/homelab`, from the inventory | the role |

## Setup, once

1. From ctl-0, the role's part:
   ```
   ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t jumpbox,syncthing --check --diff
   ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t jumpbox,syncthing
   ```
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
   - `ansible-playbook playbooks/ctl-preparation.yml -l ctl-1 -t private-files`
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
5. Tofu, ctl-0's half: Syncthing accepts the folder `homelab-tofu` ctl-1 offers, path `~/homelab-sync/tofu`, "Ignore Permissions" on. Then `set -Ux TOFU_SYNC_DIR ~/homelab-sync/tofu` and `scripts/tofu-sync.sh push` (the shared passphrase, it's in Vaultwarden)
6. Tofu, ctl-1's half:
   ```
   cd ~/homelab-work
   scripts/tofu-sync.sh pull
   cd tofu && tofu init
   ```
   `tofu plan` must show the same as on ctl-0. A change to the `keys` in every VM's `initialization` means the two controllers hand over different keys: `admin_ssh_pubkey` in `private.yml` must be the content of ctl-0's `admin_ssh_pubkey_file`
7. `just setup` in `~/homelab-work` (pre-commit hooks and the collections). The first commit fetches the linters, slow on the board

## Every session

```
ssh ctl-1
cd ~/homelab-work && git pull
ansible-playbook playbooks/<name>.yml --check --diff
```

- The first ssh to a host asks for the key's passphrase, the first playbook for the vault password's
- `ssh pve-1`, `ssh pod-2` and so on work by name
- Tofu, targeted only:
  ```
  scripts/tofu-sync.sh pull
  cd tofu && tofu plan -target=<resource>
  tofu apply -target=<resource>
  cd .. && scripts/tofu-sync.sh push
  ```
  The same on ctl-0. A forgotten `push` makes the other side refuse with "push first", a forgotten `pull` with "pull first"
- `gpg-connect-agent reloadagent /bye` locks everything again before the TTL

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
