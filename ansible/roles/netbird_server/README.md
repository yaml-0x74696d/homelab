# netbird_server

- The host side of the NetBird VM (Rocky Linux 9): nginx in front of the containers, certbot certificates, the lan-only fail2ban jail, kernel args, the nightly reboot, the firewall tripwire
- The NetBird containers themselves are `apps/netbird` (`roles/podman_app`), the community blocklist is `roles/crowdsec`. Why: [ADR 0051](../../../docs/adr/0051-netbird-vm-on-rocky-linux-9.md), [ADR 0052](../../../docs/adr/0052-crowdsec-on-the-netbird-vm.md)

## Runs on

- The `netbird_server` group (host `netbird`), in `playbooks/deploy-netbird.yml`, after `roles/podman_app` (the loopback ports have to be there) and before `roles/crowdsec` (it reads nginx's logs)
- Order on a new VM: `tofu apply`, `vm-preparation.yml -l netbird`, `base.yml -l netbird`, `deploy-netbird.yml`, `aide.yml -l netbird`, `deploy-pbs.yml -l netbird`, `deploy-login-notify.yml -l netbird`

## How it works

1. Installs certbot + the Cloudflare plugin (EPEL), `policycoreutils-python-utils`, grubby, and nginx from the AppStream module stream `netbird_server_nginx_stream`
2. SELinux: `http_port_t` on the two backend ports (`netbird_server_port`, `netbird_dashboard_port`), and `httpd_can_network_relay`, without which `httpd_t` may not connect to an `http_port_t` port at all. No `httpd_can_network_connect`: nginx reaches the http, cache and proxy port types, not every port
3. `/etc/letsencrypt/cloudflare.ini` (mode `0600`, `no_log`) from `cf_token`, then `certbot certonly` with DNS-01 for `nb.<domain>`: no port 80, and it works before the name points at this VM. `certbot-renew.timer` renews, the deploy hook reloads nginx
4. `/etc/nginx/netbird-forwarded.conf` (the `X-Real-IP` and `X-Forwarded-*` headers, set to `$remote_addr`, included in every proxy location because a location with its own `proxy_set_header` drops the server-level ones), then `/etc/nginx/nginx.conf`, one file, checked with `nginx -t -c` before it lands (the cert has to exist first, hence step 3):
   - `geo $from_lan` on `lan_cidr`. VPN peers arrive masqueraded from pod-2, so they count as LAN
   - WAN reaches `/signalexchange.SignalExchange/` and `/management.ManagementService/` (`grpc_pass` to the server container, one day timeouts) and `/relay` (websocket)
   - `/`, `/api`, `/oauth2` and `/ws-proxy/` are LAN only. Anyone else gets `return 444` (a silent close)
   - A request for another name, or none, gets no certificate (`ssl_reject_handshake`)
   - `X-Forwarded-For` is set to the client address, never passed on: the server trusts `127.0.0.1` for it
   - `limit_conn` per WAN address on the gRPC and relay paths (`netbird_server_limit_conn`). LAN clients aren't counted
5. fail2ban (installed by `vm_base`): defaults `maxretry 3`, `bantime 1h` growing with repeat offenders, and the jail `nginx-lan-only` for a `444` in nginx's access log (5 hits in 10 minutes). The ban action is the EL package default (firewalld)
6. Kernel args with `grubby` (`slab_nomerge`, `init_on_alloc=1`, `init_on_free=1`, `page_alloc.shuffle=1`, `randomize_kstack_offset=on`, `debugfs=off`). They apply at the next boot. kdump is removed and `crashkernel=` dropped ([ADR 0059](../../../docs/adr/0059-no-kdump-on-the-netbird-vm.md)), the reserved memory goes back to the apps
7. `netbird-reboot.timer`: every night at the start of the reboot window (`netbird_reboot_window` in `schedules.yml`, 03:00 to 04:00) plus a random delay. The script reboots only when `needs-restarting -r` says so and the time is inside the window. `dnf-automatic` (`roles/vm_base`) installs the security updates, this restarts the VM for them
8. `netbird-tripwire.timer`: every `netbird_server_tripwire_interval` (30 minutes, first 5 minutes after boot) one TCP connect to the router on port 9 (`netbird_server_tripwire_port`), with bash's `/dev/tcp` and a 3 second `timeout`, no extra package. The PVE firewall's LAN drop on this VM catches it, so the node logs a level 4 `DROP` line (`roles/pve_firewall`) for it every interval. That line is the heartbeat of the O1 alert: no line in 2.5 intervals means the drop, the node's log or the path to Loki broke. The O1 alert itself leaves out exactly this destination and port. A timeout is the good case. An answer (connect or refused) means the drop is gone and the unit fails. The unit runs as a dynamic user without capabilities and may only reach the router (`IPAddressAllow`)

## Ingress observations

nginx sends a second access log to the local syslog socket under
`netbird_ingress`. The journal forwarder sends it to Loki. Each JSON record
contains the source class, route class, HTTP status and upstream status.
Source class follows nginx's LAN rule, so masqueraded VPN peers count as LAN.
Client addresses, paths, query strings and headers stay out of this stream.
Fail2ban and CrowdSec keep their existing local access log.

On an existing NetBird VM, deploy just the validated nginx config and reload
handler from `ansible/`:

```bash
ansible-playbook playbooks/deploy-netbird.yml --limit netbird --tags netbird_ingress
```

In Grafana Explore, query `{host="netbird", program="netbird_ingress"}`.
For a LAN-only API test, a LAN request without credentials can receive an
upstream `401`. The same request from the WAN should show status `444` with
no recorded upstream status. Upstream connection errors can also generate
an upstream status, so use the expected response for the test.

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `netbird_server_fqdn` | `netbird_fqdn` | Name nginx serves and the cert is for |
| `netbird_server_lan_cidr` | `lan_cidr` | Who may reach the dashboard, api and oauth2, everyone else gets a silent close there |
| `netbird_server_backend_port` | `netbird_server_port` | The netbird server container's http port on 127.0.0.1 |
| `netbird_server_dashboard_port` | `netbird_dashboard_port` | The dashboard container's http port on 127.0.0.1 |
| `netbird_server_nginx_stream` | `1.26` | nginx module stream from appstream |
| `netbird_server_acme_email` | `admin@{{ domain }}` | Contact address for expiry notices |
| `netbird_server_acme_propagation` | `30` | Seconds the cloudflare plugin waits for the txt record |
| `netbird_server_cf_token` | `cf_token` | Cloudflare token with dns edit (vault) |
| `netbird_server_cf_ini` | `/etc/letsencrypt/cloudflare.ini` | Credentials file of the plugin, mode 0600 |
| `netbird_server_limit_conn` | `true` | Limit connections per wan ip on the grpc and relay paths |
| `netbird_server_limit_conn_max` | `100` | Connections per wan ip |
| `netbird_server_f2b_maxretry` | `3` | fail2ban default maxretry (the sshd jail) |
| `netbird_server_f2b_bantime` | `1h` | fail2ban default bantime, it grows with repeat offenders |
| `netbird_server_probe_maxretry` | `5` | Wan hits on lan-only paths before a ban |
| `netbird_server_probe_findtime` | `10m` | Window for those hits |
| `netbird_server_kernel_args` | see `defaults/main.yml` | Kernel command line arguments added with grubby |
| `netbird_server_kdump` | `false` | Keep kdump. false removes its package and the crashkernel reservation |
| `netbird_server_kdump_package` | `kexec-tools` | The package that brings kdump and resets crashkernel on kernel updates |
| `netbird_server_reboot_window` | `netbird_reboot_window` | lower and upper (HH:MM), the nightly reboot only happens in between |
| `netbird_server_reboot_delay` | `45min` | Random delay after the window opens, shorter than the window |
| `netbird_server_prefer_ipv4` | `true` | Sort IPv4 first in getaddrinfo (/etc/gai.conf), so programs don't try the rejected IPv6 out first |
| `netbird_server_tripwire_target` | `gateway_ip` | Address the tripwire probes, one the PVE firewall's LAN drop covers and that answers ARP (the router) |
| `netbird_server_tripwire_port` | `netbird_tripwire_port` | TCP port of the probe, nothing may listen there. The O1 alert leaves out exactly this address + port |
| `netbird_server_tripwire_interval` | `netbird_tripwire_interval` | systemd time span between probes, the heartbeat alert fires after 2.5 times this |
| `netbird_server_tripwire_timeout` | `3` | Seconds the probe waits, a timeout is the good case (dropped) |
| `netbird_server_tripwire_boot_delay` | `5min` | First probe after boot, systemd time span |
<!-- settings:end -->

Group vars of the VM (`group_vars/netbird_server.yml`): login, cockpit off, the extra sshd lines (explicit `Ciphers`, `KexAlgorithms`, `MACs`), the extra sysctls (IPv6 stays on, user namespaces stay on for rootless Podman) and the firewalld rules (443/tcp and 3478/udp from anywhere, SSH from the LAN, node-exporter and the CrowdSec metrics from Prometheus only).

## Secrets

| Vault key | What |
|---|---|
| `cf_token` | DNS-01, the DDNS token |
| `vault_netbird_datastore_key` | Encrypts fields in `store.db`. Has to match the store, a new key makes it unreadable |
| `vault_netbird_relay_secret` | The built-in relay's shared secret |
| `vault_netbird_oidc_client_secret` | The Authentik provider's secret. Goes into the connector, see the cutover (`netbird_oidc_client_id` in `private.yml` is the id) |
| `vault_netbird_session_cookie_key` | Key for the embedded IdP's session cookies |
| `vault_netbird_owner_hash` | Optional local break-glass admin, with `netbird_owner_email` in `private.yml` |

The NixOS VM in the PBS dump keeps its own secrets as files in `/var/lib/secrets/netbird/`, a rollback needs nothing from the vault.

## Cutover

From the NixOS VM (VMID 250, `.250`) to the Rocky VM. The old VM is restored as VM 259 first, so the new VM can take VMID 250 and the old VM stays as the rollback. All commands as root on pve-2 unless noted, the rest from ctl-0.

pve-2's thin pool is small (`lvs pve`, 28 GB): 250 and a restored 259 don't fit together, a full pool pauses the other VMs on the node (`io-error`, `qm resume` after freeing space). Without the room there is no 259: after step 1 start 250 once more, stop its services, copy `store.db` and `events.db` off it (with the services stopped there is no `-wal`, a plain `scp` is consistent), then `qm destroy 250 --purge` and go on with step 3. NetBird stays down until step 5, the PBS dump is the only rollback (step 8, last resort). That is how the 2026-12-06 cutover ran, so the firewall defaults have no 259.

### 0. Before

- Vault: the keys above. `vault_netbird_datastore_key` is `cat /var/lib/secrets/netbird/datastore-key` of the old VM, character for character
- `private.yml`: `macs.netbird_rocky` (a new MAC). `network.yml`: `netbird_build_ip` is `.251` (it is the default). `terraform.tfvars`: `rocky9_image_sha256`
- Version: the new server must be the same version as the live one or newer, the store only migrates forward. On the old VM `netbird-mgmt --version`, then `tag` of `apps/netbird` in `apps.yml` (`0.83.2-ubi`) is the same or newer. Raise the tag, never lower it
- Authentik: the existing provider and application `netbird`, changed in place (the old dashboard login stops working). Client type confidential, grant types authorization code and refresh token, signing key set, no encryption key, the scopes `openid email profile offline_access`, claims in the id token. Add the redirect URIs, both strict: `https://nb.<domain>/oauth2/callback` and `https://nb.<domain>/oauth2/logout/callback`, the old ones stay for a rollback. The client id stays, it is `netbird_oidc_client_id`, the secret goes into the vault. Identity provider setup: NetBird's docs, "Authentik with NetBird Self-Hosted"
- `ansible/aide/netbird.sha256` (the NixOS VM's AIDE hash, gitignored) is deleted before the first `vm-preparation.yml` run on the new VM (it is the first to use the hash), or the run stops on a hash mismatch
- Router: nothing changes yet. Phone and a laptop with the NetBird client on mobile data ready for the checks
- Remote fallback for the two weeks: the router's WireGuard (independent of the cluster), set up on the phone and a laptop before anything starts. Turn the NetBird client off first when it is used, both route the LAN CIDR and collide ([netbird_agent](../netbird_agent/README.md))
- Authentik: note the provider's subject mode (Advanced protocol settings). The new provider must use the same one as the old login, or the `sub` values differ and the migrated user ids match nobody
- Be on the LAN, with the client on ctl-0 stopped (`netbird down`): VPN and LAN DNS drop while this runs

### 1. Dump the old VM

```
qm shutdown 250 --timeout 180
vzdump 250 --mode stop --storage pbs && pvesm list pbs --vmid 250
```

- 250 goes down first and is not started again: no write after the dump is lost, and the same MAC and IP never run twice. NetBird is out from here until 259 is up in step 2, established tunnels keep running
- The dump has to be listed. It is the rollback of last resort and the source of VM 259

### 2. Keep the old VM as VM 259

```
qmrestore pbs:backup/vm/250/<time from pvesm list> 259 --storage local-lvm
qm set 259 --onboot 0
qm start 259
```

- `--onboot 0` right after the restore: 259 has the same MAC and `.250` as the new 250, and two VMs with one MAC and IP must never boot together (a pve-2 reboot would start both). While 259 is the live VM, start it by hand after a node reboot
- 259 runs the NixOS config's nightly `autoUpgrade` from `main`. Once this change is merged `main` has no `netbird` host, the run fails every night. That is harmless, 259 is powered off after the cutover
- Check that NetBird works on 259: the dashboard (`https://nb.<domain>`), `netbird status` on pod-2 shows the management and signal connected
- Then remove 250 from the host and from tofu. 259 is not in tofu:

```
qm destroy 250 --purge
cd tofu && tofu state rm proxmox_virtual_environment_vm.netbird
```

- From here the PBS dump and VM 259 are the rollback. `tofu plan` shows one create, the Rocky VM

### 3. Build the Rocky VM beside it

```
cd tofu && tofu apply -target=proxmox_download_file.rocky9 -target=proxmox_virtual_environment_vm.netbird
```

- It becomes VM 250 on `netbird_build_ip` (`.251`) with `macs.netbird_rocky`. The agent wait of a fresh VM: [tofu README step 5](../../../tofu/README.md#5-guest-agent-on-a-fresh-build)
- `deploy-pve-firewall.yml` renders `netbird.fw` for the VMIDs in `pve_firewall_netbird_vmids`. With a 259, add it there and to `pve_firewall_netbird_coturn_vmids` with `-e` (it keeps coturn's ports: TCP 3478, 5349, the relay range), the new 250 does not. It also lets the log LXC take RELP from both `.250` and the build address
- For the first login through the dashboard set `netbird_owner_email` (`private.yml`) and `vault_netbird_owner_hash` before the first deploy, step 6 needs that owner
- Then, from `ansible/`:

```
ssh-keygen -R <netbird_build_ip>                        # on ctl-0 and in Semaphore's known_hosts on ctl-1, a rebuilt VM
ansible-playbook playbooks/push-keys.yml -l netbird     # first login
ansible-playbook playbooks/deploy-pve-firewall.yml      # the log lxc takes RELP from the build address
ansible-playbook playbooks/vm-preparation.yml -l netbird
ansible-playbook playbooks/base.yml -l netbird
ansible-playbook playbooks/deploy-netbird.yml
```

- The first `deploy-netbird.yml` starts the containers on an empty store, a fresh account. That is only for the dry run
- On the new VM: `sudo aide --config=/etc/aide.conf --config-check` must succeed. The role reads `aide --version` and writes the 0.16 syntax only for 0.16 (`aide_pre_017`), Rocky 9.9 ships 0.19

### 4. Dry run with a copy of the store

On the LAN only, nothing on the WAN or in DNS changes. The copy is made on the old VM (259) with sqlite's online backup, through ctl-0. root logs in by key on the NixOS VM, `admin` has no sudo password (immutable users). The VM has no `sqlite3`, `nix shell` brings it:

```
# ctl-0: where the store really is, then copy the database files off 259
ssh root@<netbird_ip> 'ls -d /var/lib/netbird*; ls -l /var/lib/netbird-mgmt/data'
ssh root@<netbird_ip> 'set -e; D=/var/lib/netbird-mgmt/data; rm -rf /root/store-copy; mkdir /root/store-copy; n=0
  for f in store events; do [ -f "$D/$f.db" ] || continue; nix shell nixpkgs#sqlite -c sqlite3 "$D/$f.db" ".backup /root/store-copy/$f.db"; n=$((n+1)); done
  [ "$n" -gt 0 ] || { echo "no store db in $D" >&2; exit 1; }'
mkdir -p ~/netbird-store && rm -f ~/netbird-store/*.db && scp root@<netbird_ip>:/root/store-copy/*.db ~/netbird-store/ && ls -l ~/netbird-store
```

- check: the data dir. `/var/lib/netbird-mgmt/data/` is the likely one (nixpkgs' state dir of the management service plus `data`), the first `ls` shows it. Change `D` if it differs. The script stops when it finds no `store.db` or `events.db`, an empty copy is never used
- check: `nix shell` needs the flakes feature on the VM. If it says no: stop the services (step 5.1) and `cp` the `*.db` files with their `-wal` and `-shm`, then open the copy once with the new tool. That is only for the final copy, the dry run runs against the live VM
- Run the IdP migration on the copy, on ctl-0 (the tool is a CGO binary, a current distro runs it, the EL 9 glibc may not). Details in step 6, run it with `--dry-run` first
- Copy the migrated `store.db` and `events.db` to the new VM, owned by the container's user. The data dir is `/srv/apps/netbird/data`, uid 1000 inside the container. `idp.db` (the embedded IdP, with the connector) is not part of the copy and stays as it is:

```
ssh <admin>@<netbird_build_ip> 'sudo systemctl --user -M svc-netbird@.host stop netbird-pod.service'
scp ~/netbird-store/store.db ~/netbird-store/events.db <admin>@<netbird_build_ip>:/tmp/
ssh <admin>@<netbird_build_ip> 'set -e; D=/srv/apps/netbird/data
  sudo install -d -o svc-netbird -g svc-netbird $D
  sudo rm -f $D/store.db $D/store.db-wal $D/store.db-shm $D/events.db $D/events.db-wal $D/events.db-shm
  sudo install -o svc-netbird -g svc-netbird -m 0660 /tmp/store.db /tmp/events.db $D/
  sudo rm /tmp/store.db /tmp/events.db
  sudo -u svc-netbird podman unshare chown -R 1000:0 $D'
```

- The old `-wal` and `-shm` files of the dry run's empty store go first: a stale `-wal` next to a copied `store.db` corrupts it. `install -o svc-netbird` comes before `podman unshare chown`, the unshare only maps the files its own user owns
- Start it again (`systemctl --user -M svc-netbird@.host start netbird-pod.service` as root), then test from a LAN machine with a hosts entry (`<netbird_build_ip> nb.<domain>`): `curl -sk -o /dev/null -w '%{http_code}\n' https://nb.<domain>/api/accounts` gives `401`, the dashboard loads
- The login through Authentik needs the connector, step 6. Peers are not switched in the dry run: the old VM still serves the real ones. Remove the hosts entry afterwards and stop the pod again

### 5. Cutover

1. Stop NetBird on the old VM (259): `ssh root@<netbird_ip> systemctl stop netbird-management netbird-signal nginx coturn`. The peers keep their tunnels, new connections and logins fail from here. Take the final copy at once, step 4 again (with the services stopped the `.backup` still works, or `cp` the files)
2. The IdP migration, step 6, on the final copy. Copy the result to the new VM like in step 4
3. Power off 259: `qm shutdown 259`
4. The new VM takes over `.250` and the old MAC: delete `netbird_build_ip` from `network.yml` and `macs.netbird_rocky` from `private.yml`. Then

```
cd tofu && tofu plan -target=proxmox_virtual_environment_vm.netbird   # one change: network_device + initialization, no replace
tofu apply -target=proxmox_virtual_environment_vm.netbird
qm shutdown 250 && qm start 250                                       # a new MAC needs a full stop, cloud-init applies the new address at boot
```

   Never apply a plan that replaces the VM ([ADR 0005](../../../docs/adr/0005-prevent-destroy-on-stateful-vms.md)). If cloud-init keeps the old address, set it on the VM by hand (`nmcli`) and fix the cloud-init drive afterwards
5. Router: delete the forwards for 5349 (tcp + udp) and the relay range (udp). Keep 443/tcp and 3478/udp. If the router binds a forward to the device's MAC, nothing to do, the MAC is the old one
6. `ssh-keygen -R <netbird_ip>` on ctl-0 and in Semaphore's `known_hosts` on ctl-1 (`.250` was the NixOS VM's key). Then `ansible-playbook playbooks/deploy-netbird.yml` once more (the host is on `netbird_ip` now), `deploy-pve-firewall.yml`, `deploy-app.yml -e app=prometheus`, `-e app=gatus`, `-e app=homepage`, `deploy-pbs.yml -l netbird`, `aide.yml -l netbird`

### 6. The IdP migration (embedded IdP)

NetBird's embedded IdP (Dex) takes over login, Authentik becomes a connector in it. The migration re-encodes the user ids in the store so they belong to that connector. Per NetBird's docs ("External IdP to Embedded IdP"), tool `netbird-idp-migrate` from the release of the tag in `apps.yml`. In v0.83.2 a connector made through the dashboard or API gets a generated id (`authentik-<xid>`), and `config.yaml` cannot hold static connectors. So the connector is made on the new server first and its id goes into the migration:

1. On the new VM with its fresh store (step 3, break-glass owner set): log in as that owner and create the connector. Dashboard, Settings, Identity Providers, type OIDC, name `Authentik`, issuer `https://auth.<domain>/application/o/netbird/`, the client id and secret of the Authentik provider (subject mode as noted in step 0, the same as the old login). Or `POST /api/identity-providers` with a PAT
2. Read the id the server gave it: `curl -s -H "Authorization: Token <pat>" https://nb.<domain>/api/identity-providers` (hosts entry on the LAN during the dry run), the `id` of the Authentik entry. The connector lives in `idp.db` of the new server. The store copy of step 4 only replaces `store.db` and `events.db`, so the connector stays. It is made once, the final run of step 5 reuses the same id
3. `connector.json` and a minimal `management.json` (the store key) in `~/netbird-store`, written from the vault: `ansible-playbook playbooks/netbird-idp-files.yml -e netbird_idp_connector_id=<id from step 2>`. In v0.83.2 the id came back without the `authentik-` prefix, take it as the API gives it
4. The tool, from the release of the tag in `apps.yml`, checked against `netbird_<version>_checksums.txt`: `netbird-idp-migrate_<version>_linux_amd64.tar.gz`
5. Dry run, then the real one, on the copy in `~/netbird-store` (run from there). The live VM has no IdP manager (`ManagerType none`), so there is no user info to fetch from Authentik: `--skip-populate-user-info`. `--skip-config`, the combined server has no `management.json`:

```
export NETBIRD_IDP_SEED_INFO=$(base64 < connector.json | tr -d '\n')
netbird-idp-migrate --config management.json --datadir ~/netbird-store --domain nb.<domain> --skip-populate-user-info --skip-config --dry-run
netbird-idp-migrate --config management.json --datadir ~/netbird-store --domain nb.<domain> --skip-populate-user-info --skip-config
```

6. Check the output: the connector id is the one from step 2, the user count is what the dashboard shows, no errors. The tool is idempotent, a second run skips migrated users. Then delete `connector.json` and `management.json`
7. Copy `store.db` and `events.db` to the new VM and start it (step 4). Log in once through Authentik. If it fails, the subject mode differs from the old provider: compare the two, redo from the old copy. Then remove `netbird_owner_email` and `vault_netbird_owner_hash` again and deploy
8. Log out of the dashboard before the cutover and use a private window for the first login: old tokens fail against the new issuer
9. check: the PAT of the tofu service user (`netbird_token`) belongs to a user id that was rewritten. If `tofu plan` answers 401, make a new token (dashboard, Team, Service Users, `tofu`)

### 7. Checks

- `netbird status` on pod-2 (the routing peer): management and signal connected, relayed or direct peers listed. Peers reconnect by themselves, a stubborn one: `netbird down && netbird up`
- The phone on mobile data (not the Wi-Fi): the NetBird app connects, reaches `edge` on 443 and DNS. The mobile address may sit behind carrier NAT: it needs the relay (`/relay` over 443), not 3478
- Dashboard login through Authentik from the LAN, peers and policies are the old ones
- `curl -s -o /dev/null -w '%{http_code}\n' https://nb.<domain>/api/accounts` from the WAN (phone hotspot, no VPN): no answer (444). From the LAN: `401`
- `tofu plan` (full): no changes. `netbird.tf` objects are all in the store, peer ids are the same
- `sudo ausearch -m AVC -ts today` on the new VM: nothing from nginx, podman or crowdsec
- `systemctl --failed`, `fail2ban-client status nginx-lan-only`, `cscli metrics`, `sudo nft list tables` (`crowdsec` next to firewalld's)
- Gatus: `netbird /api`, the CrowdSec checks and the backup heartbeat of `netbird` are green after the first night

### 8. Rollback

- Before step 5.4: nothing to roll back, 259 is still the live VM. Start it (`qm start 259`) if it was stopped, remove the new VM's forwards, nothing else
- After it: power off the new VM (`qm shutdown 250`), then
  ```
  qm set 250 --onboot 0     # same MAC and IP as 259, never both at boot (or on_boot = false in tofu)
  qm set 259 --onboot 1
  qm start 259
  ```
  259 has `.250` and the old MAC, so the router needs nothing except the forwards for 5349 and the relay range (coturn) that step 5.5 deleted. Its PVE firewall file needs them: `deploy-pve-firewall.yml -e '{"pve_firewall_netbird_vmids": [250, 259], "pve_firewall_netbird_coturn_vmids": [259]}'`. The store on 259 is the one from before step 5.1: peers enrolled since are lost
- The vars stay as they are, the new VM in tofu still matches them (`.250`, the old MAC), `tofu plan` shows no change. For another try: put `netbird_build_ip` and `macs.netbird_rocky` back, `tofu apply -target=proxmox_virtual_environment_vm.netbird`, start it on the build address, 259 stays the live VM
- Last resort: the PBS dump of step 1, `qmrestore` as above (with `qm set <id> --onboot 0` right after). Restored as 250 it needs coturn's ports: `deploy-pve-firewall.yml -e '{"pve_firewall_netbird_coturn_vmids": [250]}'`, and the Authentik provider back to public (the old dashboard logs in with PKCE)

### 9. Afterwards

- Keep 259 powered off for two weeks, `onboot` 0 again (`qm set 259 --onboot 0`, it was 1 only for a rollback). The router's WireGuard is the remote way in if something goes wrong in that time: turn the NetBird client off first, both route the LAN CIDR
- Then `qm destroy 259 --purge`, delete the PBS dump if no longer wanted, and `rm /etc/pve/firewall/259.fw` (the role only writes the files of the VMIDs it knows)
- Delete the old `vault_nixos_netbird_*` entries, `cf_token` stays (certbot uses it)
- `nixos/netbird/` is gone from the repo. Rollback to NixOS is VM 259 or the PBS dump only

### Peer names change

The peer DNS names move from `<peer>.netbird.selfhosted` to `<peer>.nb.<domain>`: the combined server derives the domain from `exposedAddress`. Nothing in this repo uses a peer name (grep `netbird.selfhosted` finds none; the DNS relay and the nameserver group in `tofu/netbird.tf` only handle the lab domain). Check what is outside it:

- `~/.ssh/config` and shell aliases on ctl-0 and other clients that use `*.netbird.selfhosted`
- Anything on a peer that addresses another peer by name: the dashboard's DNS settings, custom zones, scripts
- check: Settings, Networks (peer DNS domain) in the dashboard after the migration, the old value may stay on an existing account

## Troubleshooting

- Not a hostname that answers, or a 444 for a LAN client: `nginx -T | grep -A2 geo`, the client's address is in `lan_cidr`? Behind the router's NAT or a VPN exit it is not
- nginx can't connect to a backend (502, `Permission denied` in `/var/log/nginx/error.log`): `ausearch -m AVC -c nginx`, `semanage port -l | grep http_port_t` lists the two ports and `getsebool httpd_can_network_relay` is `on`, the label alone isn't enough ([troubleshooting](../../../docs/troubleshooting.md#netbird-vm-rocky-linux))
- A peer can't reach `/relay`: the WAN rule in `netbird.fw` and the router forward for 443/tcp
- A wrong ban: [troubleshooting](../../../docs/troubleshooting.md#netbird-vm-rocky-linux)
- Tripwire heartbeat missing: `systemctl status netbird-tripwire.service` on the VM. `dropped` in its journal means the probe left and the node side is the problem: `grep ' DPT=9 ' /var/log/pve-firewall.log` on the VM's node, then the forward to the log LXC (`roles/rsyslog`)

## Related

- [NetBird WAN detection](../../../docs/netbird-wan-detection.md): how this part fits the detection, verify and troubleshooting, and the [incident runbook](../../../docs/netbird-egress-runbook.md)
- [ADR 0071: WAN detection and containment for the NetBird VM](../../../docs/adr/0071-netbird-wan-detection-and-containment.md)
- [ADR 0051: NetBird VM on Rocky Linux 9](../../../docs/adr/0051-netbird-vm-on-rocky-linux-9.md)
- [ADR 0003: NetBird instead of port forwards](../../../docs/adr/0003-netbird-instead-of-port-forwards.md)
- `apps/netbird` (the containers), `roles/crowdsec`, `roles/pve_firewall` (`netbird.fw`)
