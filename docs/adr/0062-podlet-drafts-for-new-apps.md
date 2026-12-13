# 62. podlet drafts for new apps, compose only for trying

Status: Declined

Touches: role:podman_app

## Context

- Apps run as quadlets rendered from Jinja templates in `ansible/apps/<app>/*.container.j2` ([0021](0021-podman-quadlets.md))
- A new app starts from copying a similar one (`docs/apps.md`, Add an app, step 2), and every option of the app's compose file is found and typed by hand
- Most apps document themselves with a compose file, and I'd like to try an app with compose before it goes into the repo
- podlet turns a compose file or a `podman run` command into quadlet files
- CI already checks the rendered units with `quadlet -dryrun` (`just quadlet`, `.github/workflows/podman.yml`)

- Alternatives:
  - Compose as the source in the repo, podlet at render time (why not: the Jinja values, podman secrets, `Notify=healthy` and the health checks from the apps map don't map 1:1 to compose, one more tool in the render, a rebuild of [0021](0021-podman-quadlets.md))
  - podlet in CI as a check (why not: `quadlet -dryrun` already validates with podman's own parser)
  - A draft helper by hand, the templates stay the source (chosen)
- Why: compose stays a way to try an app, the `.j2` units keep the control they have now

## Decision

The setup:
- `just podlet <compose file>` runs podlet as a container (`podlet_image`, `ghcr.io/containers/podlet:v0.3.2`) and prints quadlet drafts, it writes nothing
- `podlet_podman` (5.4, the podman of Debian trixie and Rocky Linux 10) keeps the drafts to keys the hosts know
- `--pod` makes one pod for a compose file with more than one service, like the apps map does

How it runs:
1. Try the app with compose until it works
2. `just podlet <compose file>`
3. Port the draft by hand into `ansible/apps/<app>/*.container.j2`: ports to `{{ podman_app_entry.port }}`, passwords to `Secret=` and the vault, volumes to `{{ podman_app_dir }}`, health checks and restarts out (the apps map and the role's drop-ins set them)
4. From then on the `.j2` units are the source, the compose file isn't kept

- Enforced by: nothing to enforce, the recipe is optional. The steps are in `docs/apps.md`, Add an app, step 2

## Consequences

- Easier: a long compose file (many env vars, several services) becomes a draft without retyping
- Easier: nothing to install, podman pulls the pinned image

- Harder: the porting stays manual, the draft looks different from the house units
- Harder: `podlet_image` and `podlet_podman` have to follow podlet's releases and the hosts' podman

- Accepted: on a simple app the draft saves little over copying a similar one

- Trial: on the next new app. If the draft doesn't save noticeable work, the recipe and the docs line go again and this ADR is dropped. If it helps, the status becomes Accepted

- Trial result (Donetick): podlet only ran after two changes to the compose file, a top-level `name:` (`--pod` needs it) and `depends_on` without `condition: service_healthy`. The draft was three small units, rewritten by hand in the house style anyway
- Declined: porting from a similar app stays the way to add one. `just podlet` stays as an optional helper, not a step

- Related: [0021](0021-podman-quadlets.md) (podman quadlets), [0047](0047-pod-3-on-rocky-linux-10.md) (pod-3 on Rocky Linux), [0063](0063-sandbox-vm-for-compose-trials.md) (the sandbox for step 1)
