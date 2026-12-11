# squid

- The egress proxy for guests whose way out can be enforced from outside (the Proxmox guest firewall), Squid from Debian's repo
- One allowlist per client, in `group_vars/all/squid.yml`. No cache, no decryption: TLS is peeked for the name and spliced
- Why it exists and what it doesn't cover: [ADR 0049](../../../docs/adr/0049-squid-egress-proxy.md)

## Runs on

- The squid LXC (CT 303 on pve-3), `playbooks/deploy-squid.yml`. The clients' side is `squid_client`

## How it works

1. Installs `squid-openssl` and `python3-cryptography` (for the cert modules below)
2. A self-signed cert and key for the listener in `squid_ssl_dir`, made on the CT with `community.crypto`, valid `squid_cert_days`. `ssl-bump` wants one, `generate-host-certificates=off` means it signs nothing and nothing is decrypted
3. `/etc/squid/squid.conf`, checked with `squid -k parse` before it lands:
   - listens on `squid_ip:squid_port` only
   - denies localhost, link-local and the LAN first, whatever a name resolves to, and `CONNECT` to anything but 443
   - per client and set: `http_access allow <client> <set>`. The probe host gets the `probe` set only. Then `deny all`
   - `ssl_bump`: peek at step 1, splice when the client's source and the server name (SNI) match one of its sets, terminate the rest
   - `on_unsupported_protocol`: a client's `tunnel` sets get non-TLS traffic passed through untouched (the build CT's `git push` over ssh.github.com:443), everything else gets an error. Squid sees no name in that traffic, only the `CONNECT` line limits it
   - `cache deny all`, `cache_mem` small, no `cache_dir`. `forwarded_for delete`, `via off`, `pinger_enable off`
4. The access log is a local file with a `logformat` of time, client, status, method, URL, SNI and bump mode. `/etc/logrotate.d/squid` rotates it daily and keeps `squid_log_rotate` days. Nothing of it goes to the log LXC: the lines show when each client calls out
5. The deny counter: `squid-denied-metrics.timer` runs `/usr/local/sbin/squid-denied-metrics` every `squid_denied_interval`. It counts `TCP_DENIED` and `bump=terminate` lines per client in the current log and writes `squid_denied_total{client="<host>"}` to the node-exporter textfile dir. Rotation resets the count, Prometheus reads that as a counter reset
6. A drop-in on `prometheus-node-exporter.service` adds `--collector.textfile.directory` on top of the `ARGS` that `lxc_base` set (the drop-in sets the dir explicitly, harmless if Debian already defaults to it). The role stops if `base.yml` hasn't run

## Gatus

- `squid`: fetches `http://deb.debian.org/debian/` through the proxy every `gatus_squid_interval`, status 200. Gatus itself stays direct, so a down squid shows up
- `squid denied <client>`: `increase(squid_denied_total{client="<host>"}[1h]) == 0`. The alert names the client, never a domain
- Both in `apps/gatus/config.yaml.j2`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `squid_ip` | - | Address squid listens on (network.yml) |
| `squid_port` | - | Port squid listens on (ports.yml) |
| `squid_sets` | - | Named domain lists, set name to list of host names |
| `squid_clients` | - | Inventory host to its allowed sets (allow), the sets tunnelled without TLS (tunnel), the lock flag (lock, read by pve_firewall), env and units (read by squid_client) |
| `squid_probe_host` | - | Inventory host of the Gatus probe, allowed the probe set only |
| `squid_denied_metric` | - | Metric name of the denied count per client |
| `squid_denied_file` | - | File in the textfile dir |
| `squid_access_log` | `/var/log/squid/access.log` | Local access log, the deny counter reads it |
| `squid_log_rotate` | `7` | Days of access log kept |
| `squid_cache_mem` | `8` | Memory cache in MB, the only cache there is |
| `squid_ssl_dir` | `/etc/squid/ssl` | Dir of the self-signed splice cert and key |
| `squid_cert_days` | `3650` | Validity of that cert in days |
| `squid_textfile_dir` | `/var/lib/prometheus/node-exporter` | node-exporter's textfile collector dir |
| `squid_denied_interval` | `5min` | How often the deny counter runs (systemd time span) |
<!-- settings:end -->

Also from `group_vars/all/squid.yml`: `squid_proxy_url`, `http://<squid_ip>:<squid_port>` for a client and empty for any other host. `squid_client`, `aide-check` and `login-notify` use it.

## Rollout

After the pve-3 swap, from ctl-0:

1. `macs.squid` into the real `private.yml` first: `locals.tf` reads it on every plan, even with `-target`
2. `tofu apply -target=proxmox_virtual_environment_container.squid`
3. `deploy-pve-firewall.yml` (squid.fw, and squid in the log sources)
4. `base.yml -l squid`
5. `deploy-squid.yml`
6. `aide.yml -l squid`, and `aide.yml -l iot,log` (the proxy URL is baked into `aide-check` when it is rendered)
7. `deploy-app.yml -e app=prometheus` and `-e app=gatus`, so squid is scraped and the checks exist
8. `base.yml -l log`, so the log LXC maps squid's syslog to its name
9. Clients start with `lock: false`: apt and the scripts use the proxy, the firewall doesn't force it. Watch `/var/log/squid/access.log` and the Gatus checks for a few days
10. Before locking any client, check on the CT how a terminated connection is logged (the `bump=` value) and adjust the regex in `files/squid-denied-metrics` if it isn't `terminate`
11. Per client: `lock: true`, then `deploy-pve-firewall.yml`

## Notes

- Locked clients have no DNS: apt and `curl -x` pass the host name to squid, which resolves it
- Test from a client: `curl -x http://<squid_ip>:<squid_port> -I https://ntfy.sh`. Anything outside the client's sets ends with a connection error and a `TCP_DENIED` or `bump=terminate` line
- Roll a client back: [troubleshooting](../../../docs/troubleshooting.md)
