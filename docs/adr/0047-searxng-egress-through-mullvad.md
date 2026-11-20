# 47. SearXNG egress through Mullvad

Status: Accepted

## Context

- SearXNG sends every query to the upstream search engines from the home IP, so the engines see one address for all searches in the house
- Nothing else in the lab needs that: the other apps talk to the LAN or to their own upstreams
- A leak is worse than an outage here, a search that falls back to the home IP defeats the point
- SearXNG is a pod on pod-1 ([0021](0021-podman-quadlets.md)), containers in a pod share one network namespace

- Alternatives:
  - Keep the home IP (why not: the engines see the household, the thing to avoid)
  - A VPN on the router or on pod-1 (why not: every app on it would go out through the tunnel, and the lab traffic with it)
  - SearXNG's own outgoing proxy setting with a separate proxy container (why not: the lock is SearXNG's config, an engine left out of it goes out direct)
  - Gluetun as a third container in the pod (chosen)
- Why: the pod shares one network namespace, so gluetun's tunnel and its firewall cover SearXNG without touching its config, and the firewall drops everything that isn't the tunnel

## Decision

The setup:
- `searxng-vpn` in the SearXNG pod (`apps.yml`, `apps/searxng/searxng-vpn.container.j2`): `qmcgaw/gluetun` pinned to a release tag, Mullvad over WireGuard
- `NET_ADMIN` and `/dev/net/tun` are the only extras, the container runs rootless as `svc-searxng` like the others. `devices` never adds the svc user to root's group (`/dev/net/tun` is world-accessible)
- Gluetun's firewall is the kill switch: everything but the tunnel is dropped, `FIREWALL_INPUT_PORTS` lets the published port (8080 in the pod) in so edge, Homepage and Gatus still reach SearXNG
- The pod resolves through gluetun (`DNS=127.0.0.1` in `searxng.pod.j2`), the firewall would drop any other resolver. Valkey stays on `127.0.0.1` in the pod
- `searxng` waits for `searxng-vpn` to be healthy (`after`), gluetun's own health check reports the tunnel
- The key and the address are podman secrets from the vault (`mullvad_wireguard_private_key`, `mullvad_wireguard_address`), passed as env (`type=env`)
- The server location is a dial, `mullvad_server_countries` in `app_settings.yml`
- Gluetun's control server and health endpoint stay inside the pod netns, nothing publishes them

- Enforced by: gluetun's firewall in the pod's network namespace, `check_wiring.py` for the map, `check_quadlet.sh` for the rendered units

## Consequences

- Easier: the engines see a Mullvad address, not the home IP
- Easier: no SearXNG config changes, the tunnel is below it

- Harder: a new Mullvad key or address is a vault edit and `deploy-app.yml -e app=searxng`
- Harder: one more container to pin, it moves only on a tag bump (`podman-new-tags` reports newer ones)

- Accepted: SearXNG is down while the tunnel is down, there is no fallback to the home IP
- Accepted: the lab holds one Mullvad device slot
- Accepted: the key lives in the vault and in the svc user's podman secret store on pod-1

- Related: [0016](0016-ansible-vault-for-secrets.md) (vault), [0021](0021-podman-quadlets.md) (Podman apps), [0027](0027-gatus-generated-from-apps-map.md) (Gatus checks)
