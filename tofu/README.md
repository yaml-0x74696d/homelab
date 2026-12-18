# tofu

- OpenTofu builds the pod VMs, the NetBird VM, the edge VM, the Home Assistant OS VM, the storage, log and IoT gateway LXCs with the `bpg/proxmox` provider
- The Debian guests are created from a Debian cloud image, HAOS from its own image (step 3b), pod-3 from the Rocky Linux 10 cloud image (step 3c), the NetBird VM from the Rocky Linux 9 cloud image (step 3d)
- cloud-init sets the IP, the admin user and the SSH key on the Debian and Rocky guests, edge is bootstrapped by NixOS
- IPs, VMIDs, the admin user, the SSH key path and the pool paths come from `../ansible/group_vars/all/` (read in `locals.tf`), so OpenTofu and Ansible can't drift apart
- Guest sizes are in the `vms` / `lxcs` maps in `locals.tf`, nodes come from `guest_nodes` in `network.yml`, MACs from `macs` in `private.yml`
- The state and tfvars are shared by ctl-0 and ctl-1: run tofu as `just tofu <args>` from the repo root, it pulls the synced state first and pushes it after ([ADR 0061](../docs/adr/0061-ctl-1-as-the-remote-jumpbox.md), [jumpbox.md](../docs/jumpbox.md)). The SSH key comes from `admin_ssh_pubkey` in `private.yml` when set, else from the key file

## 1. Login and storage

- The provider logs in with an API token for `root@pam` that is exempt from 2FA
- One exception: API tokens can't set bind mounts or a hookscript, only `root@pam` can. The storage CT has both, so an apply that creates it or changes them runs with a short-lived root ticket, and 2FA stays on ([ADR 0057](../docs/adr/0057-root-api-calls-with-a-root-ticket.md)):

```bash
pve=https://<pve-3>:8006/api2/json/access/ticket
# 1. password -> tfa challenge
t1=$(curl -sk -d username=root@pam --data-urlencode "password=$TF_VAR_pve_password" $pve | jq -r .data.ticket)
# 2. challenge + totp code -> ticket (lives 2 h)
r=$(curl -sk -d username=root@pam --data-urlencode "tfa-challenge=$t1" --data-urlencode "password=totp:<code>" $pve)
export PROXMOX_VE_AUTH_TICKET=$(jq -r .data.ticket <<<"$r") PROXMOX_VE_CSRF_PREVENTION_TOKEN=$(jq -r .data.CSRFPreventionToken <<<"$r")
unset TF_VAR_pve_password
# 3. empty token, so the provider takes the ticket. no saved plan file, it clashes with -var
tofu apply -target=proxmox_virtual_environment_container.storage -var 'pve_api_token='
unset PROXMOX_VE_AUTH_TICKET PROXMOX_VE_CSRF_PREVENTION_TOKEN
```

- On ctl-0 (fish) use `set -x` / `set -e` for the exports. Check the ticket isn't `null` before the apply, an expired code gives none
- LXC feature flags are root-only too: on an existing CT, set them on the node (`pct set <vmid> --features nesting=1`), then `tofu plan` shows no diff
- Turn on the **import** content type on the `local` datastore, it's needed for the cloud image (Datacenter → Storage → local → Content → Import)
- Run `ssh-add` with your root key, the provider also uses SSH (for the disk import)

## 2. tfvars

```bash
cp terraform.tfvars.example terraform.tfvars   # then edit
```

- Set `pve_api_token` and `vm_password` (the same as `sudo_pass` in the vault)

## 3. LXC template (once per node with an LXC: pve-3 and `iot_node`)

```bash
pveam update && pveam download local debian-13-standard_13.6-1_amd64.tar.zst
```

- If the file name differs from the default, change `lxc_template`

## 3b. HAOS image (once, on pve-3)

Upstream ships `.qcow2.xz`, Proxmox can't unpack xz, so it's unpacked by hand into the import dir (`haos_image`):

```bash
v=<version>   # github.com/home-assistant/operating-system/releases
wget -qO- https://github.com/home-assistant/operating-system/releases/download/$v/haos_ova-$v.qcow2.xz \
  | xz -d > /var/lib/vz/import/haos.qcow2
```

- Only read when the disk is created, HAOS updates itself after that
- The router pins `haos_ip` to `macs.haos` (DHCP reservation), HAOS has no cloud-init

## 3c. Rocky Linux 10 image (by tofu, on pve-3)

pod-3 runs Rocky Linux 10 ([ADR 0047](../docs/adr/0047-pod-3-on-rocky-linux-10.md)). Tofu downloads the image itself, to pve-3 only (`proxmox_download_file.rocky10`).

- `rocky10_image_url` is a versioned file of the Rocky 10 GenericCloud-Base images on dl.rockylinux.org, `rocky10_image_sha256` is its checksum from the `.CHECKSUM` file next to it. Both go up together, the checksum has no default and goes into `terraform.tfvars`
- Only read when the disk is created. The VM keeps its disk after that (`ignore_changes` on `import_from` and `url`), so a newer image never touches it
- The pod VMs whose `guest_os` is `rocky` (`network.yml`, read into `image` in `locals.tf`) use it, the others take the Debian cloud image

## 3d. Rocky image (pve-2, by tofu)

The NetBird VM runs Rocky Linux 9 ([ADR 0051](../docs/adr/0051-netbird-vm-on-rocky-linux-9.md)). Tofu downloads the image itself, to pve-2 only (`proxmox_download_file.rocky9`).

- `rocky9_image_url` is a versioned file of the Rocky 9 GenericCloud-Base images, `rocky9_image_sha256` is its checksum from the `CHECKSUM` file next to it. Both go up together, the checksum has no default
- Only read when the disk is created. The VM keeps its disk (`ignore_changes` on `import_from`), so a newer image never touches it
- The VM is a plain `proxmox_virtual_environment_vm.netbird`, built like a pod VM. The cutover from the NixOS VM: [roles/netbird_server/README.md](../ansible/roles/netbird_server/README.md#cutover)

## 4. Apply

The storage CT bind-mounts the pool disk's shares folder and the bay's shares dataset, so both have to exist first (the pool role makes the folder, the bay is a ZFS dataset made by hand, [bootstrap](../docs/bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)):

```bash
cd ../ansible && ansible-playbook playbooks/deploy-storage.yml --limit pve-3
cd ../tofu
tofu init
tofu apply
```

- The pod VMs, the NetBird VM, edge and the HAOS VM have `prevent_destroy`, because their databases live on the VM disk (edge: a recreate takes LAN DNS and every route down)
- Never apply a plan that replaces one of them

## 4b. Add the incident evidence volume on an existing log CT

The evidence mount has its own 16 GiB limit. It holds incident log
exports and RAM-state artifacts, with CT backup and replication disabled.
Keep it restricted to container root until an evidence writer is configured.

1. On the node hosting CT 301, check its mount points and confirm `mp1` is
   free and `vmdata` has space. The existing Loki mount uses `mp0`.
2. From the controller checkout, run
   `just tofu plan -target=proxmox_virtual_environment_container.log`.
   Expect one in-place mount addition. Stop if the plan shows replacement,
   removal, or changes to existing mounts.
3. Apply the reviewed plan in a maintenance window. The provider reboots
   a running CT after a mount point update.
   [Provider mount update behavior](https://github.com/bpg/terraform-provider-proxmox/pull/3368)
4. Confirm the new path is mounted inside CT 301. On the controller, run
   `ansible-playbook playbooks/deploy-loki.yml --tags incident_evidence`
   from `ansible/`. The play sets `root:root` and mode `0700` on the
   mounted volume. A normal Loki deployment also sets those permissions.
   Verify rsyslog, Alloy, and Loki are active.

## 5. Guest agent on a fresh build

- `vms.tf` has `agent { enabled = true }`, but a fresh Debian guest has no agent yet, so the first apply can hang waiting for it
- for the first apply set it to `false`, then back to `true` after `vm-preparation.yml` (pod VMs, NetBird) or nixos-anywhere (edge) and apply again

## 5b. Provider 0.124 and the virtiofs exports

`providers.tf` asks for `bpg/proxmox ~> 0.124` (was `~> 0.66`, the lock file had 0.111.1). The lock file is not touched here: run `tofu init -upgrade` once on ctl-0 and commit the new `.terraform.lock.hcl`.

Breaking changes between 0.111 and 0.124 and what they mean here:

| Version | Change | Here |
|---|---|---|
| 0.119 | file ids and disk serials Proxmox can't parse are rejected | no `serial` or `file_id` is set anywhere, nothing to change |
| 0.120 | CD-ROM, default `tpm_state`, `efi_disk` and `amd_sev` are recorded on import | only haos has an `efi_disk`, and it is declared (`type = "4m"`, `pre_enrolled_keys = false`), so an import or refresh shows no diff. No CD-ROM or TPM in use |
| 0.121 | creating an ACL that exists fails | no ACL resources |
| 0.122 | LXC `cpu.cores` can be unset, rootfs `replicate` defaults to true | `cores` is set on every CT. `disk { replicate = false }` is now explicit on all four (storage, log, iot, squid), there is no replication job |
| 0.123 | a mount point's `volume` change is applied to another volume id | the storage CT only has host-path binds. Changing a bind's host path or adding or removing one before the others still recreates the CT, as before. Its mount points changed with the virtiofs layout, see below |
| 0.124 | create and clone fail on a taken VM or CT id | the ids come from `network.yml`, a clash is now an error instead of a surprise |

What to expect from the first `tofu plan` after the upgrade:

- First: `tofu init -upgrade` on ctl-0, and commit the new `tofu/.terraform.lock.hcl` (it still pins 0.111.1 here, so `tofu validate` and the pre-commit hook fail until then, and `just check` too)

- Existing guests: no changes. If one CT shows `disk[0].replicate` going from `true` to `false` it is an in-place update, no restart
- Read the plan for any `replace` and stop there, the stateful VMs have `prevent_destroy`
- New: two `proxmox_hardware_mapping_dir.virtiofs` (`data`, `archive`, node of pod-3, paths from `locals.tf`) and on `pod["pod-3"]` two `virtiofs` blocks. On an existing pod-3 that is an in-place change that stays pending until a `qm stop` and `qm start`, `reboot_after_update = false`. A new pod-3 gets them at the create
- The storage CT: mount points are now `samba` (pool), one per bay dataset, and `data` read-only. The CT is created fresh at the swap, so nothing is replaced then. On the running old CT the plan would recreate it, don't apply it there
- The hardware mapping needs `Mapping.Modify` on `/mapping/dir` for the token (`root@pam` has it) and `virtiofsd` on the node (`roles/pve_virtiofs`)
- Not checked here: tofu isn't installed where this was written, none of this was planned or validated

## 6. NetBird

`netbird.tf` holds the VPN's groups, Network, policies, nameserver group and setup keys ([ADR 0040](../docs/adr/0040-netbird-policy-as-code.md)). The NetBird VM has to exist first.

- Make the service user `tofu` and its token, put it in `netbird_token`: [netbird.md, the tofu token](../docs/netbird.md#administration)
- The management API is LAN-only, so run it from the LAN or a VPN peer that can reach `nb.<domain>`
- Group members are the peer ids in `netbird_peers` in `private.yml`
- The built-in `Default` policy has to be imported once before the first apply
- On a fresh lab import only that one: `tofu import netbird_policy.default <id>` (the id is in the dashboard URL of `Default`). If `data.netbird_peer.pod2` blocks the import, use an `import {}` block in the stage-1 targeted apply instead
- The `vpn_dns_*` policies are one policy per protocol (`["udp"]`, `["tcp"]`): the provider takes a single rule per policy. `-target=netbird_policy.vpn_dns_admin` covers both
- A full plan needs the VM up and a valid token. `data.netbird_peer.pod2` needs pod-2 enrolled, so the first apply is staged:

```bash
tofu plan -out=nb.plan \
  -target=netbird_policy.admin_lan -target=netbird_policy.household_web \
  -target=netbird_policy.vpn_dns_admin -target=netbird_policy.vpn_dns_household \
  -target=netbird_policy.default -target=netbird_network_router.lan \
  -target=netbird_network_resource.edge -target=netbird_network_resource.netbird \
  -target=netbird_network_resource.lan -target=netbird_setup_key.this
tofu apply nb.plan; rm -f nb.plan
# stage 2, once pod-2 is enrolled
tofu plan -out=nb.plan -target=netbird_nameserver_group.lab -target=netbird_dns_settings.this
tofu apply nb.plan; rm -f nb.plan
```

- Plans are written inside `tofu/` (`*.plan` is gitignored) and removed right after, because a saved plan holds secrets in clear

- `tofu output -json netbird_setup_keys` prints the keys, the `routing` one goes in the vault as `vault_netbird_setup_key`
- The keys are one-off and expire after `netbird_setup_key_expiry_seconds`. A new device, or re-enrolling pod-2, needs a fresh key: [netbird.md, onboarding step 1](../docs/netbird.md#onboarding-a-device)
- Adopting click-made objects: [docs/netbird-by-hand.md](../docs/netbird-by-hand.md)

## Parked guests

While pve-1 or pve-2 is rebuilt, its guests run on pve-3 (CT 302 on pve-2) by hand ([new-hardware](../docs/new-hardware.md#encrypt-pve-1--pve-2-one-at-a-time)). `guest_nodes` stays as it is, so the code and the real node disagree until the guests are back.

- Plans are fine, applies are not. A plan only reads, and shows the parked guests as a diff (the provider finds a guest by node and VMID, so it probably wants to replace it, and `prevent_destroy` stops that anyway). tim checks: one `tofu plan -target=...` on a parked guest before the first move, to see which it is
- The API endpoint defaults to pve-1. While pve-1 is down, point it at pve-3: `tofu plan -var 'pve_endpoint=https://<pve-3 ip>:8006/'`
- No `tofu apply` while a guest is parked, not even targeted
- Don't edit `guest_nodes` to match: `iot_node` follows it and Ansible plays use it
- `deploy-authentik.yml` reads the thin pool of the node `guest_nodes` names for pod-1. While pod-1 is parked on pve-3 that is the wrong pool (or a node that is down): don't run it
- After the guests are back, `tofu plan` shows one create on the rebuilt node, `proxmox_download_file.debian["<node>"]` (the new install has no image yet). Apply only that: `tofu apply -target='proxmox_download_file.debian["<node>"]'`. Anything else is a guest on the wrong node: move it, don't apply

## Related

- [ADR 0001: OpenTofu and cloud-init for VMs](../docs/adr/0001-tofu-and-cloud-init-for-vms.md)
- [ADR 0005: prevent_destroy on stateful VMs](../docs/adr/0005-prevent-destroy-on-stateful-vms.md)
- [ADR 0040: NetBird policy as code](../docs/adr/0040-netbird-policy-as-code.md)
- [docs/netbird.md](../docs/netbird.md): onboarding a device, running the vpn
