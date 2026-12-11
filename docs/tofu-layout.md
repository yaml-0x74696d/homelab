# OpenTofu layout

Where things are kept in `tofu/`, where its values come from, and how a change is applied without touching the rest.

## Where does it go

| To change | File |
|---|---|
| a guest's cores, RAM, disk | `vms` / `lxcs` map in `locals.tf` |
| an IP, a VMID, a guest's node (`guest_nodes`), a pod VM's OS (`guest_os`, every host has one, tofu reads only the pod VMs') | `ansible/group_vars/all/network.yml` |
| a MAC (`netbird_rocky` only while a NetBird rebuild runs next to the live VM, [cutover](../ansible/roles/netbird_server/README.md#cutover)), the admin user | `ansible/group_vars/all/private/private.yml` |
| the SSH key path | `ansible/group_vars/all/hosts.yml` |
| a pool path, a bind mount | `ansible/group_vars/all/storage.yml` |
| a VM's hardware, cloud-init, lifecycle | `vms.tf` |
| an LXC's mounts, features, NICs | `lxc.tf` |
| the API token, the cloud-init password | `terraform.tfvars` (not in git) |
| the image URLs (Debian, Rocky 9 + its sha256), the LXC template, datastores | `variables.tf` defaults |
| the provider version, login | `providers.tf` |
| a NetBird group, policy, route, nameserver group, setup key | `netbird.tf` |
| the NetBird PAT | `terraform.tfvars` (not in git) |
| who is in a NetBird group | `netbird_peers` in `private/private.yml` |
| the oldest allowed NetBird client, setup key lifetime | `variables.tf` defaults |

## Folders

```
tofu/
├── providers.tf               provider pin, login (token, SSH for the disk import)
├── variables.tf               inputs: credentials, image, template, datastores
├── locals.tf                  group_vars read in, the guest maps
├── netbird.tf                 NetBird groups, network, policies, DNS, setup keys
├── vms.tf                     cloud images (Debian, Rocky 9), pod-1/2/3, netbird, edge, haos
├── lxc.tf                     storage, log, iot, squid, build
├── terraform.tfvars.example   the keys for terraform.tfvars
└── README.md                  first setup, step by step
```

- Gitignored: `terraform.tfvars`, `*.tfstate*`, `.terraform/`, `*.plan`
- State is kept locally in `tofu/`, there is no remote backend

## Where the values come from

- `locals.tf` reads `network`, `ports`, `hosts`, `storage`, `apps` and `private/private.yml` with `yamldecode(file(...))`. The same files are read by Ansible and NixOS ([ADR 0007](adr/0007-group-vars-single-source-of-truth.md))
- Only what OpenTofu alone needs is kept here: sizes in the maps, credentials in tfvars. Nodes come from `guest_nodes`
- One resource per kind, `for_each` over a map: a guest is added by adding a map entry (`pod` VMs, the image per node). netbird, edge and the LXCs differ too much and are written out

## Which value is used

Weak to strong:

| # | Source | |
|---|---|---|
| 1 | `default` in `variables.tf` | image URL, template, datastores |
| 2 | `TF_VAR_<name>` environment variables | |
| 3 | `terraform.tfvars` | token, `vm_password` |
| 4 | `*.auto.tfvars` | |
| 5 | `-var-file`, `-var` | |

- `locals` can't be overridden from outside: a value from group_vars is changed in group_vars, nowhere else

## Lifecycle

| Setting | Where | Why |
|---|---|---|
| `prevent_destroy = true` | pod VMs, netbird, edge, haos, the log LXC | the databases are on the VM disk (edge: a recreate takes LAN DNS and every route down; log: the audit copy of the logs) ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md)) |
| `ignore_changes = [url]` | cloud images | Proxmox doesn't keep the source URL, imported files have none |
| `ignore_changes = [disk[0].import_from]` | VMs | the image only counts when the disk is created |
| `ignore_changes = [initialization]` | edge | NixOS owns disk and network after the bootstrap |
| `ignore_changes = [template_file_id, user_account]` | LXCs | only counted at creation |
| `reboot_after_update = false` | VMs | a change that needs a reboot waits for a planned one |

## Plan and apply

```
tofu plan                                            # full, read-only, should say "No changes"
tofu plan -target='proxmox_virtual_environment_container.iot' -out=iot.plan
tofu apply iot.plan; rm -f iot.plan
```

- Plans are written inside `tofu/` (`*.plan` is gitignored)
- A full plan also asks the NetBird API, so it needs the NetBird VM up and a valid `netbird_token`
- The full plan is safe and run often, the full apply never: only targeted plans are applied
- `-out` makes the apply run exactly what was reviewed. The plan file holds `vm_password` unmasked, so it's removed right after
- A guest that exists already is taken over with `tofu import`, then the code is fixed until the plan is empty

## Quick VMs by hand

For something to try out quickly, outside tofu: two templates on pve-3, made by hand and not managed here. IDs from 9000 up are kept for them.

| ID | Template | |
|---|---|---|
| 9001 | `rocky9-tmpl` | Rocky 9 GenericCloud |
| 9002 | `debian13-tmpl` | Debian 13 genericcloud, the image tofu already downloads |

- Both: 2 vCPU, 2 GB, `x86-64-v2-AES` (runs on every node's CPU), guest agent, the admin keys via cloud-init, no automatic upgrade at first boot (`ciupgrade 0`), no IP
- A new VM, on pve-3: `qm clone 9001 <id> --name <name>`, then `qm set <id> --ipconfig0 ip=<ip>/24,gw=<gateway>` and `qm start <id>`. Without `--full` it's a linked clone: seconds, almost no disk
- A linked clone needs its template: a template only goes once no clone uses it. A newer image gets a new template with the next ID
- Not for the guests in `locals.tf`: those import the cloud image themselves, a hand-made template would drift from the code

## Conventions

- A value that Ansible or NixOS also needs goes in group_vars and is read in `locals.tf`, never typed twice
- A stateful guest gets `prevent_destroy`
- A field that only counts at creation, or that another tool owns afterwards, goes in `ignore_changes` with a comment why
- Root-only settings on an existing CT (feature flags, bind mounts) are set on the node with `pct set`, the code is matched until the plan is empty. A new CT with a bind mount needs `pve_password` for that one apply
- `tofu fmt` and `tofu validate` run in pre-commit and CI
