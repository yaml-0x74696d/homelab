# 64. CyberChef, Docmost, Vikunja and ntfy on pod-3

Status: Proposed

Touches: app:cyberchef, app:docmost, app:ntfy

## Context

- I want data tools (CyberChef), a wiki (Docmost) and a task list (Vikunja) in the lab, next to the apps of [0038](0038-linkding-memos-excalidraw-on-pod-3.md)
- Vikunja should remind me on my phone. The lab's own alerts already go to ntfy.sh ([0049](0049-squid-egress-proxy.md) lets the log and iot guests reach it), but task titles are my own text and I don't want them on a public relay
- Docmost's OIDC and SAML login are enterprise features, so it can't log in through Authentik like [0014](0014-authentik-as-idp.md) wants. 0038 turned it down for that reason, forward-auth in front of it changes the picture
- pod-3 has the RAM, and the backup path for Postgres on pod-3 is already there ([0013](0013-pbs-file-level-backups.md))

- Alternatives:
  - Docmost with OIDC (why not: enterprise only)
  - Docmost without Authentik in front (why not: its own login would be the only gate on the route)
  - Vikunja on SQLite (why not: I want the same Postgres and `pg_dump` path as Paperless)
  - Vikunja reminders by mail (why not: the lab sends no mail)
  - Vikunja reminders through ntfy.sh (why not: task titles would leave the lab)
  - ntfy with accounts and tokens (why not: LAN only, one consumer, nothing worth guarding)
  - CyberChef from the public site (why not: the data pasted into it would leave the lab)
  - CyberChef, Docmost, Vikunja and a self-hosted ntfy on pod-3 (chosen)
- Why: each runs as a plain rootless Podman app through the existing pattern, and Vikunja's reminders stay in the lab

## Decision

The setup:
- All four run as rootless Podman apps on pod-3 (`apps/cyberchef`, `apps/docmost`, `apps/vikunja`, `apps/ntfy`, [0021](0021-podman-quadlets.md)), served by Traefik as `chef.<domain>`, `wiki.<domain>`, `todo.<domain>` and `ntfy.<domain>`
- Tiles in Homepage's Tools group, uptime checks in Gatus, both from `apps.yml`
- CyberChef is the static image `ghcr.io/gchq/cyberchef`, nothing to keep
- Docmost and Vikunja are a pod each with their own Postgres (`18-alpine`, the version every db moves to), Docmost also with Redis. Both Postgres data dirs get a `pbs_jobs` entry on pod-3

Login:
- CyberChef: none. The route has `local-only` (`nixos/edge/traefik.nix`), the CSP that keeps the page on its own origin
- Docmost: the `authentik` forward-auth middleware and `local-only` on the route, then Docmost's own local login behind it. `APP_SECRET` and the database password are Podman secrets (`docmost_app_secret`, `docmost_db_pass`)
- Vikunja: OIDC through Authentik only, `VIKUNJA_AUTH_LOCAL_ENABLED=false` and `VIKUNJA_SERVICE_ENABLEREGISTRATION=false`. The client secret, the JWT secret and the database password are Podman secrets (`vikunja_oidc_secret`, `vikunja_jwt_secret`, `vikunja_db_pass`)
- ntfy: none, no `auth-file`. The route has `local-only-ntfy`, `local-only` plus `https://ntfy.sh wss://ntfy.sh` in `connect-src`, so the web app can subscribe to topics on the public server

ntfy for Vikunja only:
- `NTFY_BASE_URL` is `https://ntfy.<domain>`, `NTFY_CACHE_FILE` is in `/srv/apps/ntfy/data`, `NTFY_CACHE_DURATION` is `ntfy_cache_duration` (72h), `NTFY_BEHIND_PROXY` is true, `upstream-base-url` is not set
- Vikunja's webhooks are on and point at `https://ntfy.<domain>/<topic>`, set in its UI for the events `task.reminder.fired` and `task.overdue`. The pod pins `ntfy.<domain>` to edge with `AddHost=`, and `VIKUNJA_OUTGOINGREQUESTS_ALLOWNONROUTABLEIPS=true` lets it call a LAN address
- Gatus, AIDE, login-notify and the update alerts keep sending to ntfy.sh, they don't know this server

- Enforced by: the middlewares on the four routes in `apps.yml` (the edge build fails on an undefined one), `VIKUNJA_AUTH_LOCAL_ENABLED` in `apps/vikunja/vikunja.container.j2`, `allow_from` on each app

## Consequences

- Easier: four more apps through the same pattern, no new runtime
- Easier: Vikunja's reminders and the task titles in them stay in the lab

- Harder: Docmost has two logins, Authentik and its own, and a new user needs both
- Harder: a new Vikunja user is an Authentik account, there is no local login to fall back on
- Harder: Vikunja's webhooks are made by hand in its UI, nothing in the repo keeps them
- Harder: Vikunja posts JSON, ntfy shows it raw until the webhook URL carries a template

- Accepted: nobody on the LAN or the VPN is stopped from reading or publishing to an ntfy topic, and CyberChef has no login. The `local-only` CSP is the only control on both
- Accepted: no `upstream-base-url`, so no iOS push. Android clients poll or keep a connection
- Accepted: `VIKUNJA_OUTGOINGREQUESTS_ALLOWNONROUTABLEIPS` also opens Vikunja's other outgoing requests (avatars, imports) to LAN addresses
- Accepted: the `local-only` CSP has no `frame-src`, so Docmost's draw.io editor (embed.diagrams.net) and video embeds don't load. Excalidraw and Mermaid inside Docmost still work
- Accepted: all four follow `latest`, like the other apps

- Related: [0013](0013-pbs-file-level-backups.md) (backups), [0014](0014-authentik-as-idp.md) (SSO), [0021](0021-podman-quadlets.md) (Podman apps), [0038](0038-linkding-memos-excalidraw-on-pod-3.md) (the first pod-3 apps), [0065](0065-pull-based-rollout-from-main.md), [0066](0066-donetick-for-household-chores.md) (Donetick), [0067](0067-park-vikunja.md) (Vikunja parked)
