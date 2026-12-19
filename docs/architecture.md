# Architecture

![System landscape](img/landscape.png)

- The diagrams are generated from a LikeC4 model in `architecture/*.c4`, 25 views in total
- `just c4` exports them as PNGs into `docs/img/`
- Views: the landscape above with every edge, a short version of it for the README (`index`), a deployment view (overview + one per node), one container view per system and 10 flows

What runs where:
- Three Proxmox nodes, each with one Debian pod VM that runs its apps as rootless Podman quadlets
- edge on NixOS (Traefik + AdGuard Home, routes and DNS names from `apps.yml`) and NetBird on Rocky Linux 9, the only box forwarded from the WAN
- LXCs for the storage pool (Samba over mergerfs), the central logs and the IoT gateway, Home Assistant as an appliance VM
- Authentik logs into the apps, PBS backs up the app data, the VMs are rebuilt from code
- Prometheus, Grafana and Gatus watch it, alerts go to ntfy

Sections: [Zones](#zones) · [Nodes](#nodes) · [Compute](#compute) · [Storage](#storage) · [DNS](#dns) · [Request path](#request-path) · [Certificates](#certificates) · [Identity](#identity) · [Remote access](#remote-access) · [Backups](#backups) · [Monitoring](#monitoring) · [Logging and time](#logging-and-time) · [Home automation](#home-automation) · [Delivery](#delivery)

## Zones

The network is split into four zones.

![](img/physical.png)

| Zone | Network | What's in it |
|---|---|---|
| LAN | `192.168.178.0/24`, bridge `vmbr0` on every node | All nodes and guests, router as gateway (`.1`) |
| IoT | `192.168.50.0/24`, pve-1's onboard WiFi card, moved into the IoT gateway LXC | ESP32 sensors with static IPs and the gateway (`.10`), which runs the WiFi (hostapd) and DHCP (dnsmasq). Static .2 to .49, DHCP .50 to .200. No Proxmox bridge, no node in the zone |
| DMZ | Inside the LAN, fenced by the PVE firewall | The NetBird VM (`.250`) with its own guest rules |
| WAN | Internet | The router forwards only to `.250`: 443/tcp, 3478/udp |

- Only the IoT gateway LXC is in the IoT zone, no VM and no node ([ADR 0029](adr/0029-wifi-card-in-the-gateway.md))
- Egress: the squid LXC is the way out to the internet for the IoT gateway, the log LXC and the build VM, per client name list, locked by their guest firewalls. The nodes and the other guests go out directly ([ADR 0049](adr/0049-squid-egress-proxy.md))

## Nodes

Three Proxmox nodes, each with one pod VM.

**pve-1**: small form factor PC, 8 GB RAM
- Runs pod-1, edge and the IoT gateway LXC, which holds pve-1's WiFi card

![](img/pve1.png)

**pve-2**: small form factor PC, 8 GB RAM
- Runs pod-2 and the NetBird VM
- Hosts the WAN-facing NetBird VM, so it is kept separate from the data services

![](img/pve2.png)

**pve-3**: small form factor PC, 64 GB RAM, always on
- Disks: NVMe (the Proxmox host, and the VM and CT disks as a ZFS pool on a second LUKS partition), SATA SSD (PBS datastore 1, ext4 on LUKS), one HDD inside (the pool disk), two HDDs in a USB bay (the mirror)
- Runs pod-3, the HAOS VM, the build VM, the storage LXC, the log LXC and the squid LXC
- Has the pool disk, the PBS SSD and the bay mirror
- PBS is installed directly on the host
- Every disk is LUKS, unlocked by the TPM while Secure Boot is on ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md))

![](img/pve3.png)

Ansible also sets up a couple of services on the hosts themselves:

| Service | Where |
|---|---|
| login-notify | All nodes |
| pve_firewall | All nodes |
| AIDE | All nodes |
| pve_thinpool | All nodes (thin pool checks on pve-1 and pve-2) |
| pve_zfs (ARC cap, zpool fill) | pve-3 |
| pve_grub (GRUB password) | All nodes |
| pool (disk, spin-down, share folders) | pve-3 |

- `update.yml` updates every apt host and pod-3 (dnf) one at a time (LXCs, VMs, then the nodes), restarts stale services (lists them on pod-3), re-baselines AIDE and reports pending reboots ([0024](adr/0024-ansible-run-os-updates.md))

## Compute

Each node runs one pod VM, grouped by what the apps need. Ingress and LAN DNS run on their own NixOS VM, edge. The NetBird VM runs Rocky Linux 9 on pve-2.

- pod-1 (VM 201, pve-1): core, Authentik, Vaultwarden and the small everyday apps
- pod-2 (VM 202, pve-2): monitoring, the VPN's dns-relay and routing peer, Actual Budget, the website
- pod-3 (VM 203, pve-3): the home cloud (OpenCloud, Immich, Jellyfin, Paperless) on pve-3's disks over virtiofs, plus linkding, Memos, Excalidraw, CyberChef, Docmost, Donetick, ntfy
- edge (VM 200, pve-1): ingress and DNS on NixOS, Traefik and AdGuard Home
- netbird (VM 250, pve-2): the remote access control plane on Rocky Linux 9, NetBird server and dashboard, nginx, CrowdSec
- Full app list: [README](../README.md#what-runs)

![](img/apps.png)

![](img/media.png)

- Every app runs as a rootless Podman quadlet, no Docker. The three pod VMs run the PBS client and AIDE, the NetBird VM the PBS client too, the storage LXC runs the PBS client for the pool shares
- SearXNG runs with a gluetun container in its pod, so every search leaves through a Mullvad tunnel and the pod has no other way out to the internet ([ADR 0048](adr/0048-searxng-egress-through-mullvad.md))
- The squid LXC (CT 303 on pve-3) is the egress proxy for the IoT gateway, the log LXC and the build VM: apt and ntfy by name (build: git, the hook downloads, the nix cache and the k8s kit's image hosts, plus ssh to GitHub tunnelled on 443), TLS spliced and never decrypted, no cache, an access log that stays local for 7 days ([ADR 0049](adr/0049-squid-egress-proxy.md))
- Home Assistant runs as HAOS, an appliance VM on pve-3 (VM 210, `haos_ip`): it updates and configures itself inside, Ansible never logs in. It's down whenever pve-3 is
- pod-3 runs the heavy services (24 GB, balloon floor 16 GB), pve-3 has the most RAM (64 GB, next to HAOS, the claude VM and four LXCs)
- Jellyfin on pod-3 has no memory cap and transcodes on a tmpfs, the page cache holds what it reads from the pool ([apps.md](apps.md#jellyfin-and-pod-3s-ram))
- The full per-node picture is in the deployment views under [Nodes](#nodes)

How a VM is built:
- OpenTofu creates it from the Debian genericcloud image, pod-3 from the Rocky Linux 10 cloud image ([ADR 0047](adr/0047-pod-3-on-rocky-linux-10.md))
- cloud-init sets the IP, the admin user and the SSH key
- `vm-preparation.yml` hardens it (`roles/vm_base`) and installs Podman. The roles take package and unit names from `vars/<os_family>.yml`
- pod-3 (Rocky Linux 10): no registration, SELinux enforcing, firewalld rich rules instead of ufw, `dnf-automatic`, the PBS client in a container
- Every VM has `prevent_destroy`, because the databases live on the VM disk ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md))

Memory:
- Guests start with their full RAM
- The host can take memory back through ballooning, but never below a floor that covers real usage
- The VMs have no disk swap, the LXCs get a small swap

How an LXC is built:
- OpenTofu creates it unprivileged from the Debian 13 template, Proxmox writes the IP, root's SSH key and the hostname (no cloud-init)
- `base.yml` adds `roles/lxc_base`: SSH key-only, fail2ban, unattended security updates, node_exporter
- The firewall depends on the LXC: ufw in storage, the PVE firewall in front of log, squid and build, both in front of iot's LAN leg, ufw alone on its WiFi

How an app is deployed:
- Each app is an entry in `apps.yml` plus a folder `ansible/apps/<name>/` with its quadlet units
- `deploy-app.yml -e app=<name>` runs the `podman_app` role: svc user, secrets, units, firewall ([ADR 0021](adr/0021-podman-quadlets.md), [podman-layout](podman-layout.md))
- App data lives under `/srv/apps/<name>` (`podman_apps_root`)

## Storage

The bulk storage is on pve-3, shared to pod-3 over virtiofs and to the LAN over SMB.

![](img/storage.png)

The disks:
- The pool disk: one 3 TB ext4 disk inside, mounted by UUID at `/mnt/storage/pool` (`nofail` and a device timeout, so the node boots without it). It holds two folders: `samba/` (the Samba share `homelab`) and `data/` (the virtiofs export for pod-3: `opencloud/`, `paperless/`, `photos/`)
- The bay mirror: two 3 TB disks in a USB bay, always plugged in. LUKS on each, a ZFS mirror (`bay`) on top, with a dataset each for `timemachine` and `backups` (the Samba shares, under `/mnt/storage/bay`), `data` (the second virtiofs export, `opencloud/spaces/archive` and `iso`, `xattr=sa`) and `pbs` (PBS datastore 2)
- The PBS SSD: ext4 on LUKS at `/mnt/ssd`, with PBS datastore 1 at `/mnt/ssd/pbs`. PBS's random io stays off the hdd, so the hdd can sleep
- All hard disks spin down after 10 idle minutes (`pool_spindown_minutes`)
- No parity on the pool disk or the SSD, the mirror survives one disk ([ADR 0044](adr/0044-pool-on-one-disk-pbs-on-the-ssd.md), [ADR 0045](adr/0045-second-backup-copy-on-a-mirrored-usb-bay.md))

The sharing, two ways:
- Samba, for the LAN: the storage LXC (CT 300, unprivileged) gets the pool disk's `samba` folder as a bind mount at `/srv/storage` and each bay dataset (`timemachine`, `backups`) below `/srv/storage-bay`. The `data` export sits next to `samba` on the pool disk, outside the mount (`data` only comes in read-only at `/srv/storage-data`, for the backup). Samba (SMB3, `smb encrypt = desired`) shares out `homelab` (admin only), `timemachine` (admin only, capped at 1 TB) and `backups` (its own service user). `disk: bay` in `samba_shares` puts a share on the mirror, each share has a pinned `index` that sets its group ID and its service user's UID
- virtiofs, for pod-3 ([ADR 0053](adr/0053-virtiofs-for-pod-3-data.md)): two directory mappings on pve-3, `data` (the pool disk's `data/`) and `archive` (the bay's `bay/data`), mounted in pod-3 at `/srv/data` and `/srv/archive` with an SELinux `context=`. The apps pick folders of them with `pool:` in `apps.yml`. Everything on them is owned by one shared data user, `ocdata` (host uid 102900, the storage CT sees it as 2900), which OpenCloud, Jellyfin and Paperless map one container uid onto. Immich keeps its own uid (2080) on `photos/`
- No app mounts a Samba share any more (`cifs` stays in `podman_app` as a fallback), and ctl-0 no longer mounts the media, photo, document, nextcloud, iso and media-archive shares: it reaches the files over WebDAV (rclone mounts with an app token, [apps.md](apps.md#webdav-mounts-on-ctl-0))
- Databases never go on a share, they stay on the VM disk
- With a disk missing at boot pod-3 still starts: a root-owned stub folder stands in for the export, the marker file `.pool-ok` is missing there and the apps wait (`pve_virtiofs`, `podman_app`). After the disk is back pod-3 needs a `qm stop` and `qm start`
- The storage and log LXCs hold no data worth restoring: they are rebuilt with OpenTofu and Ansible

## DNS

The LAN DNS is AdGuard Home on edge, on a fixed service IP.

![](img/name-resolution.png)

![](img/edge.png)

- The router hands out `.53` as the only IPv4 DNS server to DHCP clients
- edge and the NetBird VM ask `.53` first, the router is their fallback
- The Debian guests (pod VMs, LXCs) ask the router (`dns` in `tofu/vms.tf`, `tofu/lxc.tf`), which doesn't know the LAN names. Containers that need one pin it with `AddHost=` ([Identity](#identity))
- `.53` is a second IP on edge (`dns_ip_host: edge`, set by networkd), not the VM's own address
- AdGuard Home blocks ads (AdGuard DNS filter) and answers the internal names (split horizon), upstream over DoT/DoH
- Every routed name gets a rewrite to Traefik on edge (`.200`), generated from `apps.yml`, so a new app needs no DNS record of its own. Names that aren't routed go to public DNS
- The one exception is the NetBird hostname, which points straight at `.250`
- Remote clients get the same answers through NetBird's nameserver group: it points at `dns-relay` on pod-2's overlay IP (port 1053), CoreDNS that forwards to the service IP
- When DNS moves to another VM, only the service IP moves and no client changes ([ADR 0010](adr/0010-lan-dns-on-a-service-ip.md), [ADR 0032](adr/0032-edge-vm-traefik-adguard-on-nixos.md))

## Request path

How a request from a browser reaches an app.

![](img/request.png)
![](img/login.png)

1. The client asks AdGuard Home for the app's name and gets Traefik's IP
2. Traefik (on edge) picks the app by its hostname (`Host()` rule)
3. If the app needs a login, Authentik checks it first, either through OIDC or forward-auth
4. Traefik passes the request on to the app

- Plain HTTP on port 80 only redirects to HTTPS on 443
- Every router comes from `apps.yml` (`routes` of each app plus `infra_routes`), built into Traefik's dynamic config on edge (`nixos/edge/traefik.nix`). There is no hand-written router file
- Cockpit on each pod VM is served as `pod-N.<domain>` through Traefik behind Authentik (`infra_routes`, backend HTTPS with `insecure_tls`). ufw allows its port from `cockpit_allow_from` (edge) only, `roles/vm_base` sets the origin and the proxy header in `cockpit.conf`
- Every app port gets one ufw rule per source, from `allow_from` in `apps.yml`: edge, pod-2 (Prometheus, Gatus), Homepage and, for Gatus' heartbeats, pod-1 and pod-3; Gitea's ssh port: LAN and VPN

## Certificates

All certificates come from Let's Encrypt, proven through DNS instead of an open port.

![](img/cert-renewal.png)

- Let's Encrypt checks a DNS record at Cloudflare (DNS-01), so port 80 doesn't need to be reachable
- Traefik on edge holds one wildcard certificate (`*.<domain>`) for every LAN app
- The NetBird VM gets its own certificate the same way (nginx + certbot)
- cloudflare-ddns keeps the public DNS record pointed at the current WAN IP

## Identity

Authentik is the single login for the apps.

![](img/identity.png)

- Authentik runs on pod-1 as one pod (server, worker and Postgres)
- Its version is pinned and updated one release at a time (the tag in `apps.yml`, `authentik_series` in `app_settings.yml`, checked in `deploy-authentik.yml`)
- Apps that support OIDC log in through Authentik: Gitea, OpenCloud (web client only, roles from a claim), Immich, Paperless, Vaultwarden, Grafana, Jellyfin, Actual Budget, linkding, Memos, Donetick, NetBird, Semaphore
- Each of those apps keeps a local admin as a break-glass account, except Vaultwarden, Actual Budget, linkding and Donetick (SSO only)
- UIs without their own login sit behind Traefik's forward-auth (`authentik@file`): Traefik dashboard, AdGuard Home, Prometheus, the Gatus status page, the Vaultwarden admin page, Excalidraw, Docmost (plus its own login, its OIDC is enterprise-only) and Cockpit. Which route gets it is `middlewares:` in `apps.yml`
- CyberChef and ntfy have no login at all: their routes carry only `local-only` (ntfy: `local-only-ntfy`, plus ntfy.sh for its web app) and the LAN is the boundary ([ADR 0064](adr/0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md))
- Containers can't resolve internal names, so each app that logs in through Authentik pins `auth.<domain>` to edge with `AddHost=` (`app_sources.edge`)

## Remote access

NetBird gives remote access to the LAN without opening any app to the internet.

![](img/remote.png)
![](img/remote-access.png)

The control plane:
- Runs on its own Rocky Linux 9 VM, rootless Podman
- Parts: one combined server container (management, signal, relay, STUN), the dashboard container and nginx in front
- From the WAN, only the gRPC paths the clients need answer
- The dashboard and API only answer from the LAN or VPN
- Requests from outside get the connection closed (444), repeated probes get banned by fail2ban, known attackers are dropped by CrowdSec's blocklist
- Logging in to NetBird goes through Authentik, held by the embedded identity provider

The routing:
- pod-2 is the routing peer (`netbird_agent` role) and forwards traffic into the LAN
- NetBird's DNS management is off for pod-2's group, so NetBird never takes port 53 on its routing peer ([ADR 0003](adr/0003-netbird-instead-of-port-forwards.md), [ADR 0010](adr/0010-lan-dns-on-a-service-ip.md))
- Policy groups: `admin` reaches the whole LAN, `household` only edge 443 and DNS ([ADR 0040](adr/0040-netbird-policy-as-code.md))
- Peers talk to each other directly over WireGuard, the relay on 443 is only a fallback

The fallback:
- The router has its own WireGuard server, independent of the cluster
- Never use both tunnels at once, both route the LAN and break each other

## Backups

PBS backs up the app data. The VMs themselves are rebuilt from code.

![](img/backup.png)
![](img/photo-upload.png)

Where backups go:
- PBS runs on the pve-3 host
- Datastore 1 (`homelab`) is a folder on the SATA SSD (`pbs_datastore_path`, `/mnt/ssd/pbs`)
- Datastore 2 is a dataset on the bay mirror (`pbs_bay_datastore_path`). A local sync job copies datastore 1 into it, verified snapshots only. Datastore 1 verifies every snapshot on upload (`verify-new`), so the copy doesn't lag, and a weekly verify job re-checks the old ones. PBS webhooks send a Gatus heartbeat after a good sync and after a good verify, and a failed verify pushes a failure

How a backup runs:
- Every pod VM and the NetBird VM have the PBS client (`roles/pbs`), started by a timer every evening at 20:00
- The storage LXC has it too and pushes `paperless`, `homelab`, `photos` and `opencloud` from the pool disk at 22:00 (`pbs_pool_backup_time`), in `metadata` change-detection mode
- A random delay keeps the hosts from starting at the same time
- First the databases are dumped (Postgres, SQLite `.backup`)
- Then `/srv/apps` (`podman_apps_root`) goes up as one archive
- A failed run is pushed to ntfy, a good one sends a heartbeat to Gatus, which alerts when it stays away
- What the client's token may do: [roles/pbs](../ansible/roles/pbs/README.md#safety)

What's in and out:
- Which databases each host dumps is set in `pbs_jobs` in `host_vars/`
- Left out: Jellyfin's cache and transcodes, OpenCloud's NATS, search index and thumbnails, the Prometheus TSDB (`pbs_exclude`). edge, the log, IoT and squid LXCs, the build VM and ctl-1 run no PBS client
- OpenCloud's space data is the storage CT's `opencloud` archive of the pool backup (xattrs included), its own state (idm, secrets) is in pod-3's snapshot
- the media (its content, the Media space keeps its folder) and the bay (`timemachine`, `backups`, the `archive` and `iso` folders) aren't in PBS; irreplaceable files are kept outside the lab
- VM images only for HAOS and the build VM (vzdump jobs, monthly and weekly); the pod VMs and the storage and log LXCs are rebuilt with OpenTofu + Ansible and the data restored ([ADR 0013](adr/0013-pbs-file-level-backups.md))

## Monitoring

Prometheus for metrics, ntfy for alerts.

![](img/observability.png)

- Prometheus on pod-2 collects metrics from:
  - the PVE hosts, including the thin pools' fill on pve-1 and pve-2 (`roles/pve_thinpool`) and the zpool's fill on pve-3 (`roles/pve_zfs`), both through node-exporter's textfile collector
  - node-exporter on every VM and LXC but HAOS (its disk and uptime come from HA's System Monitor)
  - the ESP32 sensors, through mqtt-exporter
  - Gatus (`/metrics`, the check results)
- Grafana shows dashboards on top of it: hosts, PVE and thin pools, sensors, lab health and security logs, as JSON in `apps/grafana/config/provisioning/dashboards/` ([ADR 0041](adr/0041-grafana-dashboards-as-code.md)). UI edits to them are reset by the next deploy
- Loki on the log LXC is Grafana's second datasource: the security dashboard `lab-security` (ssh logins, failed logins by source IP, sudo commands, bans) and four alert rules read it ([ADR 0043](adr/0043-central-logging-and-loki.md))
- Gatus checks every route, host and PVE node and has a status page. Its checks are generated from `apps.yml` and the inventory
- Gatus also takes pushed heartbeats: each backup host and the Semaphore runs of repo-pull, aide, aide-auto-accept and update report in after a good run, and a missing one alerts. It queries Prometheus per PVE node for the thin pool or zpool fill and for the freshness of that data
- Homepage is the start page: Gatus' summary on top, Proxmox stats for nodes, VMs and LXCs, and a tile per app generated from the apps map (`homepage:` block), with an up badge where the map has the app's port

Alerts:
- Podman apps: `podman auto-update` pulls and rolls back on a failed health check, a newer-tag check reports pinned images ([ADR 0021](adr/0021-podman-quadlets.md))
- ntfy (an ntfy.sh topic) is the only alert channel ([ADR 0019](adr/0019-ntfy-single-alert-channel.md))
- PBS, AIDE, login-notify, the image updates, Gatus and Grafana all send there
- Grafana's rules (`apps/grafana/config/provisioning/alerting/`): failed SSH logins above a level per hour, a password login, a fail2ban ban, a login from an address that isn't a known admin source (ctl-0, ctl-1, the build VM, pod-2, the PVE nodes). The message has the host and a count only

## Logging and time

Every guest keeps its logs locally and sends them to the log LXC.

- journald keeps the journal in RAM only, rsyslog reads it and writes `/var/log/messages`, `secure`, `cron`, `maillog` and `boot.log` (4 weeks)
- rsyslog forwards everything over RELP to the log LXC (CT 301 on pve-3), which writes `/var/log/remote/<host>/<program>.log` and keeps 90 days
- The podman apps log into the journal too (`LogDriver=journald` in `roles/podman_app`), so their output reaches the log LXC and Loki. That includes file paths from OpenCloud, Paperless and Immich
- A disk queue on each guest holds the messages while the log LXC is down
- The log LXC only takes RELP from the known hosts (PVE firewall), the directory name comes from the sender's ip ([ADR 0043](adr/0043-central-logging-and-loki.md))
- edge does the same from `nixos/base/logging.nix`, but journald pushes to rsyslog over the syslog socket, and there's no `cron` or `maillog`
- The PVE nodes forward too (`rsyslog` only, in `base.yml`) and keep their persistent, capped journal
- fail2ban logs to the journal, so its bans are forwarded as well
- The remote files are RFC 3339 (year, time zone, microseconds)
- Loki and Alloy (packages from apt.grafana.com) run on the log LXC next to rsyslog: Alloy tails `*.log` in `/var/log/remote/` with the labels `host` and `program` from the path, Loki keeps 30 days on its own 16 GB volume (added to the CT by hand with `pct set`, a new mount point in tofu would replace the CT: steps in `playbooks/deploy-loki.yml`). The files stay the source of truth. Loki's port is open to Grafana's and Gatus' host only (`log.fw`), configs sit under `/etc/homelab/` so package upgrades keep AIDE's auto-accept working ([ADR 0043](adr/0043-central-logging-and-loki.md), [`roles/loki`](../ansible/roles/loki/README.md))

Time:
- chrony on every VM, only from NTS servers (PTB and Cloudflare), so the time is authenticated ([ADR 0023](adr/0023-chrony-with-nts.md))
- The LXCs use the host's clock

Cron:
- cronie runs the host cron jobs on the pod VMs and the LXCs

## Home automation

The sensors talk MQTT, their readings end up in Home Assistant and Prometheus. How to add a sensor or rebuild the gateway: [iot.md](iot.md).

![](img/automation.png)

![](img/sensor-reading.png)

![](img/firmware-update.png)

- Data flow: ESP32 → Mosquitto → mqtt-exporter → Prometheus/Grafana, Home Assistant (the HAOS VM on pve-3) subscribes too
- Mosquitto, mqtt-exporter, the OTA server (nginx) and the IoT WiFi (pve-1's card, hostapd + dnsmasq) run in the IoT gateway LXC (`iot`, CT 302), with a second leg on the LAN for the consumers ([ADR 0028](adr/0028-iot-gateway-lxc.md), [ADR 0029](adr/0029-wifi-card-in-the-gateway.md))
- One shared MQTT user, no TLS, plain 1883. Accepted risk: anyone on the IoT WiFi with the password can read and fake every sensor
- Two firewall layers on the LAN leg, ufw alone on the WiFi, nothing routes through the gateway ([iot.md](iot.md#firewall))
- Firmware is pulled from the gateway, nothing connects into the IoT net. Prometheus keeps 15 days, the long-term history is Home Assistant's

## Delivery

How a change gets from git to the machines.

![](img/delivery.png)

Deploying, from the controller:
- `tofu apply` for the VMs and the LXCs
- `ansible-playbook` for the hosts and the apps
- `nixos/update.sh edge` for the NixOS VM
- Semaphore on ctl-1 (a single-board computer outside the cluster) runs scheduled playbooks from a git clone of `main`, kept current by `repo-pull.yml`. Only `vault.yml` and `private.yml` are copied from the controller
- Rollout is pull-based: nothing from outside pushes into the lab. Edge rebuilds from `main` every night, `apps-converge.yml` deploys the config-only apps (Gatus, Homepage, nginx, Prometheus, Grafana, one `deploy-app.yml` import each) from `main` daily, `docs-publish.yml` publishes the hub and the Docmost wiki. Every other app is deployed by hand

Checking:
- `just check` runs the same pre-commit hooks as CI ([ADR 0020](adr/0020-same-checks-locally-and-in-ci.md))
- They cover yamllint, ansible-lint (production profile), shellcheck, actionlint, zizmor, tofu fmt/validate, nix flake check, LikeC4 validate and gitleaks
- Plus small checks for whitespace, private keys and file sizes, and the repo's own: `apps.yml` schema, wiring, rendered units, ADR and C4 checks
- CI has three workflows: `ci.yml` runs the checks on pushes to main and testing and on every PR, `podman.yml` runs every unit through `quadlet -dryrun` on the same triggers, `pages.yml` publishes the LikeC4 site when `architecture/` changes on main
- All GitHub Actions are pinned to a commit SHA
