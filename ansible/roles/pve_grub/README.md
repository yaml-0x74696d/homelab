# pve_grub

- Sets a GRUB superuser and password on the PVE nodes, and keeps the boot entries open so a node still boots by itself
- Guards editing a boot line and the GRUB shell. Without it anyone at the console adds `init=/bin/sh` to a boot line and gets a root shell with the TPM-unlocked disks ([ADR 0045](../../../docs/adr/0045-full-disk-encryption-with-tpm2-and-secure-boot.md))

## Runs on

- proxmox (`playbooks/deploy-pve-grub.yml`), not part of `site.yml`

## How it works

1. Stops unless `grub_password_hash` (vault) is a `grub-mkpasswd-pbkdf2` hash. The plain password is never in the repo or on a node
2. Writes `/etc/grub.d/01_users` (mode `0700`): `set superusers` and `password_pbkdf2`
3. Adds `--unrestricted` to the `CLASS` line of `/etc/grub.d/10_linux`, so every Linux entry boots without the password
4. Stops again if `10_linux` has no `--unrestricted` (the line changed upstream), before `update-grub` could write a menu that waits for a password
5. `update-grub` runs when something changed. `grub.cfg` turns root-only with a password in it

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pve_grub_user` | `root` | GRUB superuser name |
| `pve_grub_password_hash` | `grub_password_hash \| default('')` | PBKDF2 hash from grub-mkpasswd-pbkdf2 (grub_password_hash in the vault), never the plain password |
| `pve_grub_users_file` | `/etc/grub.d/01_users` | The grub.d script that sets the superuser |
| `pve_grub_linux_script` | `/etc/grub.d/10_linux` | The grub.d script that writes the Linux entries |
<!-- settings:end -->

## Notes

- `10_linux` is a dpkg config file. A grub update that brings a new one drops the `--unrestricted` and asks about the file. Keep ours, or run the role again before the next reboot (step 4 stops it if the line is missing)
- Changing GRUB's config doesn't change PCR 7, the TPM unlock keeps working
- Make the hash on any machine: `grub-mkpasswd-pbkdf2 --iteration-count 100000`, then paste the `grub.pbkdf2.sha512…` line into the vault

## Related

- [ADR 0045: full-disk encryption with TPM2 and Secure Boot](../../../docs/adr/0045-full-disk-encryption-with-tpm2-and-secure-boot.md)
