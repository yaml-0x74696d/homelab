# crowdsec

- CrowdSec's engine and the nftables firewall bouncer on the NetBird VM. The gain is the community blocklist: known bad addresses are dropped before nginx sees them. Why: [ADR 0052](../../../docs/adr/0052-crowdsec-on-the-netbird-vm.md)
- Local detection reads nginx's logs only and bans (4 hours)

## Runs on

- The `netbird_server` group, last in `playbooks/deploy-netbird.yml` (nginx's logs have to exist)

## How it works

1. The packagecloud rpm repo (`yum_repository` + `rpm_key`), then the engine (`crowdsec`, started), then `crowdsec-firewall-bouncer-nftables`. The packages register the engine with the community API (CAPI) and the bouncer with the local API
2. Hub collections `crowdsecurity/nginx` and `crowdsecurity/linux`
3. `/etc/crowdsec/acquis.d/nginx.yaml`: nginx's access and error log as type `nginx`
4. A parser whitelist in stage `s02-enrich` for the WAN paths peers keep open (`/signalexchange.SignalExchange/`, `/management.ManagementService/`, `/relay`): no scenario counts them. The `limit_conn` in nginx covers floods there
5. `profiles.yaml`: a 4 hour ban for every address a scenario flags
6. `cscli console disable --all`: nothing is enrolled or shared with the console
7. A LAPI allowlist with `lan_cidr`, the NetBird range `100.64.0.0/10` and the router, so none of them ever gets a decision
8. No simulation: local scenarios ban right away. The package ships `/etc/crowdsec/simulation.yaml` with `simulation: false` and the role only writes the file when it is missing, so the week of simulation [ADR 0052](../../../docs/adr/0052-crowdsec-on-the-netbird-vm.md) planned never ran. Kept that way (2026-12-07): the first real ban was a scanner. The community blocklist is not a scenario either way
9. The bouncer's `.local` file: nftables hook `input` only (nothing is routed through this VM). Its tables sit at priority -10, next to firewalld's
10. `config.yaml.local`: the Prometheus endpoint listens on the VM's own address (`crowdsec_metrics_listen`), port `crowdsec_metrics_port`. Only Prometheus' host reaches it (firewalld)
11. Engine and bouncer log to stdout (`log_media` / `log_mode`), so their lines go through the journal and rsyslog into Loki (`program=~"crowdsec.*"`) and show raw in the CrowdSec dashboard. `/var/log/crowdsec.log` stops growing

## Simulation

Local scenarios only alert, no bans:

```
sudo cscli simulation enable --global
```

- Off again: `sudo cscli simulation disable --global`. A deploy changes neither, the file is only written when missing

## Unban

```
sudo cscli decisions list
sudo cscli decisions delete --ip <address>
```

- A ban from the blocklist comes back with the next list pull. Allow an address for good: `sudo cscli allowlists add homelab <address>`
- fail2ban's bans are separate: [troubleshooting](../../../docs/troubleshooting.md#netbird-vm-rocky-linux)

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `crowdsec_repo_baseurl` | see `defaults/main.yml` | The packagecloud rpm repo |
| `crowdsec_repo_key_urls` | see `defaults/main.yml` | The repo metadata key and the package signing keys |
| `crowdsec_engine_package` | `crowdsec` | The engine, installed and started first |
| `crowdsec_bouncer_package` | `crowdsec-firewall-bouncer-nftables` | The nftables bouncer, installed second so its package can register at the running local API |
| `crowdsec_collections` | `[crowdsecurity/nginx, crowdsecurity/linux]` | Hub collections to install |
| `crowdsec_nginx_logs` | `[/var/log/nginx/access.log, /var/log/nginx/error.log]` | Logs the engine reads as type nginx |
| `crowdsec_allowlist_name` | `homelab` | Name of the LAPI allowlist |
| `crowdsec_allowlist` | see `defaults/main.yml` | Addresses and ranges that never get a decision |
| `crowdsec_whitelist_paths` | see `defaults/main.yml` | Request path prefixes the parser whitelist drops |
| `crowdsec_ban_duration` | `4h` | Length of a ban decision |
| `crowdsec_simulation` | `false` | Global simulation for local scenarios, only written when the file is missing |
| `crowdsec_metrics_listen` | `netbird_host_ip` | Address the prometheus endpoint listens on |
| `crowdsec_metrics_port` | - | Port of the prometheus endpoint (ports.yml) |
| `crowdsec_lapi` | `127.0.0.1:8080` | Address of the local API |
| `crowdsec_bouncer_hooks` | `[input]` | nftables hooks of the bouncer |
<!-- settings:end -->

## Notes

- It fails open: if the engine or the bouncer stops, traffic flows as before, nginx's `444` and fail2ban stay. Gatus watches `up` and that the parsed line count keeps rising
- A mobile address (carrier NAT) on the blocklist can't reach NetBird from that phone. Allowlist it, or use the VPN fallback on the router
- AIDE leaves `/var/lib/crowdsec` and `/etc/crowdsec/hub` out (`roles/aide`), the hub changes on every `cscli hub upgrade`
- check: the packagecloud key and whether the packages are signed (`gpgcheck` in `tasks/main.yml`), `cscli allowlists` (crowdsec 1.6.8 or newer), the parser fields `evt.Meta.log_type` and `evt.Meta.http_path`, the bouncer's `.local` merge

## Related

- [ADR 0052: CrowdSec on the NetBird VM](../../../docs/adr/0052-crowdsec-on-the-netbird-vm.md)
- `roles/netbird_server` (nginx, the logs it reads)
