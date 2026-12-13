# 67. Park Vikunja

Status: Proposed

Touches: app:ntfy

## Context

- Vikunja came in with [0064](0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md) as the task list, and Donetick takes the chores ([0066](0066-donetick-for-household-chores.md))
- With the chores in Donetick, Vikunja has no use left
- Apps leave the repo only through git history so far: Nextcloud's entry and units were deleted ([0053](0053-virtiofs-for-pod-3-data.md)), bringing it back means digging out an old commit

- Alternatives:
  - Keep it running next to Donetick (why not: no use left)
  - Delete it like Nextcloud (why not: I want to be able to put it back without git archaeology)
  - A `deploy: false` flag on the entry (why not: about 40 places read `apps`, each would need to skip it)
  - Park it: not deployed, files kept next to its units (chosen)
- Why: nothing reads a parked app, and everything to bring it back is in one folder

## Decision

The setup:
- Vikunja's `apps.yml` entry moves to `apps/vikunja/apps-entry.yml`, which nothing loads. Its unit templates stay in `apps/vikunja/`
- Its play leaves `site.yml`, its pg_dump line leaves `host_vars/pod-3.yml`, its vault keys leave `vault.yml.example` and are listed in the header of `apps-entry.yml`
- Its data on pod-3 (`/srv/apps/vikunja`, the user, the Authentik application, the vault keys) is removed by hand, without a final dump
- ntfy stays, now for Donetick's reminders

How a parked app comes back:
1. Paste the entry from `apps-entry.yml` under `apps:` in `group_vars/all/apps.yml`
2. Its play back into `site.yml`, its pg_dump line back into `host_vars`, its vault keys back
3. `just deploy-app <name>`, then the by-hand steps in `docs/apps.md`

- Enforced by: nothing to enforce. Every consumer reads `apps`, a parked entry isn't in it

## Consequences

- Easier: one task app less on pod-3, one Authentik application less
- Easier: the parked pattern works for any later app, `docs/apps.md` lists them under Parked apps

- Harder: the parked units aren't rendered or checked by CI, they can rot until they come back

- Accepted: Vikunja's tasks are gone, there was no dump

- Related: [0053](0053-virtiofs-for-pod-3-data.md) (Nextcloud's removal), [0064](0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md), [0066](0066-donetick-for-household-chores.md)
