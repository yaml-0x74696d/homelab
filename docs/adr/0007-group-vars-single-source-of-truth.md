# 7. group_vars as the single source of truth

Status: Accepted

Touches: none

## Context

- Three tools describe the same lab: Ansible (config + apps), OpenTofu (VMs/LXC) and NixOS (the NetBird VM and edge)
- IPs, VMIDs, ports, MACs and schedules were copied between them and drifted apart
- After DNS moved to the `.53` service IP, an OpenTofu resolver setting still pointed at the old Pi-hole host `.201`. It silently fell through to the gateway
- Before the change, the same values were copied all over the repo:

  | Value | Copies |
  |---|---|
  | LAN CIDR | 7 |
  | NetBird IP | 5 |
  | Gateway | 4 |
  | Domain | ~30 |
  | NetBird MAC | OpenTofu + Nix |
  | Relay port range | PVE firewall + Nix |
  | AIDE schedule | Ansible + Nix |

- Alternatives:
  - OpenTofu outputs → Ansible inventory (why not: only exists after `tofu apply`, Nix can't read it)
  - A separate facts file all three read (why not: Ansible would need lookups instead of native group_vars, one more file for no gain)
  - NetBox / an IPAM (why not: another service to run, overkill for ~10 IPs)
  - Keep copies (why not: they drifted)

## Decision

The source:
- `ansible/group_vars/all/` holds the facts, split by topic: `network.yml`, `ports.yml`, `storage.yml`, `hosts.yml`, `app_settings.yml`, `apps.yml` (the apps map), `base.yml`
- `private/private.yml` holds the non-secret facts that stay out of the public repo (MACs), gitignored
- `vault.yml` holds the secrets and is only read by Ansible
- Shared schedules and timeouts live there too (`schedules.yml` for every timer, `ntfy_timeout`, SSH settings), so the Ansible hosts and the NixOS VMs behave the same

How each tool reads it:
- Ansible: as normal group_vars, the inventory's `ansible_host` points at the `*_ip` variables
- OpenTofu: `tofu/locals.tf` reads network/ports/hosts/storage/apps/private with `yamldecode(file(...))`, and the VM specs (`vms`/`lxcs` maps) are built on top
- Nix: `nixos/facts.nix` turns network/ports/hosts/app_settings/apps/base/schedules/private into JSON with yq-go at build time (import from derivation). Every module gets the result as `specialArgs.facts`
- Shell: `nixos/update.sh` and `aide-accept.sh` read `<host>_ip` (`netbird_ip`, `edge_ip`) with `nix run nixpkgs#yq-go`

- Enforced by: `just check` runs `tofu validate` and `nix flake check` against the same files, so a missing or renamed variable fails

## Consequences

- Easier: an IP, port or schedule is changed once, and tofu plan, the Nix build and Ansible all pick it up

- Harder: YAML that OpenTofu or Nix reads must stay plain. Jinja values (`mqtt_broker_ip: "{{ iot_lan_ip }}"`, the allow lists in `ports.yml`) only work in Ansible
- Harder: `nix flake check --no-build` can't work, because facts.nix needs a build
- Harder: flakes only see files tracked by git, so a new vars file has to be added to git first

- Accepted: the NixOS flake reaches outside its own folder (`../ansible`), so it only works from a full checkout of the repo
- Accepted: it's one big shared namespace. Role-specific settings still go in `roles/<role>/defaults`, only facts used by more than one tool belong here

- Related: [0001](0001-tofu-and-cloud-init-for-vms.md), [0032](0032-edge-vm-traefik-adguard-on-nixos.md) (routes from apps.yml), [0050](0050-nixos-for-edge.md)
