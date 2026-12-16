# 50. NixOS for edge

Status: Accepted

Touches: host:edge

## Context

- edge runs Traefik and AdGuard Home, so every route and the LAN DNS depend on it ([0032](0032-edge-vm-traefik-adguard-on-nixos.md))
- It keeps little state: the certificate and AdGuard's query log. It is cheap to rebuild
- Everything else runs Debian or EL with Ansible
- [0035](0035-nixos-for-netbird-and-edge.md) chose NixOS for edge and the NetBird VM. The NetBird VM has since moved to Rocky Linux 9 ([0051](0051-netbird-vm-on-rocky-linux-9.md))

- Alternatives:
  - Debian + Ansible like the rest (why not: not fully declared, no easy rollback)
  - Traefik and AdGuard Home in containers on a pod VM (why not: the LAN DNS and ingress would depend on the apps they serve)
- Why: the VM the LAN depends on gets atomic upgrades and a rollback to the previous generation

## Decision

The setup:
- One NixOS flake in `nixos/`, with `nixosConfigurations.edge`
- Shared modules in `nixos/base/`: `hardening.nix`, `aide.nix`, `logging.nix`, `time.nix`, `disko.nix`
- nixpkgs unstable

Install and updates:
- OpenTofu creates the VM shell on the Debian cloud image
- nixos-anywhere then wipes it and installs the flake (legacy-BIOS GPT + ext4)
- Changes run `nixos/update.sh edge` from the controller:
  1. Update the flake inputs
  2. `build` first, which catches renamed options
  3. `switch --target-host`
  4. Check for failed units
  5. Warn if a new kernel needs a reboot
- `system.autoUpgrade` also runs every night from `main` of the public GitHub repo, with `--update-input nixpkgs` and `--no-write-lock-file`. Reboots are allowed between 04:00 and 04:45 (`edge_upgrade_time` in `schedules.yml`)

Hardening (`nixos/base/hardening.nix`):
- Users only come from the config (immutable users), SSH is key-only, LAN-only and on port `ssh_port`, with modern ciphers/KEX/MACs only
- nftables denies by default, edge opens only its own ports
- Kernel parameters and sysctls (`slab_nomerge`, `init_on_free`, `kptr_restrict=2`, `kexec_load_disabled` and more)
- AppArmor, auditd, and fail2ban for SSH
- AIDE watches the few paths an upgrade never touches ([0009](0009-aide-with-manual-accept.md))

Secrets:
- Put on the VM by hand under `/var/lib/secrets/edge`, never in git

- Enforced by: the whole OS is the flake, `update.sh` builds before it switches, and `just check` runs `nix flake check`

## Consequences

- Easier: the whole OS is in git, a rollback is just the previous generation (`nixos-rebuild switch --rollback`)
- Easier: hardening, AIDE, logging and time are written once

- Harder: a second deploy path next to Ansible, with Nix tooling on the controller and its own update script
- Harder: the unstable channel can break options on upgrade. That's why `update.sh` builds before it switches
- Harder: autoUpgrade builds `main` with its local copy of `private.yml` (`/etc/homelab-private`), so a change on `testing` only sticks once it's merged, and a `private.yml` change needs an `update.sh` run

- Accepted: whoever can merge to `main` is root on edge by the next night. What guards `main`: changes only through a PR (no approvals needed, I am the only reviewer), the `checks` CI job must pass, and two-factor login on my GitHub account. Commits are not signed
- Accepted: edge moves to the newest nixos-unstable every night. `flake.lock` in git is not what runs, and `nix flake check` in CI tests a different nixpkgs than the next night's build
- Accepted: a bad upgrade can take LAN DNS and ingress down at 04:00 until I roll back to the previous generation
- Accepted: the secrets live outside Nix for now, agenix/sops is still open

- Facts are shared with the rest through group_vars ([0007](0007-group-vars-single-source-of-truth.md))

- Related: [0007](0007-group-vars-single-source-of-truth.md) (shared vars), [0008](0008-nixos-for-the-dmz-box.md) (superseded), [0009](0009-aide-with-manual-accept.md) (AIDE), [0022](0022-central-logging-relp.md) (logging), [0023](0023-chrony-with-nts.md) (time), [0032](0032-edge-vm-traefik-adguard-on-nixos.md) (edge), [0035](0035-nixos-for-netbird-and-edge.md) (superseded), [0051](0051-netbird-vm-on-rocky-linux-9.md) (NetBird VM), [0065](0065-pull-based-rollout-from-main.md), [0068](0068-build-box-as-a-nixos-vm.md) (build vm)
