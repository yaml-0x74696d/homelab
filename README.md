# homelab

A 3-node Proxmox homelab, running since 2025. Hosts, guests and apps are code: OpenTofu, Ansible and NixOS (edge), checked in CI. Every design decision is a written record ([docs/adr](docs/adr/README.md)).

Domain, MACs and keys are placeholders; the real values live in a gitignored `private.yml`.

## Featured: Kubernetes study

Does a 3-node Kubernetes cluster fit in 4 GB VMs on 8 GB hosts? Six stacks measured on the same three AlmaLinux 10 VMs with SELinux enforcing: k3s fits at about 1.2 GB per node. With the real apps on top, kubeadm + CRI-O + Cilium on bootc nodes came within 0.3 GB of it and goes to production, Postgres on CloudNativePG with an 81 s failover. Six roadblocks on the way, five of them SELinux or firewalld.

| Stack | Idle RAM, 3 nodes | NetworkPolicy |
|---|---|---|
| kubeadm + flannel | 4026 MB | no |
| kubeadm + Calico | 5298 MB | yes |
| kubeadm + Cilium | 4888 MB | yes |
| k3s | 3478 MB | yes |
| RKE2 | 5150 MB | not tested |
| **kubeadm + CRI-O + Cilium, full apps** | **8.8 GB, 24 h avg** | yes |

**[Read the study](docs/labs/k8s/README.md)** · [full lab log](docs/labs/k8s/log.md) · [roadblocks](docs/labs/k8s/roadblocks.md)

## What this shows

- One set of facts drives OpenTofu, Ansible and NixOS, an IP or a port is set in one place ([ADR 0007](docs/adr/0007-group-vars-single-source-of-truth.md))
- One entry in `apps.yml` per app: its firewall rules, routes, DNS, uptime checks and dashboard tile follow from it ([apps](docs/apps.md))
- Rootless Podman, one user per app, health checks that restart a broken container and roll back a bad update ([ADR 0021](docs/adr/0021-podman-quadlets.md))
- No port forward to an app: from outside only through the VPN, and who reaches what is policy as code ([ADR 0040](docs/adr/0040-netbird-policy-as-code.md))
- A written threat model with its accepted risks ([security](docs/security.md))
- The same checks locally and in CI ([checks](docs/checks.md)), every decision recorded ([ADRs](docs/adr/README.md))

![System landscape](docs/img/index.png)

- Interactive diagrams: [yaml-0x74696d.github.io/homelab](https://yaml-0x74696d.github.io/homelab/), clickable (built by `.github/workflows/pages.yml`)
- Docs hub: [yaml-0x74696d.github.io/homelab/hub](https://yaml-0x74696d.github.io/homelab/hub/), the graph with blast radius, docs, ADRs and versions in one page (example values, same build)
- More pictures: [docs/architecture.md](docs/architecture.md) (zones, flows, per-node views); sensors and the IoT gateway: [docs/iot.md](docs/iot.md)

## Hardware

| Node | Box | RAM | Role |
|---|---|---|---|
| pve-1 | Small form factor PC, encrypted | 8 GB | Running the edge VM, its WiFi card is the IoT AP (in CT 302) |
| pve-2 | Small form factor PC, encrypted | 8 GB | Running the NetBird VM and routing peer |
| pve-3 | Small form factor PC, NVMe + SATA SSD + 1 HDD inside, 2-disk USB bay, always on, encrypted | 64 GB | 3 TB pool disk, SATA SSD with the PBS datastore, ZFS mirror in the bay (second backup copy, rarely used media) |
| ctl-1 | Single-board computer (arm64), SD card | little | Not in the cluster: Semaphore, always on, .100 |

## VM/LXC

| Guest | ID | Node | CPU | RAM (balloon floor) | Disk | IP |
|---|---|---|---|---|---|---|
| pod-1 | VM 201 | pve-1 | 4 | 4 GB (3 GB) | 32 GB | .201 |
| pod-2 | VM 202 | pve-2 | 4 | 4 GB (2 GB) | 32 GB | .202 |
| pod-3 | VM 203 | pve-3 | 4 | 24 GB (16 GB) | 64 GB | .203 |
| netbird | VM 250 | pve-2 | 2 | 2 GB (1.5 GB) | 24 GB | .250 (Rocky Linux 9) |
| edge | VM 200 | pve-1 | 1 | 1.5 GB (1.5 GB) | 16 GB | .200 (+ DNS service IP .53) |
| haos | VM 210 | pve-3 | 2 | 3 GB (no balloon) | 32 GB | .210 |
| build | VM 198 | pve-3 | 2 | 4 GB (4 GB) | 40 GB | .198 (NixOS) |
| storage | CT 300 | pve-3 | 2 | 1 GB + 512 MB swap | 24 GB | .150 |
| log | CT 301 | pve-3 | 1 | 1 GB + 256 MB swap | 32 GB + 16 GB for Loki | .151 |
| iot | CT 302 | pve-1 | 1 | 512 MB + 256 MB swap | 8 GB | .152 + IoT `.50.10` on its WiFi card |
| squid | CT 303 | pve-3 | 1 | 512 MB + 256 MB swap | 8 GB | .153 |

- Specs in `tofu/locals.tf`, IDs + IPs in `ansible/group_vars/all/network.yml`

## What runs

Host comes from `apps.yml` for the rows that are apps there (`scripts/docgen`), the other cells are hand-written. An app without a row gets one with `?` to fill in.

<!-- gen:whatruns:start -->
| Group | App | Host | Purpose |
|---|---|---|---|
| Ingress & DNS | Traefik + AdGuard Home | edge (NixOS) | Reverse proxy (TLS via Cloudflare DNS-01) and LAN DNS + ad blocking, routers and rewrites built from `apps.yml` |
| Ingress & DNS | dns-relay (CoreDNS) | pod-2 | DNS for VPN clients, forwards to the LAN DNS |
| Ingress & DNS | cloudflare-ddns | pod-1, pod-2 | Keeps the public records current, one copy per host |
| Remote access | NetBird | netbird | VPN control plane: server and dashboard, CrowdSec in front |
| Identity | Authentik | pod-1 | SSO, OIDC + forward-auth |
| Home cloud | OpenCloud | pod-3 | Files and shared spaces, the drive, login through Authentik only |
| Home cloud | Immich | pod-3 | Photos |
| Home cloud | Jellyfin | pod-3 | Video |
| Home cloud | Paperless | pod-3 | Documents |
| Home cloud | Actual Budget | pod-2 | Budget, login through Authentik only |
| Home automation | Home Assistant | haos | Home automation, HAOS appliance |
| Home automation | Mosquitto | iot (CT 302) | MQTT broker, from Debian |
| Home automation | mqtt-exporter | iot (CT 302) | MQTT → Prometheus, from Debian |
| Home automation | nginx | iot (CT 302) | Firmware downloads for the sensors, from Debian |
| Home automation | hostapd + dnsmasq | iot (CT 302) | IoT WiFi + DHCP on pve-1's card, inside the CT |
| Observability | Prometheus | pod-2 | Metrics |
| Observability | Grafana | pod-2 | Dashboards |
| Observability | Gatus | pod-2 | Uptime checks, generated from the apps map |
| Apps | Vaultwarden | pod-1 | Passwords |
| Apps | Homepage | pod-1 | Landing page |
| Apps | Gitea | pod-1 | git server |
| Apps | SearXNG | pod-1 | Search engine |
| Apps | pdfcraft | pod-1 | PDF tools |
| Apps | linkding | pod-3 | Bookmarks, login through Authentik only |
| Apps | Memos | pod-3 | Notes |
| Apps | Excalidraw | pod-3 | Whiteboard, behind Authentik, a CSP keeps it off excalidraw.com |
| Apps | CyberChef | pod-3 | Data tools in the browser, LAN only, no login |
| Apps | Docmost | pod-3 | Wiki, behind Authentik plus its own login |
| Apps | Donetick | pod-3 | Household chores, login through Authentik only, reminders to the local ntfy |
| Apps | ntfy | pod-3 | Push server for Donetick, LAN only, no accounts |
| Apps | nginx | pod-2 | The docs hub (`/hub/`, `/` forwards there), app versions (`/versions/`) |
| Operations | Semaphore | ctl-1 | Playbook runs on a schedule + run history, from a git clone of `semaphore_repo_version` |
<!-- gen:whatruns:end -->

## Stack

- Proxmox (3 nodes) · OpenTofu (bpg/proxmox + netbirdio/netbird) · Ansible · Podman (rootless quadlets) · NixOS (edge) · Rocky Linux (pod-3, NetBird VM) · PBS · NetBird · Traefik · AdGuard Home · Authentik

## Security

- Only the NetBird VM is forwarded from the WAN, apps are LAN and VPN only
- Authentik logins for the apps, rootless Podman, default-deny firewalls, AIDE, PBS backups, secrets in Ansible Vault
- Threat model, trust zones, every control with the code or ADR that enforces it, and the accepted risks: [docs/security.md](docs/security.md)

## Decisions

- [docs/adr/](docs/adr/README.md): one record per decision
<!-- gen:adrs:start -->
- 0001 OpenTofu and cloud-init for VMs · 0002 One generic role for all apps (superseded by [0021](docs/adr/0021-podman-quadlets.md)) · 0003 NetBird instead of port forwards · 0004 mergerfs instead of ZFS (superseded by [0044](docs/adr/0044-pool-on-one-disk-pbs-on-the-ssd.md)) · 0005 prevent_destroy on stateful VMs · 0006 `:latest` images, notify-only updates (superseded by [0021](docs/adr/0021-podman-quadlets.md)) · 0007 group_vars as the single source of truth · 0008 NixOS for the NetBird VM only (superseded by [0035](docs/adr/0035-nixos-for-netbird-and-edge.md)) · 0009 AIDE with manual accept · 0010 LAN DNS behind a service IP
- 0011 Proxmox as the hypervisor · 0012 No Kubernetes (superseded by [0033](docs/adr/0033-no-kubernetes.md)) · 0013 PBS file-level backups, VMs are cattle · 0014 Authentik as the identity provider · 0015 TLS only via DNS-01, no port 80 from the WAN (superseded by [0034](docs/adr/0034-tls-via-dns-01.md)) · 0016 ansible-vault for secrets · 0017 SMB from the storage LXC to the pod VMs (superseded by [0053](docs/adr/0053-virtiofs-for-pod-3-data.md)) · 0018 Filter published container ports in DOCKER-USER (superseded by [0026](docs/adr/0026-ufw-as-guest-firewall.md)) · 0019 ntfy.sh as the single alert channel · 0020 Same checks locally and in CI
- 0021 Podman quadlets instead of Docker · 0022 Central logging with rsyslog over RELP (superseded by [0043](docs/adr/0043-central-logging-and-loki.md)) · 0023 chrony with NTS for time sync · 0024 OS updates through one Ansible run · 0025 Debian 13 for the guests until the CPUs have x86-64-v3 (superseded by [0047](docs/adr/0047-pod-3-on-rocky-linux-10.md)) · 0026 ufw as the guest firewall, also for Podman · 0027 Gatus for uptime checks, generated from the apps map · 0028 IoT gateway LXC: MQTT hub, firmware pulled from the gateway, one shared user without TLS · 0029 The IoT WiFi card moves into the gateway LXC · 0030 Home Assistant as a HAOS VM on pve-3
- 0031 Semaphore on a single-board computer as the always-on runner · 0032 Edge VM: Traefik and AdGuard Home on NixOS, routes from the apps map · 0033 No Kubernetes · 0034 TLS only via DNS-01, no port 80 from the WAN · 0035 NixOS for the NetBird VM and edge (superseded by [0050](docs/adr/0050-nixos-for-edge.md)) · 0036 AI assistant in a sandbox without access to the lab · 0037 Actual Budget on pod-2, login only through Authentik · 0038 Linkding, Memos and Excalidraw on pod-3 · 0039 Syncthing between ctl-0 and ctl-1 · 0040 What a VPN peer may reach is NetBird policy, in code
- 0041 Grafana dashboards as code, provisioned by Ansible · 0042 AIDE accepts package upgrades by itself, after checking them · 0043 Central logging with rsyslog over RELP, and Loki for searching it · 0044 Pool on one disk, PBS on the SSD (superseded by [0055](docs/adr/0055-pool-on-the-old-sata-ssd.md)) · 0045 Second backup copy on a mirrored USB bay (superseded by [0056](docs/adr/0056-usb-bay-sleeps-on-its-own.md)) · 0046 Full-disk encryption with TPM2 and Secure Boot · 0047 pod-3 on Rocky Linux 10, the other guests stay Debian · 0048 SearXNG egress through Mullvad · 0049 Squid egress proxy for guests whose egress can be enforced from outside · 0050 NixOS for edge
- 0051 NetBird VM on Rocky Linux 9 · 0052 CrowdSec on the NetBird VM · 0053 virtiofs for pod-3's data instead of CIFS · 0054 OpenCloud as the drive · 0055 Pool on the old SATA SSD, PBS on the other SSD · 0056 The USB bay sleeps on its own, kernel quirks keep the pool stable · 0057 Root-only API calls from tofu use a short-lived root ticket, 2FA stays on · 0058 Access to apps through Authentik groups and application bindings · 0059 No kdump on the NetBird VM · 0060 Post-quantum key exchange where the software has it (proposed)
- 0061 ctl-1 as the remote jumpbox, with a build CT next to it · 0062 podlet drafts for new apps, compose only for trying (declined) · 0063 A sandbox VM for trying apps with compose · 0064 CyberChef, Docmost, Vikunja and ntfy on pod-3 (proposed) · 0065 Pull-based rollout from main · 0066 Donetick for household chores (proposed) · 0067 Park Vikunja (proposed) · 0068 Build box as a NixOS VM · 0069 Kubernetes with kubeadm, CRI-O and Cilium on bootc nodes (proposed) · 0070 CloudNativePG for Postgres in the cluster (proposed)
- 0071 WAN detection and containment for the NetBird VM (proposed)
<!-- gen:adrs:end -->

## Docs

- Where things go and which value wins: [Ansible](docs/ansible-layout.md), [OpenTofu](docs/tofu-layout.md), [Podman](docs/podman-layout.md), [NixOS](docs/nixos-layout.md)
- Running it: [updates](docs/updates.md), [adding and removing apps](docs/apps.md), [troubleshooting](docs/troubleshooting.md), [new hardware](docs/new-hardware.md), [security](docs/security.md), [authentik](docs/authentik.md), [netbird](docs/netbird.md), [netbird wan detection](docs/netbird-wan-detection.md), [netbird incidents](docs/netbird-egress-runbook.md), [checks](docs/checks.md), from bare hardware: [bootstrap](docs/bootstrap.md)
- Labs: [Kubernetes study](docs/labs/k8s/README.md), which Kubernetes fits on 8 GB nodes, with the full lab log
- Generated from the config, one page each: [apps](docs/generated/apps/README.md), [hosts](docs/generated/hosts/README.md) (`scripts/docgen`, don't edit by hand)
- Docs hub: graph, docs and ADRs in one page, at `web.<domain>/hub/` (`playbooks/docs-hub.yml`) and `<pages>/hub/` on GitHub Pages, built by `scripts/docgen --site`. What it can't classify: [gaps](docs/generated/gaps.md)

## Deployment

- Copy `vault.yml.example` → `vault.yml`, create `ansible/.vault_pass`
- Copy `private/private.yml.example` → `private/private.yml` and fill in your domain, macs, disk uuids, keys (gitignored, nothing secret)
- `just setup` · `just check` · `just deploy-app <app>` · `just c4`
- Needs: just, pre-commit, Ansible, OpenTofu, Nix, Node, d2 (only for `just diagrams`) (the hooks install ansible-lint, yamllint, shellcheck, actionlint, zizmor, gitleaks)
- From bare hardware, in order: [docs/bootstrap.md](docs/bootstrap.md)
- OpenTofu: tfvars from the example, `tofu apply`
- Ansible: `vm-preparation.yml`, then `site.yml` or one `deploy-<app>.yml`
- ctl-1: admin user by hand (`roles/ctl_base/README.md`), then `ctl-preparation.yml`, `base.yml`, `deploy-app.yml -e app=semaphore`
- The build VM: tofu, `deploy-pve-firewall.yml`, nixos-anywhere, `deploy-build.yml` ([docs/jumpbox.md](docs/jumpbox.md#working-on-build))
- Plain `ansible-playbook` is the main path; for an EE run copy `ansible-navigator.yml.example` → `ansible-navigator.yml` and mount the private folder
- NixOS: nixos-anywhere once, then `nixos/update.sh edge`. `nix flake check` needs builds (facts.nix), `--no-build` fails

## File layout

```
tofu/            VMs + LXCs on Proxmox (bpg/proxmox, Debian cloud image + Rocky Linux images for pod-3 and NetBird, cloud-init)
ansible/
  group_vars/all/  Variables: network, ports, storage, hosts, apps, base (+ vault.yml.example, private/private.yml.example)
  group_vars/<group>.yml  login per group (user, become)
  inventory.yml    hosts only: pod_vms, podman_hosts (ctl-1), proxmox, lxc_containers, nixos_vms (build), netbird_agent, netbird_server, appliances (haos)
  roles/           app_versions, aide, build, chrony, cronie, crowdsec, ctl_base, ctl_tools, gatus_push, iot_ap, iot_node, journald, login_notify, loki, lxc_base, mosquitto, mqtt_exporter, netbird_agent, netbird_server, ota_server, pbs, podman_app, podman_base, pool, pve_apparmor, pve_fail2ban, pve_firewall, pve_grub, pve_thinpool, pve_zfs, reach, rsyslog, samba, update, vm_base
  apps/<name>/     Quadlet units + templates per app
  playbooks/       deploy-<app>.yml, deploy-app.yml (podman), site.yml, vm-preparation, update, aide, push-keys, ...
nixos/           Flake for the edge VM (+ update.sh, aide-accept.sh)
architecture/    LikeC4 model: landscape, containers, deployment, flows
docs/            Architecture, ADRs, exported diagrams
rendered_config/ Podman apps rendered with example values for review (just render, CI keeps it current)
justfile         setup · lint · check · deploy · deploy-app · render · quadlet · c4 · diagrams
```

## Single source of truth

- Ansible group_vars get read by OpenTofu (yamldecode) and Nix (facts.nix), so an IP only has to change in one place ([ADR 0007](docs/adr/0007-group-vars-single-source-of-truth.md))
- `tofu/locals.tf` reads `network.yml`, `ports.yml`, `hosts.yml`, `storage.yml`, `apps.yml`, `private/private.yml` with `yamldecode`
- `nixos/facts.nix` turns `network`, `ports`, `hosts`, `app_settings`, `apps`, `base`, `schedules`, `private/private.yml` and `inventory.yml` into JSON with yq-go
- `nixos/update.sh` + `aide-accept.sh` read the host IP (`edge_ip`) from the same file
- edge reads `apps.yml` too: every route becomes a Traefik router and an AdGuard rewrite ([nixos-layout](docs/nixos-layout.md#how-edge-builds-its-routes))
- Ports: `port` in `apps.yml` → Podman units, Traefik routes, Gatus and Homepage checks, firewall
- Secrets: one `vault.yml` (Ansible Vault) → Podman secrets (`secrets:` in `apps.yml`)
- No magic numbers: every timeout, schedule, size and port is a named variable (role defaults, playbook `vars:`, Nix `let`)

## Development history

| Stage | Setup | Record |
|---|---|---|
| 1 | Single Debian host with Docker | |
| 2 | Proxmox with LXCs | [ADR 0011](docs/adr/0011-proxmox-as-hypervisor.md) |
| 3 | Proxmox with Docker VMs, one generic Ansible app role | [ADR 0002](docs/adr/0002-generic-docker-app-role.md) |
| 4 | Three-node Proxmox cluster | |
| 5 | NixOS for the DMZ VM and the edge | [ADR 0008](docs/adr/0008-nixos-for-the-dmz-box.md), [ADR 0032](docs/adr/0032-edge-vm-traefik-adguard-on-nixos.md) |
| 6 | Rootless Podman quadlets, LXCs for single-purpose services | [ADR 0021](docs/adr/0021-podman-quadlets.md), [ADR 0028](docs/adr/0028-iot-gateway-lxc.md) |
| 7 | Kubernetes study: kubeadm + CRI-O + Cilium on bootc nodes, CloudNativePG (planned) | [study](docs/labs/k8s/README.md), [ADR 0069](docs/adr/0069-kubeadm-cri-o-and-cilium-on-bootc-nodes.md), [ADR 0070](docs/adr/0070-cloudnativepg-for-postgres.md) |

## Future plans

- The restore rehearsal again, on Podman only ([docs/restore-rehearsal.md](docs/restore-rehearsal.md) still walks through a compose app)
- A remove path in `podman_app` (`state: absent`), today a removal is a checklist ([docs/apps.md](docs/apps.md#remove-an-app))

## License

MIT, see [LICENSE](LICENSE).
