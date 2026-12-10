# 63. A sandbox VM for trying apps with compose

Status: Proposed

Touches: role:sandbox

## Context

- Apps run as rootless Podman quadlets on the pod VMs ([0021](0021-podman-quadlets.md)), and porting one takes real work
- Most apps document themselves with a compose file, and [0062](0062-podlet-drafts-for-new-apps.md) starts a port from trying the app with compose first
- There was no place to do that trial outside the hosts that run the real apps
- pve-3 has spare RAM and disk next to pod-3

- Alternatives:
  - Try on a pod VM with Podman (why not: compose files don't run 1:1 on Podman, and trials would mess with the hosts that run the real apps)
  - Docker in an LXC (why not: needs nesting in the CT and shares pve-3's kernel with random images)
  - Write the quadlets straight away (why not: porting work before knowing if the app is worth keeping)
  - A VM with Docker, only for trials (chosen)
- Why: the app's own compose file runs as-is, on a box that can break without touching anything else

## Decision

The setup:
- `sandbox`, VM 199 on pve-3 at `sandbox_ip` (192.168.178.199), Debian 13, 4 vCPU, 8 GB, 32 GB, in the cloud-init VM map of `tofu/locals.tf`
- Docker and compose from Debian's repo, caddy-docker-proxy on plain http port 80 (`roles/sandbox`, `playbooks/deploy-sandbox.yml`)
- AdGuard on edge sends `*.test.<domain>` to `sandbox_ip` (`nixos/edge/adguard.nix`), a trial app gets its name from two Caddy labels
- The pve firewall leaves it unfiltered like the pods (`pve_firewall_open_guests`)
- Off between trials: `on_boot = false`, and tofu ignores `started` on these VMs, so power is done by hand

What it doesn't get:
- Its own inventory group only, none of the shared plays (base, update, aide, login banner, ssh keys) target it
- No backups, no Gatus checks, no SSO. Compose files and app data live only on the box, never in git

How it runs:
1. Start the VM, put the app's compose file in `/opt/sandbox/<app>/`, `docker compose up -d`
2. Kept: port it with [0062](0062-podlet-drafts-for-new-apps.md), then `docker compose down -v` on the sandbox
3. Not kept: `docker compose down -v` and the folder goes
4. Shut the VM down

- Enforced by: nothing to enforce. The inventory keeps it out of the shared plays, `login-banner.yml` and `push-keys.yml` exclude it by name

## Consequences

- Easier: an app's compose file from its docs runs as-is, with a real name under `*.test`
- Easier: a broken trial can't touch the real apps, and the whole VM can be rebuilt from tofu

- Harder: a second container runtime (Docker) next to Podman, only on this box
- Harder: unpatched while it's off and outside the update play, it gets its updates by hand when a trial starts

- Accepted: plain http and local logins on the trial apps, SSO and TLS get tested once an app is ported
- Accepted: nothing on the box is backed up, a trial used for real data has to move before it's torn down

- Related: [0021](0021-podman-quadlets.md) (podman quadlets), [0062](0062-podlet-drafts-for-new-apps.md) (podlet drafts)
