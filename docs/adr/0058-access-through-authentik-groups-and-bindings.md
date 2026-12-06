# 58. Access to apps through Authentik groups and application bindings

Status: Accepted

Touches: app:authentik, app:opencloud

## Context

- Authentik is the login for the apps ([0014](0014-authentik-as-idp.md)). An application without bindings lets every Authentik user log in, and each app decides on its own who it lets in
- OpenCloud is the first app whose roles come from Authentik: no `roles` claim, no login ([0054](0054-opencloud-as-the-drive.md))
- Setting up its provider by hand showed how many ways a provider can hand out tokens: the wizard offers implicit, client credentials, password and device code next to Authorization Code
- I want one place to see who gets into what, and leaving the household should be one step

- Alternatives:
  - User management inside each app (why not: one list per app, offboarding means visiting every app, and the IdP knows nothing about it)
  - Groups and a role claim, but no bindings, the app refuses an empty role (why not: works, but the user sees a confusing error page from the app, and the app is the only lock)
  - One global "users" group bound to every app (why not: says nothing about which app or which role, everyone gets everything)
  - Groups per app and role plus bindings (chosen)
- Why: the IdP decides whether, the app decides what

## Decision

Groups and roles:
- Roles come from Authentik groups named `<app>-<role>`, one group per role (OpenCloud: `opencloud-admins`, `opencloud-space-admins`, `opencloud-users`)
- A scope mapping on the provider turns the groups into the app's claim (OpenCloud: `opencloud roles` emits the `roles` claim)
- The groups are listed in one table in [authentik.md](../authentik.md#authentik-groups)

Bindings:
- Every app's application in Authentik gets its groups as bindings, policy engine mode `any`
- Authentik refuses a user outside those groups before a token exists. The app still checks the role it gets

Grant types:
- A browser app (public client, PKCE) gets only Authorization Code and Refresh Token
- No implicit, client credentials, password or device code: each enabled grant type is one more way to get a token

- Enforced by: nothing in code, Authentik is set up by hand. The checklist in [authentik.md](../authentik.md#adding-a-provider) holds the steps

## Consequences

- Easier: offboarding is taking a user out of the groups, every app follows
- Easier: one table shows who gets into which app with which role
- Easier: two locks, a user outside the groups never reaches the app at all

- Harder: a new app with roles needs its groups, a scope mapping, bindings and a line in the groups table
- Harder: all of it is clicks in the admin UI, only the database backup keeps it

- Accepted: apps set up before this get groups and bindings when they are next touched

- Related: [0014](0014-authentik-as-idp.md), [0054](0054-opencloud-as-the-drive.md)
