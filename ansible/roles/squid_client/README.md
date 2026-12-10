# squid_client

- Points apt at the egress proxy on the hosts that are squid clients, and removes that again everywhere else
- For clients with `env` or `units` in `squid_clients` also every login and the named systemd units (the build CT: its shells and `nix-daemon`)

## Runs on

- `lxc_containers:pod_vms` (`playbooks/deploy-squid.yml`, second play)

## How it works

- `squid_proxy_url` is set (the host is in `squid_clients`): writes `/etc/apt/apt.conf.d/80squid` with `Acquire::http::Proxy` and `Acquire::https::Proxy`
- It is empty (not a client): removes that file
- `env: true`: a block in `/etc/environment` with `http_proxy`, `https_proxy`, the upper case pair and `no_proxy` (`squid_client_no_proxy`: localhost, the LAN, `.<domain>`). pam_env reads it on every login, so git, pre-commit, tofu and the `nix` client go through squid and the LAN stays direct. Without `env` the block is removed
- `units`: a drop-in `<unit>.d/80squid.conf` with the same variables for each, then a restart of the ones that exist. A daemon doesn't read `/etc/environment`, and `nix-daemon` fetches from the binary cache itself. A unit taken off the list keeps its drop-in until it's deleted by hand
- The scripts that send ntfy alerts (`aide-check`, `login-notify`) read the same variable and pass `curl -x` when it is set. The PVE nodes aren't clients and stay direct

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `squid_proxy_url` | - | Proxy URL, empty for a host that isn't a client (group_vars/all/squid.yml) |
| `squid_client_apt_conf` | `/etc/apt/apt.conf.d/80squid` | apt drop-in written (client) or removed (not a client) |
| `squid_client_env` | see `defaults/main.yml` | Proxy variables in /etc/environment for every login, from the client's `env` in squid_clients |
| `squid_client_units` | see `defaults/main.yml` | Systemd units that get the proxy variables as a drop-in, from the client's `units` in squid_clients |
| `squid_client_no_proxy` | `[localhost, 127.0.0.1, '{{ lan_cidr }}', '.{{ domain }}']` | Hosts and ranges that stay direct (no_proxy), the LAN and the lab's own names |
| `squid_client_dropin` | `80squid.conf` | File name of the unit drop-ins |
<!-- settings:end -->

## Related

- [`squid`](../squid/README.md) role, [ADR 0049](../../../docs/adr/0049-squid-egress-proxy.md)
