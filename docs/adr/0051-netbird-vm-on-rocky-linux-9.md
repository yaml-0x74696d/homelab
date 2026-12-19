# 51. NetBird VM on Rocky Linux 9

Status: Accepted

Touches: host:netbird, app:netbird, role:netbird_server

## Context

- The NetBird control plane is the only VM that takes inbound WAN traffic ([0003](0003-netbird-instead-of-port-forwards.md))
- It ran on NixOS ([0035](0035-nixos-for-netbird-and-edge.md)) with nixpkgs modules and coturn. Its OS, firewall and updates were a second world next to Ansible
- I want the EL tooling (SELinux, firewalld, dnf) on the one VM the WAN can reach, and one deploy path for it ([0047](0047-pod-3-on-rocky-linux-10.md))
- The VM runs on pve-2, whose CPU is x86-64-v2, so EL10 does not boot there. pve-3 has the v3 CPU but also runs PBS, and the VM facing the WAN should not share that hypervisor
- NetBird now ships a combined server image: management, signal, relay and STUN in one process, with an embedded identity provider. The relay replaces coturn

- Alternatives:
  - Stay on NixOS ([0035](0035-nixos-for-netbird-and-edge.md)) (why not: a second deploy path, and no SELinux or firewalld practice on the WAN-facing VM)
  - Rocky 10 on pve-3 (why not: x86-64-v3 pins it to the PBS hypervisor, which I want kept apart from the WAN-facing VM)
  - AlmaLinux 9 (why not: same family, but Rocky 9 does the job and I need only one fallback)
  - Rocky Linux 10 (why not: needs x86-64-v3, pve-2 is v2)
  - Debian + Ansible (why not: no EL tooling, which is the reason for the move)
  - Rocky Linux 9 on pve-2 (chosen)
- Why: EL9 runs on the v2 CPU, the same roles as the other EL guest apply, and the VM stays off the backup hypervisor

## Decision

The setup:
- VM `netbird` (VMID 250, pve-2, `.250`) on the Rocky 9 GenericCloud image (`rocky9_image_url` and `rocky9_image_sha256` in `tofu/variables.tf`). Cloud-init like the pod VMs, `prevent_destroy` on, `ignore_changes` on `import_from`
- Ansible group `netbird_server`. `vm_base` treats Rocky like AlmaLinux: no registration, `crb` and EPEL from the distribution's major version
- `vm-preparation.yml` opens 443/tcp and 3478/udp to anywhere, ssh from `lan_cidr`, node-exporter and the CrowdSec metrics port from Prometheus only
- `deploy-netbird.yml` runs `podman_base`, `podman_app`, `netbird_server` and `crowdsec`

NetBird:
- Rootless podman quadlets from the `netbird` entry in `apps.yml` (`hosts: [netbird]`): one pod with the combined `netbird-server` and the dashboard, images pinned by tag, `auto_update` off
- The config is a podman secret rendered from `config.yaml.j2`. The datastore key, relay secret and OIDC client secret come from the vault
- The backends listen on `127.0.0.1`, only STUN (3478/udp) is published
- Login stays on Authentik. The embedded IdP holds it as a connector, and `netbird-idp-migrate` re-encodes the user ids once at cutover
- Peers are reached as `*.nb.<domain>`

Edge of the VM (`roles/netbird_server`):
- nginx from AppStream with certbot and the Cloudflare DNS-01 plugin ([0034](0034-tls-via-dns-01.md)), same vhost behaviour as before: the WAN reaches only the two gRPC paths and `/relay`, everything else is LAN-only or `return 444`
- SELinux stays enforcing, the backend ports get `http_port_t`, no `httpd_can_network_connect`
- fail2ban `nginx-lan-only`, kernel arguments through grubby, dnf-automatic with security updates only, and a nightly reboot timer that reboots inside `netbird_reboot_window` when `needs-restarting -r` asks for it
- AIDE with the single-file include on EL9, because `@@x_include` came with aide 0.17 ([0009](0009-aide-with-manual-accept.md))
- The PBS client runs like on pod-3, with sqlite jobs for the store, events and IdP databases ([0013](0013-pbs-file-level-backups.md))

Cutover:
- vzdump of the old VM, restore as VMID 259 on pve-2, the new VM is built next to it on `netbird_build_ip`, then takes over `.250` and the old MAC. Rollback is starting 259. The runbook is in `roles/netbird_server/README.md`

- Enforced by: `argument_specs` on the role variables, nginx `-t` and sshd `-t` as `validate:`, the `getenforce` assert in `roles/vm_base`, the gatus check on the API (401 from the LAN)

## Consequences

- Easier: one deploy path (Ansible) for every VM except edge
- Easier: no coturn, so no 5349 and no relay port range on the router
- Easier: SELinux and firewalld run on the VM the WAN sees

- Harder: EL9 full support ends 2027-05-31, then the VM moves to EL10 on a v3 host or to another distribution
- Harder: the combined image is newer than the nixpkgs module was, a version bump needs the release notes read first
- Harder: the datastore key must stay the value the old VM used, or the store is unreadable

- Accepted: images come by tag from a public registry, not by digest
- Accepted: peer names change to `*.nb.<domain>`, anything that used the old names is edited by hand
- Accepted: the user id migration is a one-time step with the old VM stopped, and a failed run is undone by restoring 259
- Accepted: the VM is reachable by hand for two weeks through 259, then it is deleted
- Accepted: no TURN relay over TLS, a peer behind a strict firewall uses the NetBird relay on 443

- Related: [0003](0003-netbird-instead-of-port-forwards.md) (NetBird), [0009](0009-aide-with-manual-accept.md) (AIDE), [0013](0013-pbs-file-level-backups.md) (PBS client), [0034](0034-tls-via-dns-01.md) (TLS), [0035](0035-nixos-for-netbird-and-edge.md) (superseded), [0040](0040-netbird-policy-as-code.md) (policy as code), [0047](0047-pod-3-on-rocky-linux-10.md) (EL on pod-3), [0050](0050-nixos-for-edge.md) (edge on NixOS), [0052](0052-crowdsec-on-the-netbird-vm.md) (CrowdSec), [0071](0071-netbird-wan-detection-and-containment.md) (WAN detection)
