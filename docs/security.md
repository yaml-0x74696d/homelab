# Security

What the lab protects, from whom, and which file or ADR enforces each control. Current state only. Why each choice was made, and what it costs, is in the linked ADRs.

## Scope

| Data | Where it lives | Backed up by PBS |
|---|---|---|
| Photos | Immich, `photos/` of the pool disk's `data` export | Yes, files from the storage CT, database from pod-3 ([ADR 0013](adr/0013-pbs-file-level-backups.md)) |
| Documents and files | Paperless (`paperless/`) and OpenCloud (`opencloud/`, user spaces and Scans), folders of the `data` export, and the `homelab` share on the pool disk | Yes, files from the storage CT, databases from pod-3 |
| Passwords | Vaultwarden on pod-1 (SQLite) | Yes |
| Logins | Authentik on pod-1 (Postgres) | Yes |
| Backups | PBS datastore on the SATA SSD of pve-3, a second copy on the bay mirror | It is the backup ([ADR 0045](adr/0045-second-backup-copy-on-a-mirrored-usb-bay.md)) |
| Config and secrets | this repo (public), the vault, `private.yml`, tfvars and tofu state on the controller | git, an off-site copy of the private folder ([ADR 0016](adr/0016-ansible-vault-for-secrets.md)) |

- Irreplaceable files are also kept outside the lab. The pool disk has no parity, its data except the media goes into PBS and from there onto the bay mirror. The media has no backup (accepted, [ADR 0044](adr/0044-pool-on-one-disk-pbs-on-the-ssd.md))
- Sensor readings and metrics are low value and not covered here

## Threat model

| Threat | Main controls | What's left |
|---|---|---|
| Attacker on the internet | Only the NetBird VM is forwarded. Its dashboard and API answer the LAN only, probes get 444 and a fail2ban ban (`roles/netbird_server`), CrowdSec adds a blocklist (`roles/crowdsec`, [ADR 0052](adr/0052-crowdsec-on-the-netbird-vm.md)). Certificates via DNS-01, no port 80 | The NetBird VM is the one exposed box |
| Compromised app container | Rootless, one svc user per app, `NoNewPrivileges` by default, no container socket, backends answer only `allow_from` | Root on some pod VMs can edit the DNS zone ([ADR 0034](adr/0034-tls-via-dns-01.md)) |
| Household device on the VPN | `household` group reaches edge on 443 and the DNS relay only, with a client version check ([ADR 0040](adr/0040-netbird-policy-as-code.md)) | Every route on edge:443 is reachable, a login is the only barrier |
| Stolen or lost device | Authentik with MFA for the apps, one-off short-lived setup keys, a peer leaves its group in code | Clients that are already logged in keep their offline data (Vaultwarden) |
| Supply chain (images, providers, actions) | Pinned actions and hooks, provider lock file, image health checks with rollback | Images follow tags, not digests. edge (NixOS) follows nixos-unstable nightly |
| A bad change, mine or a tool's | Same checks locally and in CI, PR to `main`, dry runs first | Whoever can merge to `main` runs code as root on the hosts within a day |

Out of scope:
- Physical access to the nodes. Their disks are not encrypted at rest
- The router, the DNS provider, the alert relay and GitHub themselves
- Denial of service from the internet

## Trust zones and network paths

The zones themselves are in [architecture.md](architecture.md#zones).

| Zone | Filtered by | Inbound |
|---|---|---|
| WAN → router | router port forwards | 443/tcp and 3478/udp, to the NetBird VM only |
| NetBird VM | firewalld, default deny ([`vm-preparation.yml`](../ansible/playbooks/vm-preparation.yml)) and the PVE guest firewall ([`roles/pve_firewall`](../ansible/roles/pve_firewall/README.md)) | 443, STUN. SSH from the LAN, node-exporter and CrowdSec metrics from Prometheus. Egress to the LAN limited to the routing peer, DNS/HTTPS on edge, RELP, PBS |
| VPN | NetBird policies in [`tofu/netbird.tf`](../tofu/netbird.tf) | `admin`: the LAN. `household`: edge 443 and the DNS relay. Built-in all-to-all policy disabled |
| edge | nftables ([`nixos/edge/`](../nixos/edge/)) | 80/443 and 53 from the LAN (VPN arrives as pod-2), SSH from the LAN, node-exporter from Prometheus |
| Pod VMs | ufw (firewalld on pod-3), default deny ([`vm-preparation.yml`](../ansible/playbooks/vm-preparation.yml), [ADR 0026](adr/0026-ufw-as-guest-firewall.md)) | SSH rate-limited from the LAN (Debian), Cockpit from edge only (`cockpit_allow_from`), node-exporter from Prometheus only, each app port from its `allow_from` in `apps.yml` |
| Storage LXC | ufw | SMB from the LAN ([ADR 0017](adr/0017-smb-shares-to-docker-vms.md)) |
| Log LXC | PVE guest firewall | RELP from the known hosts (the PVE nodes too) only ([ADR 0043](adr/0043-central-logging-and-loki.md)), Loki (3100) from Grafana's and Gatus' host only ([ADR 0043](adr/0043-central-logging-and-loki.md)) |
| IoT gateway LXC | PVE guest firewall and ufw, same inbound rules | MQTT from Home Assistant, exporters from Prometheus, SSH. WiFi side: MQTT, firmware HTTP, DHCP. No forwarding ([ADR 0028](adr/0028-iot-gateway-lxc.md)) |
| Squid LXC | PVE guest firewall | The proxy port from the clients in `squid_clients` and the Gatus probe, 80/443 out. A locked IoT gateway or log LXC reaches squid only, no DNS ([ADR 0049](adr/0049-squid-egress-proxy.md)) |
| Build VM | PVE guest firewall (`ipfilter` on its own IP) | SSH from the LAN (key-only, NetBird clients included), Syncthing with ctl-1, node-exporter from Prometheus. Out: SSH to the LAN, the PVE and NetBird APIs, RELP, squid, all to `build_extra_routes`; until it's locked also DNS and 80/443 ([ADR 0068](adr/0068-build-box-as-a-nixos-vm.md)) |
| HAOS VM | PVE guest firewall | HA from Traefik and Homepage, admins direct ([ADR 0030](adr/0030-haos-vm-on-pve-3.md)) |
| PVE nodes | cluster firewall, policy drop for the filtered guests | Management lockdown is written but off (`pve_firewall_host_enabled: false`): SSH and the web UI answer the LAN |
| ctl-1 | ufw | Semaphore's port from its `allow_from`, SSH from the LAN ([ADR 0031](adr/0031-semaphore-on-a-single-board-computer.md)) |

- Nothing from the WAN reaches an app directly ([ADR 0003](adr/0003-netbird-instead-of-port-forwards.md))
- Every app port gets one ufw rule per source (firewalld rich rule on pod-3), generated by `roles/podman_app` from `apps.yml`. The port map lives once ([ADR 0007](adr/0007-group-vars-single-source-of-truth.md))
- Cockpit is reached as `pod-N.<domain>` through Traefik and forward-auth, never directly ([ADR 0014](adr/0014-authentik-as-idp.md))

## Identity and access

Apps:
- Authentik with MFA is the login for the apps ([ADR 0014](adr/0014-authentik-as-idp.md))
- OIDC for the apps that support it, NetBird and Semaphore included. OpenCloud's web client is a public client (PKCE, no secret) and its roles come from a claim: a user in none of the three Authentik groups can't log in. WebDAV from ctl-0 uses an app token the user makes, shown once and revocable
- Forward-auth (`authentik` middleware in [`nixos/edge/traefik.nix`](../nixos/edge/traefik.nix)) for UIs without their own login: the Traefik dashboard, AdGuard Home, Prometheus, the Gatus status page, the Vaultwarden admin page, Excalidraw, Docmost and Cockpit. Docmost keeps its own local login behind it (its OIDC is enterprise-only). Which route gets it is `middlewares:` in `apps.yml`
- Each OIDC app keeps a local admin as break-glass, except Vaultwarden, Actual Budget, linkding and Donetick (SSO only)
- No login on purpose: CyberChef and ntfy (pod-3). Their routes carry only the `local-only` CSP (ntfy: `local-only-ntfy`, which also lets the web app reach topics on ntfy.sh), they are reachable from the LAN and the VPN like every route, and a request that reaches them is trusted. ntfy has no accounts, so anyone on the LAN can read and publish to any topic, nothing secret goes in a topic ([ADR 0064](adr/0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md))
- The PVE and PBS web UIs keep their own login

Hosts:
- SSH is key-only everywhere the repo manages sshd: `roles/vm_base` (no root login, no passwords), `roles/lxc_base` (root by key only), `nixos/base/hardening.nix` (key-only, no forwarding, modern ciphers)
- edge allows local TCP forwarding, so it can serve as a jump host for admin keys ([ADR 0032](adr/0032-edge-vm-traefik-adguard-on-nixos.md))
- The login group vars say how Ansible gets in: admin user plus sudo with `sudo_pass` from the vault on the pod VMs and ctl-1, root by key on the LXCs and the PVE nodes (`ansible/group_vars/<group>.yml`)
- Host keys are trusted on first contact (`StrictHostKeyChecking=accept-new` in [`ansible.cfg`](../ansible/ansible.cfg)). A changed key fails the run. Semaphore keeps its own `known_hosts` on its data dir (`semaphore_known_hosts`)
- edge (NixOS): `users.mutableUsers = false`, sudo for `wheel` only

Automation:
- Semaphore on ctl-1 holds the vault password and its SSH key in its encrypted key store ([ADR 0031](adr/0031-semaphore-on-a-single-board-computer.md))
- ctl-1 as the jumpbox: its own admin key in gpg-agent, the vault password and the tofu files gpg-encrypted at rest, unlocked for 1 h without use and 4 h at most ([ADR 0061](adr/0061-ctl-1-as-the-remote-jumpbox.md), [jumpbox.md](jumpbox.md))
- The build VM: no key and no vault password on it, sudo for `podman` only. The serial console (`qm terminal 198`) logs in as root without a password, so PVE root is root on build. The agent comes forwarded from ctl-1 (`ssh -A`), the vault password is typed every run, the tofu passphrase is kept for 5 minutes. The vars and the gpg tofu files come by Syncthing from ctl-1, the plain tofu state sits in its clone ([jumpbox.md](jumpbox.md#working-on-build))
- OpenTofu uses a PVE API token from the gitignored tfvars ([ADR 0001](adr/0001-tofu-and-cloud-init-for-vms.md)) and a NetBird service user token ([ADR 0040](adr/0040-netbird-policy-as-code.md))
- The PBS client token can add backups and restore, not prune or delete ([`roles/pbs`](../ansible/roles/pbs/README.md))
- The AI assistant works in a sandbox without SSH keys or LAN access ([ADR 0036](adr/0036-ai-assistant-in-a-sandbox.md))

## Secrets

- One Ansible Vault file, `group_vars/all/vault.yml`. The repo holds only `vault.yml.example` with empty keys ([ADR 0016](adr/0016-ansible-vault-for-secrets.md))
- Private values (domain, MACs, keys, ids) live in the gitignored `private.yml`, tfvars and private config overlays. The repo has placeholders ([`.gitignore`](../.gitignore))
- On the controller these sit in an encrypted, off-site-synced folder on secure storage
- App secrets become Podman secrets of the app's svc user and reach the container as env or a read-only file (`Secret=`). The tasks that render and compare them run with `no_log: true` (`roles/podman_app`)
- Files that hold tokens stay out of `--diff` (`diff: false`), for example `/etc/pbs.env` (mode `0600`)
- Scripts pass tokens to curl on stdin (`curl -K -`), so they don't show in `ps`. Hand steps read tokens with `read -rs` ([netbird-by-hand.md](netbird-by-hand.md))
- edge: secrets are placed by hand under `/var/lib/secrets/`, outside the Nix store and git. AIDE watches that folder
- gitleaks runs on every commit and over the full history in CI, `detect-private-key` on every commit ([`.pre-commit-config.yaml`](../.pre-commit-config.yaml))
- CI runs with the example `private.yml` and a dummy vault password, it never sees a real secret

## Host and container hardening

Debian VMs and ctl-1 ([`roles/vm_base`](../ansible/roles/vm_base/README.md)):
- Kernel settings in `/etc/sysctl.d/90-vm-base.conf`, so they survive a reboot: SYN cookies, no ICMP redirects, `rp_filter`, ASLR, no suid core dumps, `kptr_restrict`, IPv6 off
- `rp_filter` is a dial (`vm_base_rp_filter`). It is strict everywhere except pod-2, the routing peer, which needs loose mode for the tunnel's asymmetric paths (`host_vars/pod-2.yml`)
- sshd hardened through the drop-in `/etc/ssh/sshd_config.d/00-homelab.conf` with `validate: sshd -t`
- auditd rules for `shadow`, `passwd`, `sudoers` and `sshd_config`, AppArmor on Debian and SELinux enforcing on pod-3, fail2ban
- unattended-upgrades for Debian-Security only (`dnf-automatic` with security errata on pod-3), no reboot. The role fails when no security source exists ([ADR 0024](adr/0024-ansible-run-os-updates.md))

PVE nodes ([`roles/pve_fail2ban`](../ansible/roles/pve_fail2ban/README.md)):
- fail2ban sshd jail on the journal, like the LXCs. The web UI (8006) has none, it answers the LAN only

LXCs ([`roles/lxc_base`](../ansible/roles/lxc_base/README.md)):
- Unprivileged, SSH key-only, fail2ban sshd jail on the journal, the same unattended-upgrades

The NetBird VM (Rocky Linux 9, [ADR 0051](adr/0051-netbird-vm-on-rocky-linux-9.md)) gets `roles/vm_base` plus `roles/netbird_server` and `roles/crowdsec`: firewalld default deny, SELinux enforcing, fail2ban, extra sysctls and a stricter sshd (`group_vars/netbird_server.yml`), `dnf-automatic` security updates with a reboot window.

edge ([`nixos/base/hardening.nix`](../nixos/base/hardening.nix), [ADR 0050](adr/0050-nixos-for-edge.md)):
- nftables default deny, each host opens only its own ports
- Kernel boot hardening (`slab_nomerge`, `init_on_alloc/free`, `debugfs=off`) and sysctls (ptrace scope, no unprivileged BPF, no kexec, no sysrq)
- AppArmor, auditd, fail2ban with increasing ban times
- Nightly `system.autoUpgrade` with a reboot window

Podman apps ([ADR 0021](adr/0021-podman-quadlets.md), [podman-layout.md](podman-layout.md)):
- Rootless quadlets, one svc user per app, no Docker and no container socket
- `NoNewPrivileges=true` unless an app opts out, capabilities dropped and the root filesystem read-only where `apps.yml` sets it (`drop_caps`, `read_only`)
- Config mounted read-only, data under `/srv/apps/<app>` owned by the svc user
- Every container has a health check or a stated reason not to (`healthcheck: false`), `podman auto-update` rolls back an image that fails it ([updates.md](updates.md))

## Integrity and detection

- AIDE on every Debian and EL host and on edge, daily, alerts with counts only ([ADR 0009](adr/0009-aide-with-manual-accept.md), [`roles/aide`](../ansible/roles/aide/README.md))
- Changes are accepted by hand after reading the diff. `update.yml` accepts on its own only if the check right before was clean
- The SHA256 of each accepted database is kept off the host, on the controllers. A mismatch alerts and stops the run
- The hashes sync between ctl-0 and ctl-1 with Syncthing, LAN only, with versions on ctl-0 ([ADR 0039](adr/0039-syncthing-between-ctl-0-and-ctl-1.md))
- login-notify pushes every SSH and PVE web login on the nodes ([`roles/login_notify`](../ansible/roles/login_notify/README.md))
- Gatus checks every route, host and PVE node, takes heartbeats from the backups and Semaphore's runs, and watches the thin pool and zpool fill through Prometheus ([ADR 0027](adr/0027-gatus-generated-from-apps-map.md))
- Prometheus and Grafana for metrics ([ADR 0041](adr/0041-grafana-dashboards-as-code.md))
- Logs go over RELP to the log LXC, 90 days, from every guest and the PVE nodes. fail2ban's bans are in them too ([ADR 0043](adr/0043-central-logging-and-loki.md))
- Loki on the log LXC makes them searchable for 30 days, the `lab-security` dashboard and Grafana's alert rules (failed SSH logins, password logins, bans, logins from unknown addresses) read it ([ADR 0043](adr/0043-central-logging-and-loki.md))
- The NetBird VM is watched from outside it, so root there can't silence it: the PVE firewall logs its LAN drops, IPv6 and egress off the allowlist, pod-2 logs overlay flows and hashes the network map, ctl-1 forwards every NetBird audit event. 16 Grafana rules, critical ones at ntfy priority 5 ([how it works](netbird-wan-detection.md), [ADR 0071](adr/0071-netbird-wan-detection-and-containment.md))
- The [NetBird incident runbook](netbird-egress-runbook.md) maps each alert to a step: block a peer or cut all routing at pod-2, isolate the VM, snapshot and logs, rebuild and rotate. Each is a Semaphore template with an undo
- ntfy is the one alert path: PBS, AIDE, login-notify, image updates, Gatus and Grafana's log rules, which send the host and a count only ([ADR 0019](adr/0019-ntfy-single-alert-channel.md))
- Time is authenticated with NTS, so logs and TOTP agree ([ADR 0023](adr/0023-chrony-with-nts.md))

## Backup and recovery

- PBS on pve-3, file-level from each pod VM, every evening ([ADR 0013](adr/0013-pbs-file-level-backups.md), [`roles/pbs`](../ansible/roles/pbs/README.md))
- Databases are dumped first (`pg_dump`, SQLite `.backup`), then `/srv/apps` is pushed
- A failed run alerts through ntfy, a missing heartbeat through Gatus
- The token has `DatastoreBackup` on one datastore only. The three hosts share it
- No VM images: VMs are rebuilt from code and the data restored ([bootstrap.md](bootstrap.md))
- The restore rehearsal is written up in [restore-rehearsal.md](restore-rehearsal.md), a run on Podman only is due
- Backups are not client-side encrypted. The datastore sits on the node's own disk

## Encryption

In transit:
- Let's Encrypt certificates through DNS-01 on every user-facing name, HTTP only redirects ([ADR 0034](adr/0034-tls-via-dns-01.md))
- Traefik to the backends is plain HTTP on the LAN, PVE, PBS and Cockpit are HTTPS with self-signed certificates
- VPN traffic is WireGuard
- SMB3 only, `smb encrypt = desired`, clients mount with `vers=3.1.1` ([ADR 0017](adr/0017-smb-shares-to-docker-vms.md))
- LAN DNS goes upstream over DoT/DoH ([`nixos/edge/adguard.nix`](../nixos/edge/adguard.nix))
- RELP and MQTT are plain text on the LAN

At rest:
- The vault is encrypted with Ansible Vault, the controller's private folder sits on encrypted secure storage
- Semaphore encrypts its key store (`semaphore_key_encryption`)
- The three Proxmox nodes are encrypted: LUKS on every disk, unlocked by the TPM while Secure Boot is on ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md)). ctl-1 has no TPM and the guest disks are not encrypted at rest

## Supply chain and change control

- GitHub Actions pinned to commit SHAs, each job with only the token permissions it needs (`contents: read` for the checks), `persist-credentials: false`, audited by zizmor ([`.github/workflows/`](../.github/workflows/))
- pre-commit hooks pinned to commit SHAs
- OpenTofu providers: `netbirdio/netbird` pinned exactly, `bpg/proxmox` at `~> 0.124` (any 0.x from 0.124 on), both checked against the hashes in `tofu/.terraform.lock.hcl`
- NixOS: `nixos/flake.lock` in git, but edge moves to the newest nixos-unstable every night ([ADR 0050](adr/0050-nixos-for-edge.md))
- Images: fully qualified names (`scripts/check_wiring.py`), floating tags for apps, major tags for databases, Authentik one release series at a time ([updates.md](updates.md))
- The same checks run locally (`just check`) and in CI: lint, `apps.yml` schema, wiring, ADR and C4 checks, gitleaks ([ADR 0020](adr/0020-same-checks-locally-and-in-ci.md))
- `just render` keeps `rendered_config/` in git, so a unit change shows in the diff. `just quadlet` runs every unit through `quadlet -dryrun`
- Small fixes go to `testing`, `main` only through a PR with the `checks` job green. Commits are not signed
Data shared with pod-3 (virtiofs, [ADR 0053](adr/0053-virtiofs-for-pod-3-data.md), `roles/pve_virtiofs`, `roles/pod_virtiofs`, `roles/podman_app`):
- uid model: the guest sees the host's numeric ids 1:1. One shared data user, `ocdata` (host uid 102900, in the storage CT 2900), owns what OpenCloud, Jellyfin and Paperless touch. Each of the three maps one container uid onto it (`UIDMap=+<uid>:@102900:1`, plus one extra `/etc/subuid` and `/etc/subgid` line for that app's svc user, from `data_uid` in `apps.yml`). Their own files outside the shares stay with their svc user. Immich keeps its own uid (2080) on `photos/`, which `ocdata` doesn't own
- SELinux: the shares are mounted with `context="system_u:object_r:container_file_t:s0"`, so every container's label may use them, nothing needs `:z` or `:Z`, and the guest can't write labels onto the host's files. Expect a clean `ausearch -m AVC` after a deploy
- Isolation between the three apps on the data is which folders each gets mounted, not the uid. Jellyfin gets its libraries read-only, Paperless the originals and the scans inbox, OpenCloud its own root. A compromised one can touch what it has mounted, and as ocdata anything the others wrote in it
- The export only holds app data: PBS datastores, Time Machine, `homelab` and the Samba shares are never exported. Marker file and stub folder keep an app from starting on an empty folder when a disk is missing
- The guest mounts the shares `nofail` and AIDE leaves them out (`aide_excludes_by_group`), the pod VM's own PBS job never reads them (`pod_virtiofs` fails the run if `pbs_archives` names a path on one)
- virtiofsd runs as root on pve-3 and exposes `xattr`, not ACLs. A hung virtiofsd needs a VM stop and start

- Deploys start dry: `--check --diff`, `tofu plan` with targeted applies, `update.sh` builds before it switches. Stateful VMs have `prevent_destroy` ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md))

## Accepted risks

Collected from the ADRs, one line each. The ADR has the reasoning.

| Risk | ADR |
|---|---|
| Traefik talks plain HTTP to the backends on the LAN | [0034](adr/0034-tls-via-dns-01.md) |
| Root on edge, the NetBird VM, pod-1 or pod-2 can edit the whole DNS zone | [0034](adr/0034-tls-via-dns-01.md) |
| A stolen wildcard key covers every name under the domain | [0034](adr/0034-tls-via-dns-01.md) |
| App hostnames are public through certificate transparency logs | [0034](adr/0034-tls-via-dns-01.md) |
| Household peers reach every route on edge:443, admin routes included | [0040](adr/0040-netbird-policy-as-code.md) |
| The LAN sees pod-2 for every VPN peer, no per-person audit trail | [0040](adr/0040-netbird-policy-as-code.md) |
| The NetBird token lives up to a year and is rotated by hand | [0040](adr/0040-netbird-policy-as-code.md) |
| NetBird setup keys are plaintext in the local tofu state | [0040](adr/0040-netbird-policy-as-code.md) |
| The NetBird provider has no registry signature, only lock file hashes | [0040](adr/0040-netbird-policy-as-code.md) |
| A merge to `main` runs as root on the Debian hosts within a day | [0031](adr/0031-semaphore-on-a-single-board-computer.md) |
| A merge to `main` is root on edge by the next night | [0050](adr/0050-nixos-for-edge.md) |
| edge runs a newer nixpkgs than `flake.lock` and CI tested | [0050](adr/0050-nixos-for-edge.md) |
| One password unlocks every secret | [0016](adr/0016-ansible-vault-for-secrets.md) |
| Whoever gets into the secure storage has the vault and its password | [0016](adr/0016-ansible-vault-for-secrets.md) |
| The PVE API token for OpenTofu has full control of the cluster | [0001](adr/0001-tofu-and-cloud-init-for-vms.md) |
| Changes made during an update go into the AIDE baseline unreviewed | [0009](adr/0009-aide-with-manual-accept.md) |
| `/dev` on the PVE nodes is not watched by AIDE | [0009](adr/0009-aide-with-manual-accept.md) |
| Root on either controller can rewrite the other's AIDE hashes | [0039](adr/0039-syncthing-between-ctl-0-and-ctl-1.md) |
| `aide_accept=yes` in Semaphore accepts without a second look | [0031](adr/0031-semaphore-on-a-single-board-computer.md) |
| SSH host keys are trusted on first contact | [0031](adr/0031-semaphore-on-a-single-board-computer.md) |
| edge allows SSH local forwarding, a jump host for admin keys | [0032](adr/0032-edge-vm-traefik-adguard-on-nixos.md) |
| Anyone who knows the ntfy topic can read and post, login alerts include user and source IP | [0019](adr/0019-ntfy-single-alert-channel.md) |
| One Gatus push token is shared, any pod VM can fake a heartbeat | [0027](adr/0027-gatus-generated-from-apps-map.md) |
| pod-1, pod-3, the storage CT, pve-3 and the NetBird VM reach Gatus directly, without Authentik | [0027](adr/0027-gatus-generated-from-apps-map.md) |
| Logs cross the LAN in plain text, the log LXC is a single copy | [0043](adr/0043-central-logging-and-loki.md) |
| Loki has no login: anything on Grafana's or Gatus' host can read every log and push fake lines | [0043](adr/0043-central-logging-and-loki.md) |
| The ntfy topic is stored in Grafana's database, the log alert rules only run while Grafana does | [0043](adr/0043-central-logging-and-loki.md) |
| Anyone on the IoT WiFi can read and fake sensors and trigger a flash, MQTT is plain text | [0028](adr/0028-iot-gateway-lxc.md) |
| Squid checks TLS by name and doesn't decrypt: domain fronting inside an allowed CDN gets through. Squid down means no apt and no pushes from the locked clients | [0049](adr/0049-squid-egress-proxy.md) |
| Authentik is a single point of failure for logins | [0014](adr/0014-authentik-as-idp.md) |
| The media on the pool disk has no parity and no backup | [0044](adr/0044-pool-on-one-disk-pbs-on-the-ssd.md), [0013](adr/0013-pbs-file-level-backups.md) |
| The PBS token can't prune, retention is set by hand on the server | [0013](adr/0013-pbs-file-level-backups.md) |
| edge, the LXCs and ctl-1 have no PBS backup, they are rebuilt from code | [0013](adr/0013-pbs-file-level-backups.md), [0031](adr/0031-semaphore-on-a-single-board-computer.md) |
| One shared data uid (`ocdata`) for OpenCloud, Jellyfin and Paperless on pod-3: any of the three can read and change what the others keep on the shares | [0053](adr/0053-virtiofs-for-pod-3-data.md) |
| The media has no parity and no backup, and the pod-3 VM has no live migration or snapshot with virtiofs attached | [0053](adr/0053-virtiofs-for-pod-3-data.md) |
| OpenCloud's idm (users, the ids in the spaces' xattrs) is backed up as a live file copy, not a dump, and the pinned rolling image only moves by hand | [0054](adr/0054-opencloud-as-the-drive.md) |
| An image update can break a service between two weekly runs | [0021](adr/0021-podman-quadlets.md) |
| pod-1 and pod-2 run Podman under AppArmor, not SELinux | [0047](adr/0047-pod-3-on-rocky-linux-10.md) |

## Reporting

Problems: open an issue on [GitHub](https://github.com/yaml-0x74696d/homelab/issues). Describe what and where (file and line), leave out working exploit details.
