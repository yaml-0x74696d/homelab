# 31. Semaphore on a single-board computer as the always-on runner

Status: Accepted

Touches: app:semaphore, host:ctl-1, playbook:ctl-preparation.yml, role:ctl_base

## Context

- Every playbook ran by hand from ctl-0, my desktop, which is only on when I use it
- Updates, AIDE checks and deploys should also run on a schedule, with a run history
- I didn't want another VM in the cluster for it, and an unused single-board computer was lying around
- ctl-1 is a small arm64 board with little RAM, so the PBS client (amd64 only) doesn't run there

- Alternatives:
  - cron or systemd timers on ctl-0 (why not: ctl-0 is off most of the time)
  - AWX (why not: needs Kubernetes, see [0033](0033-no-kubernetes.md))
  - Rundeck (why not: a Java server, too heavy for 1 GB)
  - A VM in the cluster (why not: one more guest to run, and it goes down with the cluster it manages)
  - Semaphore on a single-board computer (chosen)
  - Keep running everything by hand (why not: nothing runs while ctl-0 is off)
  - Authentik forward-auth in front of the route (why not: Semaphore logs in through OIDC itself, a second login on top, and API tokens and webhooks can't follow the redirect)
- Why Semaphore: open source, one Go binary with SQLite, an ARM64 image, schedules and run history in a web UI

## Decision

The setup:
- ctl-1 (`ctl1_ip`) is a single-board computer on a Debian-based arm64 OS, bare metal outside tofu, in the `podman_hosts` group
- `playbooks/ctl-preparation.yml` runs `vm_base`, `podman_base`, `roles/ctl_base` and `aide` on it
- Semaphore is a rootless Podman app (`apps/semaphore`, [0021](0021-podman-quadlets.md)) with SQLite, behind Traefik as `semaphore.<domain>`
- Login through Authentik OIDC ([0014](0014-authentik-as-idp.md)), plus a local `semaphore_admin_user` as break-glass
- The container runs on the host network: ansible has to reach ctl-1's own sshd, and pasta hands `ctl1_ip` back to the container

The code it runs:
- A git clone of the public repo on `semaphore_repo_version` (`main`) at `semaphore_repo_dir`, mounted read-only into the container
- `playbooks/repo-pull.yml` pulls it, as a Semaphore template
- The quadlet sets `ANSIBLE_CONFIG`, `AIDE_CHECKSUM_DIR` and `HOMELAB_PRIVATE_DIR` and forwards them to the tasks (`SEMAPHORE_FORWARDED_ENV_VARS`), so templates need no variable group
- The gitignored `vault.yml` and `private.yml` come from ctl-0 (`ctl_base_private_files`, tag `private-files`)
- ctl-0's `<private_dir>/apps` (the private config overlays, nothing else from that dir) syncs both ways with `semaphore_private_dir` through Syncthing ([0039](0039-syncthing-between-ctl-0-and-ctl-1.md)) and is mounted read-only at that path. `HOMELAB_PRIVATE_DIR` points `podman_app` at it, `private.yml`'s `~/...` would be the container user's home
- The vault password and Semaphore's ssh key live only in Semaphore's key store, encrypted with `semaphore_key_encryption`. No vault password and no tofu state on ctl-1
- `ansible.cfg` needs a `.vault_pass`, so the clone gets a dummy one, the real password comes from the key store
- Semaphore's public key goes to every host through `push-keys.yml`

Schedules (set in the UI, Semaphore's own database):
- `repo-pull` daily 11:45, `aide` daily 13:15, `update` Saturday 14:00 with `--limit 'all:!ctl-1'` ([0024](0024-ansible-run-os-updates.md))
- Gatus reads each one's last run through the API (`gatus_semaphore_templates`, a guest-role user's token) and alerts when it failed

AIDE hashes:
- Semaphore keeps the accepted hashes in its own rw dir (`/srv/apps/semaphore/aide`, `AIDE_CHECKSUM_DIR`). That copy is the reference for every Debian host, ctl-1 included
- `aide-accept.yml` accepts in Semaphore through the survey var `aide_accept=yes`, the diff stays in the task log
- ctl-0's `ansible/aide` is a copy, Syncthing keeps it the same in both directions. The NixOS VMs' hashes stay on ctl-0 (`nixos/aide-accept.sh <host>`)

- Enforced by: the read-only repo and private dir mounts, ufw on ctl-1 (port from `allow_from` only, ssh from the LAN), and the hash compare in `roles/aide` before every run and accept

## Consequences

- Easier: updates and AIDE checks run on a schedule while ctl-0 is off, with a history per run
- Easier: everything runs from one git branch, the private files and `private_dir` come from one tagged run from ctl-0, nothing copied by hand

- Harder: a vault, `private.yml` or `private_dir` change needs a run from ctl-0 before Semaphore sees it
- Harder: ctl-1 holds the keys to every host, so it is the most valuable box to break into

- Accepted: SSH host keys are trusted on first contact (`StrictHostKeyChecking=accept-new`), on ctl-0 and in Semaphore, which keeps its own `known_hosts` on its data dir (`semaphore_known_hosts`). A changed key fails the run and is removed by hand on both
- Accepted: ctl-1 holds the AIDE hashes for all hosts, itself included. Root on ctl-1 could swap a database and its hash together. ctl-0's Syncthing versions (`.stversions`) are the cross-check, the copy itself follows ctl-1
- Accepted: `aide_accept=yes` accepts what the run finds, without a second look before the swap
- Accepted: no backup of ctl-1. Projects and templates are quick to redo, the run history is lost with the card
- Accepted: the SD card wears, so the journal is volatile and goes to the log LXC ([0022](0022-central-logging-relp.md))
- Accepted: whoever can merge to `main` runs code as root on every Debian host within a day: `repo-pull` takes `main` at 11:45, `aide` runs from it at 13:15, `update` on Saturdays. Same guards as in [0050](0050-nixos-for-edge.md): PR only, the `checks` CI job, two-factor login

- Related: [0009](0009-aide-with-manual-accept.md) (AIDE), [0014](0014-authentik-as-idp.md), [0016](0016-ansible-vault-for-secrets.md) (vault), [0021](0021-podman-quadlets.md), [0022](0022-central-logging-relp.md), [0024](0024-ansible-run-os-updates.md) (updates), [0026](0026-ufw-as-guest-firewall.md), [0027](0027-gatus-generated-from-apps-map.md) (failed runs), [0033](0033-no-kubernetes.md), [0050](0050-nixos-for-edge.md) (same trust in main), [0039](0039-syncthing-between-ctl-0-and-ctl-1.md) (syncthing with ctl-0), [0065](0065-pull-based-rollout-from-main.md)
