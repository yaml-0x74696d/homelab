# 65. Pull-based rollout from main

Status: Accepted

Touches: playbook:apps-converge.yml, playbook:docs-publish.yml, playbook:docs-hub.yml, host:ctl-1, host:edge, app:gatus, app:homepage, app:nginx, app:prometheus, app:grafana, app:docmost

## Context

- Gatus, Homepage and Prometheus are built from the whole `apps.yml` map ([0027](0027-gatus-generated-from-apps-map.md)). Every new app or route means deploying them too, and I forget it
- `drift-check.yml` catches that every night, but it only alerts. The fix is still a deploy by hand
- The docs hub on `web.<domain>/hub/` and the docs in Docmost ([0064](0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md)) go stale the same way
- Edge already pulls: its NixOS `autoUpgrade` builds from `main` every night ([0050](0050-nixos-for-edge.md))
- Semaphore on ctl-1 already has a clone of `main`, kept current by `repo-pull.yml` ([0031](0031-semaphore-on-a-single-board-computer.md))
- The repo is public, and nothing in the lab is reachable from the internet

- Alternatives:
  - GitHub Actions with a self-hosted runner in the lab (why not: public repo, a runner with ssh to every host behind one workflow file)
  - Deploy every app daily (why not: image tags, secrets and database changes would go live without me watching)
  - Deploy only what changed since the last run, from a `git diff` (why not: more moving parts, a fixed list is enough for five config apps)
  - Keep deploying by hand (why not: Homepage and Gatus drift after every `apps.yml` change)
  - Semaphore pulls `main` and deploys a fixed list of config-only apps (chosen)
- Why: nothing from outside pushes into the lab, and the apps that drift most are the ones that hold no data

## Decision

The setup:
- `playbooks/apps-converge.yml` imports `deploy-app.yml` once per app (gatus, prometheus, grafana, homepage, nginx). Not an `include_role` loop: the handlers of a looped role see the last app's variables, the first run restarted nginx for a Gatus change. It restarts only what changed and puts hand changes back
- `playbooks/docs-publish.yml` runs `docs-hub.yml`, then `scripts/wiki_sync.py`, which replaces the Docmost space `homelab` with the docs from the checkout. It logs in as a local Docmost user that is space admin of Homelab only (`docmost_bot_email`, `docmost_bot_pass` in the vault) and talks to the app port, so `ctl-1` is in Docmost's `allow_from`
- Edge keeps its nightly `autoUpgrade` from `main` (`edge_upgrade_time`)
- Every other app is deployed by hand with `deploy-app.yml`. `drift-check.yml` stays as the guard for the five

How it runs:
1. `repo-pull` updates the clone on ctl-1
2. `apps-converge` runs daily at 12:00, `docs-publish` daily at 12:30, both set in Semaphore's UI, one after the other because ctl-1 has little memory
3. Both can be started by hand in Semaphore after a merge

- Enforced by: the Semaphore schedules and the Gatus heartbeats of both templates

## Consequences

- Easier: a merge to `main` reaches Homepage, Gatus and the docs by itself, by the next noon at the latest
- Easier: no credentials for the lab live on GitHub, and no runner listens for it

- Harder: a bad change to one of the five apps goes live without me watching. drift-check and Gatus are the only net
- Harder: `wiki_sync.py` uses the endpoints Docmost's own web app calls, its REST API is in the paid edition. A Docmost update can break the job, the old pages stay then

- Accepted: edits made in Docmost's Homelab space are lost on the next sync, git is the source
- Accepted: a merge can take up to a day to go live unless I start the job

- Later: the jobs move from ctl-1 to the build CT ([0061](0061-ctl-1-as-the-remote-jumpbox.md))

- Related: [0027](0027-gatus-generated-from-apps-map.md) (gatus from the map), [0031](0031-semaphore-on-a-single-board-computer.md) (semaphore), [0050](0050-nixos-for-edge.md) (edge), [0061](0061-ctl-1-as-the-remote-jumpbox.md), [0064](0064-cyberchef-docmost-vikunja-and-ntfy-on-pod-3.md)
