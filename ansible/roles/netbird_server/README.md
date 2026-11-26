# netbird_server

- The host side of the NetBird VM (Rocky Linux 9): nginx in front of the containers, certbot certificates, the lan-only fail2ban jail, kernel args, the nightly reboot
- The NetBird containers themselves are `apps/netbird` (`roles/podman_app`), the community blocklist is `roles/crowdsec`. Why: [ADR 0050](../../../docs/adr/0050-netbird-vm-on-rocky-linux-9.md), [ADR 0051](../../../docs/adr/0051-crowdsec-on-the-netbird-vm.md)

## Runs on

- The `netbird_server` group (host `netbird`), in `playbooks/deploy-netbird.yml`, after `roles/podman_app` (the loopback ports have to be there) and before `roles/crowdsec` (it reads nginx's logs)
- Order on a new VM: `tofu apply`, `vm-preparation.yml -l netbird`, `base.yml -l netbird`, `deploy-netbird.yml`, `aide.yml -l netbird`, `deploy-pbs.yml -l netbird`, `deploy-login-notify.yml -l netbird`

## How it works

1. Installs certbot + the Cloudflare plugin (EPEL), `policycoreutils-python-utils`, grubby, and nginx from the AppStream module stream `netbird_server_nginx_stream`
2. SELinux: `http_port_t` on the two backend ports (`netbird_server_port`, `netbird_dashboard_port`), so nginx may connect to them. No `httpd_can_network_connect`: nginx can reach those two ports and nothing else
3. `/etc/letsencrypt/cloudflare.ini` (mode `0600`, `no_log`) from `cf_token`, then `certbot certonly` with DNS-01 for `nb.<domain>`: no port 80, and it works before the name points at this VM. `certbot-renew.timer` renews, the deploy hook reloads nginx
4. `/etc/nginx/netbird-forwarded.conf` (the `X-Real-IP` and `X-Forwarded-*` headers, set to `$remote_addr`, included in every proxy location because a location with its own `proxy_set_header` drops the server-level ones), then `/etc/nginx/nginx.conf`, one file, checked with `nginx -t -c` before it lands (the cert has to exist first, hence step 3):
   - `geo $from_lan` on `lan_cidr`. VPN peers arrive masqueraded from pod-2, so they count as LAN
   - WAN reaches `/signalexchange.SignalExchange/` and `/management.ManagementService/` (`grpc_pass` to the server container, one day timeouts) and `/relay` (websocket)
   - `/`, `/api`, `/oauth2` and `/ws-proxy/` are LAN only. Anyone else gets `return 444` (a silent close)
   - A request for another name, or none, gets no certificate (`ssl_reject_handshake`)
   - `X-Forwarded-For` is set to the client address, never passed on: the server trusts `127.0.0.1` for it
   - `limit_conn` per WAN address on the gRPC and relay paths (`netbird_server_limit_conn`). LAN clients aren't counted
5. fail2ban (installed by `vm_base`): defaults `maxretry 3`, `bantime 1h` growing with repeat offenders, and the jail `nginx-lan-only` for a `444` in nginx's access log (5 hits in 10 minutes). The ban action is the EL package default (firewalld)
6. Kernel args with `grubby` (`slab_nomerge`, `init_on_alloc=1`, `init_on_free=1`, `page_alloc.shuffle=1`, `randomize_kstack_offset=on`, `debugfs=off`). They apply at the next boot
7. `netbird-reboot.timer`: every night at the start of the reboot window (`netbird_reboot_window` in `schedules.yml`, 03:00 to 04:00) plus a random delay. The script reboots only when `needs-restarting -r` says so and the time is inside the window. `dnf-automatic` (`roles/vm_base`) installs the security updates, this restarts the VM for them

## Settings

| Variable | Default | What |
|---|---|---|
| `netbird_server_fqdn` | `netbird_fqdn` (`nb.<domain>`) | Name nginx serves, the cert is for it |
| `netbird_server_lan_cidr` | `lan_cidr` | Who reaches the lan-only paths |
| `netbird_server_backend_port`, `netbird_server_dashboard_port` | `netbird_server_port`, `netbird_dashboard_port` | The containers on `127.0.0.1` |
| `netbird_server_nginx_stream` | `1.26` | AppStream module stream. check: the newest one with `dnf module list nginx` |
| `netbird_server_acme_email`, `netbird_server_acme_propagation` | `admin@<domain>`, 30 | Expiry notices, seconds the plugin waits for the TXT record |
| `netbird_server_cf_token`, `netbird_server_cf_ini` | `cf_token` (vault), `/etc/letsencrypt/cloudflare.ini` | Cloudflare credentials |
| `netbird_server_limit_conn`, `netbird_server_limit_conn_max` | `true`, 100 | Connections per WAN address |
| `netbird_server_f2b_maxretry`, `netbird_server_f2b_bantime` | 3, `1h` | fail2ban defaults |
| `netbird_server_probe_maxretry`, `netbird_server_probe_findtime` | 5, `10m` | The lan-only jail |
| `netbird_server_kernel_args` | see defaults | Added with grubby |
| `netbird_server_reboot_window`, `netbird_server_reboot_delay` | `netbird_reboot_window`, `45min` | Window of the nightly reboot, the delay has to fit in it |

Group vars of the VM (`group_vars/netbird_server.yml`): login, cockpit off, the extra sshd lines (explicit `Ciphers`, `KexAlgorithms`, `MACs`), the extra sysctls (IPv6 stays on, user namespaces stay on for rootless Podman) and the firewalld rules (443/tcp and 3478/udp from anywhere, SSH from the LAN, node-exporter and the CrowdSec metrics from Prometheus only).

## Secrets

| Vault key | What |
|---|---|
| `cf_token` | DNS-01, the DDNS token |
| `vault_netbird_datastore_key` | Encrypts fields in `store.db`. Has to be the value the live VM has today |
| `vault_netbird_relay_secret` | The built-in relay's shared secret. New, the coturn secrets are gone |
| `vault_netbird_oidc_client_secret` | The Authentik provider's secret. Goes into the connector, see the cutover (`netbird_oidc_client_id` in `private.yml` is the id) |
| `vault_netbird_session_cookie_key` | Key for the embedded IdP's session cookies |
| `vault_netbird_owner_hash` | Optional local break-glass admin, with `netbird_owner_email` in `app_settings.yml` |

On the old NixOS VM the secrets are files in `/var/lib/secrets/netbird/`: `datastore-key` is the one to carry over. The `vault_nixos_netbird_*` entries (on `testing`) are renamed to the keys above or dropped: `idp-svc-password` and the turn secrets (`turn-secret`, `turn-password`) have no use any more.

## Cutover

From the NixOS VM (VMID 250, `.250`) to the Rocky VM. The old VM is restored as VM 259 first, so the new VM can take VMID 250 and the old VM stays as the rollback. All commands as root on pve-2 unless noted, the rest from ctl-0.

### 0. Before

- Vault: the keys above. `vault_netbird_datastore_key` is `cat /var/lib/secrets/netbird/datastore-key` of the old VM, character for character
- `private.yml`: `macs.netbird_rocky` (a new MAC). `network.yml`: `netbird_build_ip` is `.251` (it is the default). `terraform.tfvars`: `rocky9_image_sha256`
- Version: the new server must be the same version as the live one or newer, the store only migrates forward. On the old VM `netbird-mgmt --version`, then `tag` of `apps/netbird` in `apps.yml` (`0.83.2-ubi`) is the same or newer. Raise the tag, never lower it
- Authentik: a new provider and application `netbird` (confidential client, signing key set, the scopes `openid profile email groups`). Redirect URIs, both strict: `https://nb.<domain>/oauth2/callback` and `https://nb.<domain>/oauth2/logout/callback`. The id goes to `netbird_oidc_client_id`, the secret into the vault. Identity provider setup: NetBird's docs, "Authentik with NetBird Self-Hosted"
- `ansible/aide/netbird.sha256` (the NixOS VM's AIDE hash, gitignored) is deleted before the first `aide.yml` run on the new VM, or the run stops on a hash mismatch
- Router: nothing changes yet. Phone and a laptop with the NetBird client on mobile data ready for the checks
- Be on the LAN, with the client on ctl-0 stopped (`netbird down`): VPN and LAN DNS drop while this runs

### 1. Dump the old VM

```
vzdump 250 --mode stop --storage pbs && pvesm list pbs --vmid 250
```

- The dump has to be listed. It is the rollback of last resort and the source of VM 259. `--mode stop` gives a clean sqlite file, the VM comes back up by itself

### 2. Keep the old VM as VM 259

```
qmrestore pbs:backup/vm/250/<time from pvesm list> 259 --storage local-lvm
qm shutdown 250 --timeout 180 && qm start 259
```

- 259 has the same MAC and `.250` as 250, so 250 goes down first. A short NetBird outage here, established tunnels keep running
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
- `deploy-pve-firewall.yml` renders `netbird.fw` for both VMIDs (250 and 259), so the new VM has the same rules as the old one
- Then, from `ansible/`:

```
ansible-playbook playbooks/push-keys.yml -l netbird     # first login
ansible-playbook playbooks/vm-preparation.yml -l netbird
ansible-playbook playbooks/base.yml -l netbird
ansible-playbook playbooks/deploy-netbird.yml
```

- The first `deploy-netbird.yml` starts the containers on an empty store, a fresh account. That is only for the dry run

### 4. Dry run with a copy of the store

On the LAN only, nothing on the WAN or in DNS changes. The copy is made on the old VM (259) with sqlite's online backup, through ctl-0:

```
# ctl-0: copy the live store off 259 (database files only)
ssh <admin>@<netbird_ip> 'sudo mkdir -p /root/store-copy && for f in store events; do [ -f /var/lib/netbird-mgmt/$f.db ] && sudo sqlite3 /var/lib/netbird-mgmt/$f.db ".backup /root/store-copy/$f.db"; done; sudo chmod -R a+rX /root/store-copy'
mkdir -p ~/netbird-store && scp -r <admin>@<netbird_ip>:/root/store-copy/. ~/netbird-store/
```

- check: where the NixOS module keeps the files. `/var/lib/netbird-mgmt/` is assumed (nixpkgs' default for the management state), `ls /var/lib/netbird*` on the old VM first. An old store has `store.db` and `events.db`, the embedded IdP's `idp.db` is created by the new server
- Run the IdP migration on the copy, on ctl-0 (the tool is a CGO binary, a current distro runs it, the EL 9 glibc may not). Details below in step 6, run it with `--dry-run` first
- Copy the migrated files to the new VM, owned by the container's user. The data dir is `/srv/apps/netbird/data`, uid 1000 inside the container:

```
ssh <admin>@<netbird_build_ip> 'sudo systemctl --user -M svc-netbird@.host stop netbird-pod.service'
scp ~/netbird-store/*.db <admin>@<netbird_build_ip>:/tmp/
ssh <admin>@<netbird_build_ip> 'sudo install -d /srv/apps/netbird/data && sudo cp /tmp/*.db /srv/apps/netbird/data/ && sudo rm /tmp/*.db && sudo -u svc-netbird podman unshare chown -R 1000:0 /srv/apps/netbird/data'
```

- Start it again (`systemctl --user -M svc-netbird@.host start netbird-pod.service` as root), then test from a LAN machine with a hosts entry (`<netbird_build_ip> nb.<domain>`): `curl -sk -o /dev/null -w '%{http_code}\n' https://nb.<domain>/api/accounts` gives `401`, the dashboard loads
- The login through Authentik needs the connector, step 6. Peers are not switched in the dry run: the old VM still serves the real ones. Remove the hosts entry afterwards and stop the pod again

### 5. Cutover

1. Stop NetBird on the old VM (259): `ssh <admin>@<netbird_ip> sudo systemctl stop netbird-management netbird-signal nginx coturn`. The peers keep their tunnels, new connections and logins fail from here. Take the final copy at once, step 4 again with `~/netbird-store` emptied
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
6. `ansible-playbook playbooks/deploy-netbird.yml` once more (the host is on `netbird_ip` now), `deploy-pve-firewall.yml`, `deploy-app.yml -e app=prometheus`, `-e app=gatus`, `-e app=homepage`, `deploy-pbs.yml -l netbird`, `aide.yml -l netbird`

### 6. The IdP migration (embedded IdP)

NetBird's embedded IdP (Dex) takes over login, Authentik becomes a connector in it. The migration re-encodes the user ids in the store so they belong to that connector. Per NetBird's docs ("External IdP to Embedded IdP"), tool `netbird-idp-migrate` from the release of the tag in `apps.yml`, run on the stopped store (a copy):

1. A `connector.json` with the Authentik provider (the client secret from the vault, nothing in shell history: write it with `ansible-vault`-fed `printf` or an editor):

```json
{
  "type": "oidc",
  "name": "Authentik",
  "id": "authentik",
  "config": {
    "issuer": "https://auth.<domain>/application/o/netbird/",
    "clientID": "<netbird_oidc_client_id>",
    "clientSecret": "<vault_netbird_oidc_client_secret>"
  }
}
```

2. A minimal `management.json` next to it, for the tool to read the store with: `{"DataStoreEncryptionKey": "<vault_netbird_datastore_key>", "StoreConfig": {"Engine": "sqlite"}}`
3. Dry run, then the real one. The live VM has no IdP manager (`ManagerType none`), so there is no user info to fetch from Authentik: `--skip-populate-user-info`. `--skip-config`, the combined server has no `management.json`:

```
export NETBIRD_IDP_SEED_INFO=$(base64 < connector.json | tr -d '\n')
netbird-idp-migrate --config management.json --datadir ~/netbird-store --domain nb.<domain> --skip-populate-user-info --skip-config --dry-run
netbird-idp-migrate --config management.json --datadir ~/netbird-store --domain nb.<domain> --skip-populate-user-info --skip-config
```

4. Check the output: connector `id=authentik`, the user count is what the dashboard shows, no errors. The tool is idempotent, a second run skips migrated users
5. Start the new server on the migrated store. The connector then has to exist in the server with the same id: in the dashboard (Settings, Identity Providers) or `POST /api/identity-providers`, with the issuer and credentials of `connector.json`. check: the id the server gives the connector has to be `authentik`, else the migrated user ids don't match. Log in once as the owner. If nobody can log in yet, set `netbird_owner_email` + `vault_netbird_owner_hash` for a local break-glass admin, deploy, add the connector, then remove both again
6. Log out of the dashboard before the cutover and use a private window for the first login: old tokens fail against the new issuer
7. check: the PAT of the tofu service user (`netbird_token`) belongs to a user id that was rewritten. If `tofu plan` answers 401, make a new token (dashboard, Team, Service Users, `tofu`)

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
- After it: power off the new VM (`qm shutdown 250`), start 259 (`qm start 259`). It has `.250` and the old MAC, so the router needs nothing. Re-add the router forwards for 5349 and the relay range (coturn). The store on 259 is the one from before step 5.1: peers enrolled since are lost. Put `netbird_build_ip` and `macs.netbird_rocky` back in `network.yml` and `private.yml` before the next `tofu plan`, else it shows a change
- Last resort: the PBS dump of step 1, `qmrestore` as above

### 9. Afterwards

- Keep 259 powered off for two weeks. Then `qm destroy 259 --purge`, delete the PBS dump if no longer wanted, and remove `259` from `pve_firewall_netbird_vmids` (`roles/pve_firewall/defaults/main.yml`)
- Delete the old `vault_nixos_netbird_*` entries on `testing`, `cf_token` stays (certbot uses it)
- `nixos/netbird/` is gone from the repo with this change. Rollback to NixOS is the stopped VM 259 only

### Peer names change

The peer DNS names move from `<peer>.netbird.selfhosted` to `<peer>.nb.<domain>`: the combined server derives the domain from `exposedAddress`. Nothing in this repo uses a peer name (grep `netbird.selfhosted` finds none; the DNS relay and the nameserver group in `tofu/netbird.tf` only handle the lab domain). Check what is outside it:

- `~/.ssh/config` and shell aliases on ctl-0 and other clients that use `*.netbird.selfhosted`
- Anything on a peer that addresses another peer by name: the dashboard's DNS settings, custom zones, scripts
- check: Settings, Networks (peer DNS domain) in the dashboard after the migration, the old value may stay on an existing account

## Troubleshooting

- Not a hostname that answers, or a 444 for a LAN client: `nginx -T | grep -A2 geo`, the client's address is in `lan_cidr`? Behind the router's NAT or a VPN exit it is not
- nginx can't connect to a backend: `ausearch -m AVC -c nginx`, `semanage port -l | grep http_port_t` lists the two ports
- A peer can't reach `/relay`: the WAN rule in `netbird.fw` and the router forward for 443/tcp
- A wrong ban: [troubleshooting](../../../docs/troubleshooting.md#netbird-vm-rocky-linux)

## Related

- [ADR 0050: NetBird VM on Rocky Linux 9](../../../docs/adr/0050-netbird-vm-on-rocky-linux-9.md)
- [ADR 0003: NetBird instead of port forwards](../../../docs/adr/0003-netbird-instead-of-port-forwards.md)
- `apps/netbird` (the containers), `roles/crowdsec`, `roles/pve_firewall` (`netbird.fw`)
