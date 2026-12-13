# Authentik

The one login for the apps: OIDC for apps that speak it, forward-auth for UIs without a login of their own. Why Authentik: [ADR 0014](adr/0014-authentik-as-idp.md). Who gets into which app: [ADR 0058](adr/0058-access-through-authentik-groups-and-bindings.md).

## What runs where

- One Podman pod on pod-1 (`apps/authentik`, `deploy-authentik.yml`): server, worker and Postgres (`16-alpine`). Served at `auth.<domain>` through Traefik on edge
- The version is the tag on `authentik` and `authentik-worker` in `apps.yml`, stepped one release series at a time (`authentik_series` in `app_settings.yml`). How: [updates.md](updates.md)
- State: `/srv/apps/authentik` on pod-1 (`database`, `media`, `custom-templates`). The database holds every provider, application, group, binding, mapping and the outpost config. Nothing of that is in the repo, it is all made by hand in the admin UI
- Containers can't resolve internal names, so every app that talks to Authentik pins `auth.<domain>` to edge: `AddHost=auth.{{ domain }}:{{ app_sources.edge }}` in its unit, in the `.pod.j2` for a pod ([troubleshooting](troubleshooting.md))
- A first start after a tag bump runs migrations, up to `start_timeout` (15 min). A start killed halfway leaves the database broken: [troubleshooting](troubleshooting.md), "InconsistentMigrationHistory"

## In the bootstrap

Authentik comes before every app that logs in through it ([bootstrap](bootstrap.md#6-apps)):

1. `site.yml` deploys it first, after edge (ingress and DNS) is up. On its own: `ansible-playbook playbooks/deploy-authentik.yml`
2. Restore it first ([bootstrap step 7](bootstrap.md#7-restore-the-data)): its database brings back every OIDC provider and the forward-auth outpost, so the apps restored after it log in as before
3. NetBird's login waits for Authentik ([bootstrap step 7b](bootstrap.md#7b-netbird))

Without a backup the apps start empty and every provider below is made again by hand.

## First setup, admin and MFA

- MFA is enforced in Authentik for every user ([ADR 0014](adr/0014-authentik-as-idp.md))
- check: the first admin (initial-setup flow on a fresh database), where its password and recovery codes are kept, and which flow or stage enforces MFA are not written down yet

## Providers

Every provider and application is made by hand in the admin UI, and each app's side (client id, secret) is set once in the app.

| Kind | Apps | Secret |
|---|---|---|
| OIDC, confidential | Grafana, Actual Budget, linkding, Donetick, Paperless, Semaphore, Vaultwarden, NetBird | in the vault (`<app>_oidc_id` / `_secret`, `vw_sso_*`, `vault_netbird_oidc_client_secret`) |
| OIDC, set in the app's own UI or CLI | Gitea (`gitea admin auth add-oauth`), Memos (admin UI), Immich, Jellyfin | in the app's database. check: Immich and Jellyfin, no vault key or unit setting in the repo |
| OIDC, public (PKCE, no secret) | OpenCloud (client id `web`) | none |
| Forward-auth (proxy provider, embedded outpost) | Traefik dashboard, AdGuard Home, Prometheus, Gatus status page, Vaultwarden admin page, Excalidraw, Docmost, Cockpit | none |

- Vaultwarden, Actual Budget, linkding and Donetick are SSO only. Every other OIDC app keeps a local admin as break-glass
- NetBird: Authentik is a connector in NetBird's embedded IdP. Provider `netbird`, confidential, signing key set, scopes `openid profile email groups`, the subject mode must stay the same ([netbird_server README](../ansible/roles/netbird_server/README.md))

### Forward-auth

- The `authentik` middleware in [`nixos/edge/traefik.nix`](../nixos/edge/traefik.nix) asks the embedded outpost on pod-1 (`/outpost.goauthentik.io/auth/traefik`) before passing a request on
- It needs a proxy provider in mode forward auth, domain level, on the embedded outpost. The cookie is good for the whole zone
- Which route gets it: `middlewares: [authentik]` in `apps.yml` (`infra_routes` for Cockpit)

### Adding a provider

1. Groups first, if the app has roles: `<app>-<role>`, a line in the [groups table](#authentik-groups)
2. A scope mapping if the role comes from a claim (Customization, Property mappings)
3. Applications, Create with provider (the wizard), type OAuth2/OpenID
   - Client type: Confidential for a server-side app (the id and secret go into the vault), Public for a browser app (PKCE)
   - Redirect URIs, all `Strict`, the exact URLs from the app's docs
   - Scopes: `openid`, `profile`, `email` and any mapping from step 2
   - Grant types for a public client: only Authorization Code and Refresh Token. No implicit, client credentials, password or device code: each one is another way to get a token
4. Verify, don't save twice. The wizard can hang on "Saving application..." after it already saved. Reload the page, look in Applications and in Providers for a duplicate, and open the provider to check the redirect URIs, scopes and grant types really are there. A half-saved provider is fixed in the provider's edit form
5. Bindings on the application: the app's groups, policy engine mode `any`. Authentik then refuses anyone outside them before a token exists ([ADR 0058](adr/0058-access-through-authentik-groups-and-bindings.md))
6. Check the issuer and the CORS header (next section), then log in once with a user in each group and one in none

### CORS check

A public client fetches the discovery document from the browser. Authentik only sends `Access-Control-Allow-Origin` for origins that appear in the provider's redirect URIs. Without it the login hangs, the browser console shows "CORS header 'Access-Control-Allow-Origin' missing".

```bash
curl -s -D - -o /dev/null -H 'Origin: https://<app>.<domain>' https://auth.<domain>/application/o/<slug>/.well-known/openid-configuration | grep -i access-control
```

- An `access-control-allow-origin` line with the app's origin: fine
- Nothing: the redirect URIs are missing or wrong, fix them in the provider
- A CSP `default-src 'none'` violation on the login URL in the console is noise (prefetch)

## Authentik groups

Groups that decide who gets into an app and with which role. Made by hand in Authentik (Directory, Groups), like the providers. An app that maps groups to roles lists them here, so the whole picture is in one place.

| Group | App | Gives | Members |
|---|---|---|---|
| `opencloud-admins` | OpenCloud | `opencloudAdmin`: users, spaces, settings | the admin user |
| `opencloud-space-admins` | OpenCloud | `opencloudSpaceAdmin`: makes and manages spaces | nobody yet |
| `opencloud-users` | OpenCloud | `opencloudUser`: own space, shares | the household |
| `donetick-admins` | Donetick | circle admin (`admin_groups`): members, circle webhooks | the admin user |
| `donetick-users` | Donetick | member of the household circle | the household |

- A role is mapped from the group by a scope mapping on the provider (OpenCloud: `opencloud roles`). A user in none of an app's groups can't log in there
- One group per role is enough: OpenCloud takes the highest role it finds, the admin needs no second membership in `opencloud-users`
- A new app with roles: its groups as `<app>-<role>`, a line in this table, and the same groups as bindings on its application
- Offboarding: take the user out of the app's groups
- Apps set up before [ADR 0058](adr/0058-access-through-authentik-groups-and-bindings.md) get groups and bindings when they are next touched

## OpenCloud provider

The worked example. The app side: [apps.md](apps.md#opencloud). Per the [official guide](https://integrations.goauthentik.io/chat-communication-collaboration/opencloud/), web only (no desktop or mobile clients):

1. Groups `opencloud-admins`, `opencloud-space-admins` and `opencloud-users` ([Authentik groups](#authentik-groups)). A user in none of them can't log in
2. Customization, Property mappings, a scope mapping: name `opencloud roles`, scope name `roles`, expression:

   ```python
   names = [g.name for g in request.user.ak_groups.all()]
   roles = []
   if "opencloud-admins" in names:
       roles.append("opencloudAdmin")
   if "opencloud-space-admins" in names:
       roles.append("opencloudSpaceAdmin")
   if "opencloud-users" in names:
       roles.append("opencloudUser")
   return {"roles": roles}
   ```

   OpenCloud takes the first match in its own order (admin, space admin, user), so a user in several groups gets the highest
3. Applications, Create with provider: name OpenCloud, slug `opencloud` (`opencloud_oidc_slug`), provider type OAuth2/OpenID
   - Client type **Public**, client ID `web`
   - Redirect URIs, all `Strict`: `https://drive.<domain>/oidc-callback.html`, `https://drive.<domain>/oidc-silent-redirect.html`, `https://drive.<domain>/`
   - Scopes: `openid`, `profile`, `email` and the mapping `opencloud roles` (`opencloud_oidc_scopes` names the same four)
   - Grant types: Authorization Code and Refresh Token only
   - Advanced protocol settings: Logout URI `https://drive.<domain>/backchannel_logout`, method Back-channel
4. Verify after the wizard (it can hang on "Saving application..." after it saved): reload, no duplicate in Applications or Providers, the three redirect URIs are in the provider
5. Bindings on the application: the three groups, policy engine mode `any`
6. Checks:
   - `curl -s https://auth.<domain>/application/o/opencloud/.well-known/openid-configuration | grep -c issuer` is not 0
   - the [CORS check](#cors-check) with `Origin: https://drive.<domain>` shows the header. A wizard that hung may not have saved the redirect URIs: fix them in the provider's edit form
   - then the tests: [virtiofs-tests 14](virtiofs-tests.md#14-login-role-mapping-sharing-opencloud-branch)

## Backup and restore

- In pod-1's PBS job: Postgres is dumped first (`pg_dump`), then `/srv/apps` is pushed ([security](security.md#backup-and-recovery), [`roles/pbs`](../ansible/roles/pbs/README.md))
- Restore: deploy, restore the files, then the database as in [bootstrap step 7](bootstrap.md#7-restore-the-data): start the db, stop the server units (starting the db brings up the whole pod), drop and create the db, load the dump into `authentik-db`, start
- It is restored before any app that logs in through it

## Break-glass

Authentik is a single point of failure for logins ([ADR 0014](adr/0014-authentik-as-idp.md)). While it is down:

- OIDC apps: their local admin, except Vaultwarden, Actual Budget, linkding and Donetick (SSO only). Vaultwarden clients that are already logged in keep their offline copy
- Forward-auth UIs: AdGuard Home over an SSH tunnel to edge ([troubleshooting](troubleshooting.md)), Cockpit by setting `cockpit_allow_from` to `lan_cidr` or over ssh
- NetBird: the break-glass owner (`netbird_owner_email`, `vault_netbird_owner_hash`), set only while needed ([netbird_server README](../ansible/roles/netbird_server/README.md))
- check: no recovery path for a lost Authentik admin (or lost MFA device) is written down yet
