# 68. Build box as a NixOS VM

Status: Accepted

Touches: host:build, role:build, playbook:deploy-build.yml

## Context

- The build box from [0061](0061-ctl-1-as-the-remote-jumpbox.md) is CT 304, Debian with nix from apt, nesting for systemd and nix's sandbox
- edge is going away. It is the only NixOS host besides the flake's builds, and the nix builds and the NixOS know-how need a home
- The k8s kit builds bootc images: podman, then bootc-image-builder, which needs loop devices and a real kernel. A CT can't give it that without becoming privileged
- The kit's box (VM 190) is a second machine next to CT 304 for the same job
- Package repos inside the image build redirect to mirrors (AlmaLinux's mirrorlist, openSUSE for CRI-O), squid only allows exact names ([0049](0049-squid-egress-proxy.md))

- Alternatives:
  - Keep the CT, build images on VM 190 (why not: two boxes for one job, two sets of keys and syncs)
  - A privileged CT with loop devices (why not: root in the CT is root on pve-3)
  - A Debian VM with nix and ansible as before (why not: the system part stays in ansible, and NixOS leaves with edge)
  - Image builds straight out, past squid (why not: the one box that holds a forwarded key would be the one with open egress)
  - One NixOS VM for both, the kit pins its repos (chosen)
- Why: edge goes away and the kit's image builds need a VM, one NixOS VM covers both

## Decision

The VM (`tofu/vms.tf`, `tofu/locals.tf`):
- VM 198 `build` on pve-3, `build_ip` .198, 2 cores, 4 GB, 40 GB. Debian from cloud-init first, then nixos-anywhere with `nixos/build`, like edge
- CT 304 and VM 190 go, their roles move here. ctl-1 stays the jumpbox, phase 1 of [0061](0061-ctl-1-as-the-remote-jumpbox.md) doesn't change
- A weekly vzdump to `pbs` (PVE UI job, Sunday 15:00, snapshot mode), the second VM image after HAOS ([0013](0013-pbs-file-level-backups.md)). A lost build comes back from it without ctl-0, ctl-1 has no nix for a fresh install
- tofu hands new guests ctl-1's key next to the admin key (`ssh_keys` in `tofu/locals.tf`), so a guest made while ctl-0 is off is reachable. pod and netbird ignore key changes after creation, push-keys keeps them

The system (`nixos/build/configuration.nix`, `nixosConfigurations.build` in `nixos/flake.nix`):
- The shared modules from `nixos/base` (time, logging, hardening, AIDE, metrics), the same `facts.nix` from group_vars and `private.yml`
- git, gh, pre-commit, ansible, just, tofu, gnupg, podman, buildah, skopeo, kubectl and helm from nixpkgs
- `autoUpgrade` from the GitHub flake at `build_upgrade_time` (10:00), a reboot only inside `build_reboot_window` (10:00–10:45)
- `AllowAgentForwarding` on, for this host only. The key stays in ctl-1's gpg-agent as before
- sudo without a password for `podman` only, the kit's `build.sh` runs it as root
- Syncthing as a NixOS service, devices and folders stay with ansible (`overrideDevices`, `overrideFolders` off)
- Proxmox assigns the MAC. NixOS matches the single VirtIO NIC by driver and gives it the static `build_ip`
- Lab nets behind a PVE node as routes from `build_extra_routes` in `private.yml`, bypassing the proxy
- A plain-http registry (`build_registry_image`, port `build_registry_port` 5000) for the k8s lab's bootc upgrades. Only the lab nets and their gateways reach it, the kit writes it to the nodes as `os.insecure_registries`
- Serial console on ttyS0 with root autologin: `qm terminal 198` (or the node shell in the PVE UI) is the repair shell when ssh is gone. The noVNC console garbles Shift symbols, the serial one is plain text
- AIDE skips the forwarded agent's link and `known_hosts` (`homelab.aideExcludes`, new option in `nixos/base/aide.nix`)

The admin's files (`roles/build`, `playbooks/deploy-build.yml`):
- Inventory group `nixos_vms`. The shared plays (updates, AIDE, push-keys, banner) skip it, NixOS does those itself
- `roles/ctl_tools` with `ctl_tools_system: false`: the work clone, ssh names, the GitHub keepalive, Syncthing's folders, no apt
- The vault prompt and gpg-agent's TTL as before

Monitoring uses the `nixos_vms` inventory group for Prometheus and Gatus. Homepage uses the shared `vmids.build` and `build_ip` values for the Build tile and its metrics.

Egress and firewall:
- squid as before, the proxy set by `networking.proxy` (nix-daemon included). The `kit` set allows quay.io and its CDN, `repo.almalinux.org`, `pkgs.k8s.io` and its CDN, `downloadcontent.opensuse.org`, and `dl.fedoraproject.org` for the homelab bootc image's EPEL packages
- The kit's `os.pin_repos: true` swaps the mirror redirects for those fixed hosts
- `build.fw`: SSH in from the whole LAN (key-only, NetBird clients arrive masqueraded), was ctl-1 and the admins. All ports out to `build_extra_routes`. A VM's `ipfilter` set starts empty, so `build_ip` is named in `ipfilter-net0`

- Enforced by: the flake (`nixos-rebuild` refuses a broken config), `build.fw` and squid's sets, `ctl_tools_system` in the role's argument_specs

## Consequences

- Easier: one work box for the homelab and the kit, one box less to patch and watch
- Easier: the system is in the flake, a rebuild is nixos-anywhere and `deploy-build.yml`
- Easier: image builds run behind squid like everything else
- Easier: with ctl-1 and build the whole lab is run and developed remotely, ctl-0 is only needed for a first install of build
- Easier: ctl-1 down, ctl-0's admin key from the secure storage gets in directly over NetBird, `qm terminal 198` as the last way in

- Harder: a VM takes more RAM on pve-3 than the CT did
- Harder: a missing package or host shows up as a failed build, the kit set is only known from one run
- Harder: two places for one box, the flake for the system and ansible for the admin's files

- Accepted: root via sudo podman is root on the box. It holds no key, only the forwarded agent while I'm logged in
- Accepted: pinned repos lose the mirrors' speed and fallback
- Accepted: the vzdump image holds the plain tofu state from the clone, like ctl-0's disk
- Accepted: root on a PVE node gets a root shell on build without a password. It could reach one through grub anyway
- Accepted: the registry has no TLS and no auth. Anything on the lab net can push or pull, nothing on it is secret
- Accepted: the quay CDN names are a guess until the first build, squid's log shows what's missing

- Related: [0013](0013-pbs-file-level-backups.md) (backups), [0049](0049-squid-egress-proxy.md) (squid), [0050](0050-nixos-for-edge.md) (edge), [0061](0061-ctl-1-as-the-remote-jumpbox.md) (jumpbox), [0069](0069-kubeadm-cri-o-and-cilium-on-bootc-nodes.md) (k8s node images)
