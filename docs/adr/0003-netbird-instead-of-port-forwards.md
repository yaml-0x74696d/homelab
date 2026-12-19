# 3. NetBird instead of port forwards

Status: Accepted

Touches: app:netbird, host:netbird, role:netbird_agent, app:dns-relay

## Context

- I want remote access to the LAN-only apps without exposing them to the internet
- Before: Traefik and the web apps were open on public 443
- The router has a built-in WireGuard server, but every device needs its own config, made in the router UI

- Alternatives:
  - Headscale: self-hosted Tailscale control plane, used with the Tailscale clients (why not: clients not fully open source)
  - Pangolin: ingress through a WireGuard tunnel, exposes services without port forwards (why not: reverse proxy, not a mesh VPN)
  - Plain WireGuard on the router (why not: no web UI and no zero trust)
  - Keep 443 open (why not: every app on the WAN)
- NetBird was picked as the "easiest self-hosted UI" (roadmap)
- Why: I wanted a fully open source, fully self-hosted zero trust mesh VPN

## Decision

The control plane:
- Self-hosted NetBird on its own Rocky Linux 9 VM (`netbird`, VMID 250, on pve-2, `.250`), combined `netbird-server` and dashboard in rootless podman ([0051](0051-netbird-vm-on-rocky-linux-9.md))
- Parts: management (SQLite), signal, relay and STUN in one container, the dashboard, and nginx with one TLS vhost
- TLS through ACME DNS-01 (Cloudflare), so port 80 isn't forwarded
- Login through Authentik, held by the embedded identity provider as a connector
- Peers join with setup keys, because Authentik isn't reachable from the internet

What the WAN sees:
- The router forwards only to `.250`: 443/tcp and 3478/udp
- 443 goes to NetBird, not Traefik, so the web apps are LAN + VPN only

The routing:
- pod-2 is the routing peer (`netbird_agent` group, `roles/netbird_agent`)
- The role adds the apt repo, turns on IP forwarding and enrolls the peer with a setup key
- The Network `lan` (router: pod-2's peer group, masquerade on) and the policies on it are in `tofu/netbird.tf` ([0040](0040-netbird-policy-as-code.md))
- NetBird's nameserver for the lab domain is `dns-relay` on pod-2 (port 1053), which forwards to AdGuard Home, so `*.<domain>` resolves to LAN IPs through the tunnel
- The nameserver group `lab` is in `tofu/netbird.tf` too

The DMZ firewall (`roles/pve_firewall`, `netbird.fw.j2`):
- In: 443, TURN, the relay range, SSH/ICMP from the LAN only, node-exporter from Prometheus only
- Out: everything to the routing peers, DNS + HTTPS to edge, DNS to the gateway, RELP to the log LXC
- The rest of the LAN is dropped, the internet is open

The fallback:
- The router's WireGuard (51820/udp) stays as a backup
- It lives on the router alone, so it still works when the whole cluster is down

- Enforced by: the PVE firewall drops everything else to the DMZ guest (`roles/pve_firewall`), nftables denies by default on the VM itself, and the router forwards only to `.250`

## Consequences

- Easier: only the NetBird VM faces the WAN instead of every app, and it is hardened and checked by AIDE ([0009](0009-aide-with-manual-accept.md))
- Easier: the router's WireGuard stays as an independent way in

- Harder: NetBird and the router's WireGuard must never run at the same time. Both route the LAN, the routes collide and break NetBird's routing and DNS
- Harder: the nameserver has to be a peer's overlay IP, not a LAN IP behind a route, or the macOS/iOS resolvers fail
- Harder: NetBird's DNS and nftables take port `:53` on a peer, so the relay on pod-2 listens on 1053 and the nameserver group names that port ([0010](0010-lan-dns-on-a-service-ip.md))

- Accepted: no TURN relay over TLS, a peer behind a strict firewall uses the NetBird relay on 443. STUN stays on 3478/udp
- Accepted: user and group sync from the IdP is turned off (Authentik's machine auth answered 405). Users still log in through OIDC
- Accepted: the server secrets come from the Ansible vault ([0016](0016-ansible-vault-for-secrets.md))

- Related: [0010](0010-lan-dns-on-a-service-ip.md) (LAN DNS), [0051](0051-netbird-vm-on-rocky-linux-9.md) (Rocky VM), [0040](0040-netbird-policy-as-code.md) (policy as code), [0071](0071-netbird-wan-detection-and-containment.md) (WAN detection)
