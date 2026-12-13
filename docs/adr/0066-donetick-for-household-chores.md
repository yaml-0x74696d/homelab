# 66. Donetick for household chores

Status: Proposed

Touches: app:donetick, app:ntfy

## Context

- I want the household chores in the lab: things that repeat, done by more than one person
- Vikunja ([0064](0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md)) is a task list, the chores would sit in it as repeating tasks
- I tried Donetick on the sandbox ([0063](0063-sandbox-vm-for-compose-trials.md)) with compose and local accounts, and it fit better
- The LAN ntfy from 0064 is already there for reminders, and pod-3 has the Postgres backup path ([0013](0013-pbs-file-level-backups.md))

- Alternatives:
  - Chores as repeating tasks in Vikunja (why not: Donetick fit better on the sandbox)
  - Donetick on SQLite (why not: I want the same Postgres and `pg_dump` path as the other pod-3 apps)
  - Donetick with local accounts (why not: [0014](0014-authentik-as-idp.md), one login for the apps)
  - Reminders through Telegram or Pushover (why not: chore names would leave the lab)
  - Donetick on pod-3 with its own Postgres, SSO only, reminders to the LAN ntfy (chosen)
- Why: it fit better than Vikunja on the sandbox, and it runs through the existing pattern

## Decision

The setup:
- A rootless Podman pod on pod-3 (`apps/donetick`, [0021](0021-podman-quadlets.md)): `donetick` and `donetick-db` (`postgres:18-alpine`), uid 2280, port 8096, served by Traefik as `done.<domain>`
- Config from `apps/donetick/config/selfhosted.yaml.j2`, mounted as `/config/selfhosted.yaml` (`DT_ENV=selfhosted`). The database password, the JWT secret and the OIDC client secret are Podman secrets (`donetick_db_pass`, `donetick_jwt_secret`, `donetick_oidc_secret`) that reach the app as `DT_DATABASE_PASSWORD`, `DT_JWT_SECRET` and `DT_OAUTH2_CLIENT_SECRET`
- The database dir gets a pg_dump entry on pod-3 (`host_vars/pod-3.yml`)

Login:
- OIDC through Authentik only: `disable_password_auth` and `is_user_creation_disabled` are true, a user is made on the first SSO login
- Two groups bound on the application ([0058](0058-access-through-authentik-groups-and-bindings.md)): `donetick-admins` and `donetick-users`. `admin_groups` makes `donetick-admins` circle admin on every login, from the `groups` claim of Authentik's `profile` scope. In the shared circle an SSO user starts as a plain member, so without it nobody could set the circle webhook
- `single_circle_instance` is true, every user lands in one shared household circle

Reminders:
- The circle webhook (Settings, Webhooks, set by an admin) to `https://ntfy.<domain>/<topic>`, each user picks it under Custom Notification. The pod pins `auth.<domain>` and `ntfy.<domain>` to edge with `AddHost=`

- Enforced by: `disable_password_auth` in `selfhosted.yaml.j2`, the binding on the Authentik application, `allow_from` on the entry in `apps.yml`

## Consequences

- Easier: chores get their own app with recurrence and assignees, reminders stay in the lab
- Easier: an eAPI with long-lived tokens for scripts and Home Assistant

- Harder: no local login to fall back on when Authentik is down
- Harder: the circle webhook is set by hand in the UI, nothing in the repo keeps it

- Accepted: Donetick follows `latest`, like the other apps
- Accepted: the admin role comes from Authentik, a change in Donetick's UI is overwritten on the next login

- Vikunja is parked with it, [0067](0067-park-vikunja.md)

- Related: [0013](0013-pbs-file-level-backups.md) (backups), [0014](0014-authentik-as-idp.md) (SSO), [0021](0021-podman-quadlets.md) (Podman apps), [0058](0058-access-through-authentik-groups-and-bindings.md) (groups), [0063](0063-sandbox-vm-for-compose-trials.md) (sandbox), [0064](0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md), [0067](0067-park-vikunja.md)
