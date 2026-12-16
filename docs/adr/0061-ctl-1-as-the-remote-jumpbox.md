# 61. ctl-1 as the remote jumpbox, with a build CT next to it

Status: Accepted

Touches: host:ctl-1, host:build, role:ctl_base, role:build, playbook:ctl-preparation.yml, playbook:deploy-build.yml, playbook:push-keys.yml

## Context

- From outside the LAN the admin reaches the lab over NetBird. ctl-0 is the only full controller, and it isn't always on
- ctl-1 is always on, but it was kept free of secrets on purpose ([0031](0031-semaphore-on-a-single-board-computer.md), [0039](0039-syncthing-between-ctl-0-and-ctl-1.md)): no admin key, no vault password, no tofu state. It only runs Semaphore from its own clone of `main`
- What ctl-0 has that ctl-1 lacks: a clone to work in and push from, ansible with the collections, `just` and pre-commit, the vault password, the admin key, ssh host names, tofu with the state and tfvars, nix for edge
- ctl-1 is a single-board computer with 1 GB of RAM on arm64. A NixOS evaluation of edge needs more memory than that, and edge is x86
- Semaphore runs ansible on the same small board
- pre-commit's hooks take minutes on the board, GitHub dropped the idle ssh connection before the push

- Alternatives:
  - Keep ctl-1 secret-free, work from a laptop with its own copy of everything (why not: one more controller to keep in step, and secrets on a laptop that travels)
  - Agent forwarding only, the key stays on the remote machine and the vault password is typed per run (why not: needs the key on whatever machine connects, and every run asks)
  - Copy ctl-0's key and `.vault_pass` to ctl-1 in plain (why not: a stolen board is the whole lab, and the key can't be revoked without ctl-0 losing it too)
  - Tofu state in a remote backend with locking (why not: a new service for one user, bigger change)
  - Build edge on ctl-1 (why not: not enough memory, wrong architecture)
  - The build CT as Semaphore's runner too (why not: I don't need it now, and a runner sees every task's secrets while it runs)
  - The admin key or the vault password on the build CT (why not: a second box to lose them from, ctl-1 already holds them)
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
- Tofu takes the admin key from `private.yml`'s `admin_ssh_pubkey` when it's set, so both controllers hand the VMs the same key. ctl-1's key goes on top since [0068](0068-build-box-as-a-nixos-vm.md)
- Tools from apt: ansible, just, pre-commit, jq, gnupg, tofu (from OpenTofu's repo)

Phase 2, replaced by [0068](0068-build-box-as-a-nixos-vm.md) (NixOS VM 198). As built first: CT 304 `build` on pve-3 (`build_ip` .154, 2 cores, 4 GB, 20 GB, nesting for systemd and nix's sandbox, `roles/build`, `playbooks/deploy-build.yml`):
- The box I work on from outside: git, pre-commit, ansible, tofu and the nix build of edge. ctl-1 stays the jumpbox, nothing moves off it
- I get there with `ssh -A` from ctl-1. The key stays in ctl-1's gpg-agent, the CT has none. `~/.ssh/agent.sock` follows the newest forwarded agent, so a tmux from an older login keeps working
- The controller tools, the work clone, ssh host names, the GitHub keepalive and the commit author come from `roles/ctl_tools`, shared with ctl-1. ctl-1's shell part (`SSH_AUTH_SOCK` on gpg-agent) stays in `ctl_base`
- No vault password on the CT: `ansible/.vault_pass` asks on the terminal every run. gpg-agent there only holds the tofu passphrase for one `just tofu` run (`build_gpg_cache_ttl`)
- Syncthing with ctl-1 only (`homelab-private`, `homelab-tofu`, `homelab-vars`), ctl-1 relays to ctl-0. `tofu-sync.sh` handles several peers and names the one that is offline, louder when it wrote the last state
- nix from Debian (`nix-setup-systemd`) with flakes on, the store gc weekly
- Egress through squid ([0049](0049-squid-egress-proxy.md)): apt, the logins and `nix-daemon`, its own sets (GitHub, PyPI, the Go and npm proxies, Galaxy, OpenTofu, the nix cache and flake registry, ntfy for the AIDE alerts). `git push` goes over `ssh.github.com:443`, squid tunnels that one name without TLS. No apt nodejs or go, pre-commit fetches its own. Unlocked first, locked once the list is known
- Its guest firewall (`build.fw`): SSH in from ctl-1, the admins and the routing peers, out SSH to the LAN, the PVE and NetBird APIs, RELP, Syncthing to ctl-1 and squid
- No backup: the clone is on GitHub, the vars and tofu files on the other controllers

- Enforced by: the roles on every `ctl-preparation.yml` and `deploy-build.yml`, `tofu-sync.sh`'s serial and lineage checks and its tests in CI (`scripts/test_tofu_sync.sh`, three peers too), gpg-agent's TTLs, `build.fw` and squid's sets

## Consequences

- Easier: the whole lab can be run from anywhere with a NetBird client and ssh, ctl-0 can stay off
- Easier: a lost ctl-1 means dropping one key (`ctl1_ssh_pubkey`, push-keys) and changing the gpg passphrase, not rotating the admin key
- Easier: nix and the hooks run on the CT, and a push no longer dies while the hooks run (the keepalive)

- Harder: ctl-1 now holds encrypted secrets and, while unlocked, the key and the vault password in memory. Root on ctl-1 can use them during that time
- Harder: two prompts per session, the ssh key and the vault password are separate entries in gpg-agent
- Harder: the tofu state has two homes. Plain `tofu` instead of `just tofu` skips the sync, the other side then refuses until it's pushed
- Harder: with a controller offline the state only syncs once both are on. `just tofu` warns, it doesn't stop
- Harder: one more CT to patch and watch, and ctl-1 is the Syncthing hub: with it off, the CT and ctl-0 don't sync
- Harder: on the CT every playbook asks for the vault password, every `just tofu` for the tofu passphrase

- Accepted: the key is an account key on GitHub, so while it's unlocked it reaches every repo of the account, not only this one
- Accepted: no lock on the tofu state. Two applies from the same serial are caught by `tofu-sync.sh`, not prevented
- Accepted: one shared passphrase for the tofu files on both controllers, kept in Vaultwarden
- Accepted: the plain tfvars and state on ctl-0 stay in the secure storage as before, only the synced copies are encrypted. vault.yml and private.yml leave it, the secure storage keeps their daily copy
- Accepted: edge gets ctl-1's key through `admin_ssh_pubkeys` and a rebuild, push-keys doesn't reach NixOS
- Accepted: root on the CT can use the forwarded agent while I'm logged in
- Accepted: the plain tofu state and tfvars sit in the CT's clone on disk, like on ctl-0
- Accepted: squid can't see into the ssh tunnel to `ssh.github.com`, only the `CONNECT` name limits it
- Accepted: `tofu-sync.sh` only knows its direct peers. On ctl-0 and the CT the box behind ctl-1 is invisible, so a state ctl-0 never handed to ctl-1 gives no warning on the CT
- Accepted: `admin_ssh_pubkey` has to be in `private.yml`, the CT has no key file to fall back to

- Related: [0016](0016-ansible-vault-for-secrets.md) (vault), [0031](0031-semaphore-on-a-single-board-computer.md) (ctl-1), [0039](0039-syncthing-between-ctl-0-and-ctl-1.md) (Syncthing), [0049](0049-squid-egress-proxy.md) (squid), [0050](0050-nixos-for-edge.md) (edge), [0003](0003-netbird-instead-of-port-forwards.md) (NetBird), [0065](0065-pull-based-rollout-from-main.md), [0068](0068-build-box-as-a-nixos-vm.md) (build vm)
