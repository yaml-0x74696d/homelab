# 48. SearXNG egress through Mullvad

Status: Accepted

Touches: app:searxng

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
- Why: the pod shares one network namespace, so gluetun's tunnel and its firewall cover SearXNG without touching its config. Searches leave through Mullvad, the firewall lets nothing else out to the internet

## Decision

The setup:
- `searxng-vpn` in the SearXNG pod (`apps.yml`, `apps/searxng/searxng-vpn.container.j2`): `qmcgaw/gluetun` pinned to a release tag, Mullvad over WireGuard
- `NET_ADMIN` and `/dev/net/tun` are the only extras, the container runs rootless as `svc-searxng` like the others. `devices` never adds the svc user to root's group (`/dev/net/tun` is world-accessible)
- Gluetun's firewall is the kill switch: outbound traffic goes through the tunnel only, except to the local subnets of the default interface, so the LAN stays reachable from the pod. `FIREWALL_INPUT_PORTS` (`searxng_port`, 8080 in the pod) lets the published port in so edge, Homepage and Gatus still reach SearXNG
- The pod resolves through gluetun (`DNS=127.0.0.1` in `searxng.pod.j2`), the firewall would drop any other resolver. Valkey stays on `127.0.0.1` in the pod
- `searxng` is bound to `searxng-vpn` (`binds_to`: `BindsTo=` + `After=`): it starts after the tunnel is healthy and stops whenever `searxng-vpn` stops or crashes. Gluetun's firewall can fall back to accepting everything while it restarts, so SearXNG never runs through that window. A restart of `searxng-vpn` restarts SearXNG. Valkey is not bound, it only listens on `127.0.0.1`
- The health check is gluetun's own (`/gluetun-entrypoint healthcheck`, the image's timings), it reports the tunnel
- The key and the address are podman secrets from the vault (`mullvad_wireguard_private_key`, `mullvad_wireguard_address`), mounted as files (`type=mount`, `0400`) at gluetun's default secret paths
- The server location is a dial, `mullvad_server_countries` in `app_settings.yml`
- Gluetun's control server and health endpoint stay inside the pod netns, nothing publishes them. The control server's default role is an API key nobody holds (`searxng-vpn-control`, derived from the SearXNG secret), because its default routes are open and SearXNG shares the netns

- Enforced by: gluetun's firewall in the pod's network namespace, `check_wiring.py` for the map, `check_quadlet.sh` for the rendered units

## Consequences

- Easier: the engines see a Mullvad address, not the home IP
- Easier: no SearXNG config changes, the tunnel is below it

- Harder: a new Mullvad key or address is a vault edit and `deploy-app.yml -e app=searxng`
- Harder: one more container to pin, it moves only on a tag bump (`podman-new-tags` reports newer ones)

- Accepted: SearXNG is down while the tunnel is down, there is no fallback to the home IP
- Accepted: the pod can still reach the LAN, the tunnel firewall doesn't stop that
- Accepted: the lab holds one Mullvad device slot
- Accepted: the key lives in the vault and in the svc user's podman secret store on pod-1

- Related: [0016](0016-ansible-vault-for-secrets.md) (vault), [0021](0021-podman-quadlets.md) (Podman apps), [0027](0027-gatus-generated-from-apps-map.md) (Gatus checks)
