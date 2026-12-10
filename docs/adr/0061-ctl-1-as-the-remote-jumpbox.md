# 61. ctl-1 as the remote jumpbox, with a build CT for nix and Semaphore

Status: Accepted

Touches: host:ctl-1, role:ctl_base, playbook:ctl-preparation.yml, playbook:push-keys.yml

## Context

- From outside the LAN the admin reaches the lab over NetBird. ctl-0 is the only full controller, and it isn't always on
- ctl-1 is always on, but it was kept free of secrets on purpose ([0031](0031-semaphore-on-a-single-board-computer.md), [0039](0039-syncthing-between-ctl-0-and-ctl-1.md)): no admin key, no vault password, no tofu state. It only runs Semaphore from its own clone of `main`
- What ctl-0 has that ctl-1 lacks: a clone to work in and push from, ansible with the collections, `just` and pre-commit, the vault password, the admin key, ssh host names, tofu with the state and tfvars, nix for edge
- ctl-1 is a single-board computer with 1 GB of RAM on arm64. A NixOS evaluation of edge needs more memory than that, and edge is x86
- Semaphore runs ansible on the same small board

- Alternatives:
  - Keep ctl-1 secret-free, work from a laptop with its own copy of everything (why not: one more controller to keep in step, and secrets on a laptop that travels)
  - Agent forwarding only, the key stays on the remote machine and the vault password is typed per run (why not: needs the key on whatever machine connects, and every run asks)
  - Copy ctl-0's key and `.vault_pass` to ctl-1 in plain (why not: a stolen board is the whole lab, and the key can't be revoked without ctl-0 losing it too)
  - Tofu state in a remote backend with locking (why not: a new service for one user, bigger change)
  - Build edge on ctl-1 (why not: not enough memory, wrong architecture)
  - Secrets at rest only encrypted, gpg-agent unlocks them for a session, a CT on pve-3 for the heavy work (chosen)
- Why: ctl-1 can do everything ctl-0 does, and a stolen board gives an encrypted key, an encrypted vault password and encrypted tofu files

## Decision

Phase 1, ctl-1 as a controller (`roles/ctl_base`, `tasks/jumpbox.yml`, tag `jumpbox`):
- Its own admin key, made on ctl-1 and handed to gpg-agent (`enable-ssh-support`). `ctl1_ssh_pubkey` in `private.yml`, `push-keys.yml` adds it next to the admin key. It can be revoked alone
- The vault password as a `gpg -c` file, `ansible/.vault_pass` in the work clone links to a script that decrypts it
- gpg-agent forgets a passphrase or the unlocked key after 1 h without use and 4 h after the unlock at the latest (`ctl_base_gpg_cache_ttl`, `ctl_base_gpg_cache_ttl_max`)
- A work clone at `~/homelab-work` on `testing`, pushed over ssh with that key. Semaphore's clone stays as it is
- vault.yml (encrypted) and private.yml go through Syncthing too (folder `homelab-vars`), in place of the copy task from [0039](0039-syncthing-between-ctl-0-and-ctl-1.md). Both clones on ctl-1 link to them, ctl-0's clone links to `~/homelab-sync/vars`. A change on either side reaches the other without a step to remember
- `ansible/aide` links to Semaphore's hash dir, `HOMELAB_PRIVATE_DIR` to the synced overlays
- Tofu state and tfvars travel as `gpg -c` copies in a third Syncthing folder (`homelab-tofu`), one passphrase on both controllers. `just tofu <args>` pulls before and pushes after, also after a failed apply, and waits until Syncthing has caught up with the other controller or delivered to it. `scripts/tofu-sync.sh` refuses a pull over a newer local state, a push over a newer synced one, and two states with the same serial but different content. On ctl-1 the plain files live in `/run/user/<uid>` only
- Tofu takes the admin key from `private.yml`'s `admin_ssh_pubkey` when it's set, so both controllers hand the VMs the same key
- Tools from apt: ansible, just, pre-commit, jq, gnupg, tofu (from OpenTofu's repo)

Phase 2, CT 304 `build` on pve-3 (`.154`, 2 cores, 4 GB, 20 GB, nesting for nix's sandbox):
- Debian with nix, the same base as the other CTs. It builds and deploys edge, the admin's agent is forwarded from ctl-1, no key on the CT
- Egress through squid ([0049](0049-squid-egress-proxy.md)), unlocked first, locked once the list is known

Phase 3, the Semaphore runner on `build`:
- A global runner (free in the open-source edition). Every task then runs on `build`, ctl-1 keeps the UI and the schedules
- `build` needs what Semaphore's tasks need today: the clone at the same path, the overlays, the AIDE hash dir (a third Syncthing peer), the forwarded env vars, the known_hosts. Its IP goes into the SSH allowlists and the alert's admin sources

- Enforced by: the role on every `ctl-preparation.yml`, `tofu-sync.sh`'s serial and lineage checks and its tests in CI (`scripts/test_tofu_sync.sh`), gpg-agent's TTLs

## Consequences

- Easier: the whole lab can be run from anywhere with a NetBird client and ssh, ctl-0 can stay off
- Easier: a lost ctl-1 means dropping one key (`ctl1_ssh_pubkey`, push-keys) and changing the gpg passphrase, not rotating the admin key
- Easier (phase 3): Semaphore runs get faster, the board only serves the UI

- Harder: ctl-1 now holds encrypted secrets and, while unlocked, the key and the vault password in memory. Root on ctl-1 can use them during that time
- Harder: two prompts per session, the ssh key and the vault password are separate entries in gpg-agent
- Harder: the tofu state has two homes. Plain `tofu` instead of `just tofu` skips the sync, the other side then refuses until it's pushed
- Harder: with the other controller offline the state only syncs once both are on. `just tofu` warns, it doesn't stop
- Harder: one more CT, and in phase 3 a runner that sees every task's secrets while it runs

- Accepted: the key is an account key on GitHub, so while it's unlocked it reaches every repo of the account, not only this one
- Accepted: no lock on the tofu state. Two applies from the same serial are caught by `tofu-sync.sh`, not prevented
- Accepted: one shared passphrase for the tofu files on both controllers, kept in Vaultwarden
- Accepted: the plain tfvars and state on ctl-0 stay in the secure storage as before, only the synced copies are encrypted. vault.yml and private.yml leave it, the secure storage keeps their daily copy
- Accepted: edge gets ctl-1's key through `admin_ssh_pubkeys` and a rebuild, push-keys doesn't reach NixOS

- Related: [0016](0016-ansible-vault-for-secrets.md) (vault), [0031](0031-semaphore-on-a-single-board-computer.md) (ctl-1), [0039](0039-syncthing-between-ctl-0-and-ctl-1.md) (Syncthing), [0049](0049-squid-egress-proxy.md) (squid), [0050](0050-nixos-for-edge.md) (edge), [0003](0003-netbird-instead-of-port-forwards.md) (NetBird), [0065](0065-pull-based-rollout-from-main.md)
