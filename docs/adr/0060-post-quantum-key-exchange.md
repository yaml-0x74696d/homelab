# 60. Post-quantum key exchange where the software has it

Status: Proposed

Touches: host:netbird, host:edge, role:netbird_server, role:vm_base, role:ctl_base

## Context

- The threat is harvest now, decrypt later: traffic recorded today is opened once a quantum computer can break X25519 or ECDH. That hits key exchange only
- Signatures and certs (ML-DSA) can't be deployed yet: no public CA issues them, OpenSSH, Proxmox and TPM2 have no PQ keys. A forged signature only matters once such a computer exists, so they can wait
- Already hybrid PQ by default, nothing set: OpenSSH 10 (mlkem768x25519-sha256) and OpenSSL 3.5 (X25519MLKEM768) on the Debian 13 hosts, Traefik on edge, the Go apps, pod-3 on Rocky 10 ([0047](0047-pod-3-on-rocky-linux-10.md)), where the DEFAULT crypto policy has PQ
- The NetBird VM is Rocky 9 ([0051](0051-netbird-vm-on-rocky-linux-9.md)). The EL9 DEFAULT policy has no ML-KEM, and `nginx.conf.j2` sets no `ssl_ecdh_curve`. So the only WAN TLS (management, signal, relay) is classical
- sshd on the NetBird VM: `vm_base_sshd_extra` in `group_vars/netbird_server.yml` pins `KexAlgorithms` to sntrup761 and curve25519, without mlkem. It goes into `00-homelab.conf` and should beat the crypto-policy include in `50-redhat.conf`, but ctl-0 warns about a non-PQ kex there. To be confirmed with `sshd -T` on the VM
- sshd on edge: `nixos/base/hardening.nix` pins the same list, without mlkem. The pin also freezes out newer OpenSSH defaults
- Syncthing on ctl-1 ([0039](0039-syncthing-between-ctl-0-and-ctl-1.md)): Debian's build has `go 1.23` in its go.mod, so Go keeps ML-KEM off unless `GODEBUG=tlsmlkem=1`
- Debian's GnuTLS has no ML-KEM: cockpit on pod-1/2 and NTS ([0023](0023-chrony-with-nts.md)) stay classical until Debian ships one
- WireGuard has no PQ key exchange: the NetBird data plane ([0003](0003-netbird-instead-of-port-forwards.md)), the router fallback, Mullvad in searxng ([0048](0048-searxng-egress-through-mullvad.md)). NetBird deprecated Rosenpass, its ML-KEM PSK is only in a canary build
- RELP, MQTT and edge to app HTTP are plaintext. PQ doesn't apply until they get TLS at all

- Alternatives:
  - NetBird VM: `update-crypto-policies --set DEFAULT:PQ` (why not: system-wide, also certbot, curl and dnf, and a policy update can drift what it means)
  - NetBird VM, per service: `ssl_ecdh_curve X25519MLKEM768:X25519:...` in nginx, sshd kex in a drop-in that wins over `50-redhat.conf` (why not: two knobs to keep in sync with the policy by hand)
  - sshd pins: add `mlkem768x25519-sha256` first to the existing lists (why not: still a list to revisit at every OpenSSH release)
  - sshd pins: drop the kex pins, rely on OpenSSH 10 defaults on NixOS and the policy on EL (why not: on EL9 the policy needs the PQ subpolicy first, else no PQ at all)
  - WireGuard: wait for NetBird's ML-KEM PSK in a release, permissive first, strict later (why not: no release date)
  - WireGuard: accept it classical, the sensitive traffic inside is PQ TLS or SSH anyway (why not: plain DNS through dns-relay stays exposed)
  - Do nothing until the distros default to it (why not: EL9 never will, and the NetBird VM's TLS is the one WAN channel)

## Decision

Not decided yet, I pick per point. The proposal, cheapest wins first:
1. Check the NetBird VM's sshd: `sudo sshd -T | grep -i kexalgorithms` on the VM, `ssh -v netbird exit` from ctl-0. No change
2. Put `mlkem768x25519-sha256` first in the kex pins in `group_vars/netbird_server.yml` and `nixos/base/hardening.nix`, or drop them
3. NetBird VM nginx: `DEFAULT:PQ` or `ssl_ecdh_curve` in `roles/netbird_server/templates/nginx.conf.j2`, hybrid with classical fallback
4. Syncthing on ctl-1: a systemd drop-in with `GODEBUG=tlsmlkem=1` in `roles/ctl_base/tasks/syncthing.yml`
5. Check the "likely PQ" endpoints once with `openssl s_client -groups X25519MLKEM768` (edge :443, pve :8006, pve-3 :8007)
6. NetBird's ML-KEM PSK once it's in a release
7. Later: GnuTLS with ML-KEM on Debian, ML-DSA certs and SSH keys, when upstream has them

- Enforced by: `sshd -t` in the `validate:` of `roles/vm_base`, `nginx -t`, `nixos-rebuild` for edge, and the `openssl s_client` / `ssh -v` checks (by hand, or a probe later)

## Consequences

- Easier: the one WAN TLS and admin SSH can't be recorded now and opened later
- Easier: with the pins widened or gone, newer OpenSSH defaults reach the hosts

- Harder: bigger handshakes, about 1.1 KB more per TLS handshake
- Harder: with `DEFAULT:PQ`, EL policy updates can change the VM's crypto under me, each update needs a look
- Harder: one more thing to check after an OS or NetBird upgrade

- Accepted: old clients without hybrid fall back to classical, no PQ-only endpoints
- Accepted: WireGuard stays classical until NetBird ships its PSK, the router fallback and Mullvad stay classical
- Accepted: certs, host keys and signatures stay classical
- Accepted: cockpit on pod-1/2 and NTS on Debian stay classical until Debian's GnuTLS has ML-KEM

- Related: [0003](0003-netbird-instead-of-port-forwards.md) (NetBird), [0023](0023-chrony-with-nts.md) (NTS), [0034](0034-tls-via-dns-01.md) (TLS certs), [0039](0039-syncthing-between-ctl-0-and-ctl-1.md) (Syncthing), [0047](0047-pod-3-on-rocky-linux-10.md) (pod-3 on Rocky 10), [0048](0048-searxng-egress-through-mullvad.md) (Mullvad), [0050](0050-nixos-for-edge.md) (edge), [0051](0051-netbird-vm-on-rocky-linux-9.md) (the Rocky 9 VM)
