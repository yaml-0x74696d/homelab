# squid_client

- Points apt at the egress proxy on the hosts that are squid clients, and removes that again everywhere else

## Runs on

- `lxc_containers:pod_vms` (`playbooks/deploy-squid.yml`, second play)

## How it works

- `squid_proxy_url` is set (the host is in `squid_clients`): writes `/etc/apt/apt.conf.d/80squid` with `Acquire::http::Proxy` and `Acquire::https::Proxy`
- It is empty (not a client): removes that file
- The scripts that send ntfy alerts (`aide-check`, `login-notify`) read the same variable and pass `curl -x` when it is set. The PVE nodes aren't clients and stay direct

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `squid_proxy_url` | - | Proxy URL, empty for a host that isn't a client (group_vars/all/squid.yml) |
| `squid_client_apt_conf` | `/etc/apt/apt.conf.d/80squid` | apt drop-in written (client) or removed (not a client) |
<!-- settings:end -->

## Related

- [`squid`](../squid/README.md) role, [ADR 0048](../../../docs/adr/0048-squid-egress-proxy.md)
