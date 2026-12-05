# 46. Full-disk encryption with TPM2 and Secure Boot

Status: Accepted

Touches: host:pve-3, group:proxmox, role:pve_grub

## Context

- A stolen pve box holds everything: the PBS datastore with database dumps and SSO secrets, the pool, the SSH host keys
- pve-3 is rebuilt on a new box, so this is the moment to install it encrypted
- The nodes run unattended and come back after a power cut, so nobody types a passphrase at boot
- pve-1 has a TPM 2.0 with Secure Boot off today. pve-2 is the same board but shows no TPM on its older BIOS, so its BIOS is updated and the TPM turned on before its rebuild. ctl-1 is a single-board computer without a TPM
- `/boot` and the EFI partition stay unencrypted, the firmware has to read them

- Alternatives:
  - No encryption (why not: one stolen box leaks every secret in the lab)
  - Only the data disks (why not: the root disk holds the keys, tokens and host keys)
  - A passphrase at every boot (why not: an unattended node after a power cut stays down)
  - ZFS native encryption (why not: covers one pool, not the root, the SSD or the pool disk)
  - The Proxmox ISO installer (why not: it has no LUKS option, so Proxmox goes on top of Debian)
  - PCR 7 only, no GRUB password (why not: anyone at the console adds `init=/bin/sh` to a boot line and gets a root shell on unlocked disks)
  - More PCRs (11 or 15) or a signed unified kernel image (why not: a bigger project, every kernel update would need a re-enroll or a signing setup. It can come later)
  - Live migration of the guests off pve-1 and pve-2 (why not: `cpu = host` ties a guest to its node's CPU, so a guest moves offline)
- Why: LUKS under every disk, unlocked by the TPM and bound to the Secure Boot state, plus a GRUB password, keeps the node unattended and closes the cheap ways in

## Decision

The setup:
- pve-3 is installed as Debian 13 with LUKS on the NVMe (root and swap, and a second volume with the guest pool), the SATA SSD and the hard disks. Proxmox VE goes on top, by the official install-on-Debian path ([bootstrap](../bootstrap.md))
- Each LUKS volume gets a TPM2 key slot: `systemd-cryptenroll --tpm2-device=auto --tpm2-pcrs=7`. Every `crypttab` line has `tpm2-device=auto`, the root line too
- The initramfs is built by dracut, because initramfs-tools doesn't use `tpm2-device` for the root volume. The install checks that the image carries the TPM support before the first enrollment
- Secure Boot is on, with `proxmox-secure-boot-support` installed so the Proxmox kernel boots signed. The keys are enrolled early, so reboots during the install need no screen, and PCR 7 changes with the Secure Boot state: every TPM slot is sealed again (`--wipe-slot=tpm2`) once Secure Boot is on. The package has to stay installed through upgrades (a check after every upgrade, before the reboot)
- The BIOS has a password, or anyone could switch Secure Boot off and boot a stick
- GRUB has a superuser (`roles/pve_grub`, `playbooks/deploy-pve-grub.yml`). The PBKDF2 hash is `grub_password_hash` in the vault, the password is in Vaultwarden. The Linux entries are `--unrestricted`, so the node still boots alone, the password only guards editing a boot line and the GRUB shell
- The install on the real box needed three more things: a static `vmbr0` before `proxmox-ve` (dhclient is denied by apparmor on the newer kernel and the boot hangs), local apparmor rules for chronyd (`roles/pve_apparmor`), and an export of the guest pool at shutdown (`roles/pve_zfs`), or the LUKS close hangs for minutes. See [troubleshooting](../troubleshooting.md#proxmox-nodes-install-and-boot) and the [runbook](../bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)
- Every volume keeps its passphrase slot. The passphrase and the LUKS header backups go into secure storage, never git
- The bay disks are LUKS too, unlocked the same way before ZFS imports `bay` ([0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md))

What it protects against:
- A removed or resold disk: unreadable without the TPM of this box
- A box that boots something else (a stick, Secure Boot off): the TPM refuses, PCR 7 differs
- A boot line edited at the console: GRUB asks for the password

What it does not protect against:
- A modified initramfs on the unencrypted `/boot`. PCR 7 doesn't measure it, and a changed initramfs can read the key the TPM hands out at boot
- A planted look-alike LUKS volume that asks for the passphrase on the console, if I type it in

pve-1 and pve-2 follow once pve-3 runs encrypted, one node at a time ([new-hardware](../new-hardware.md#encrypt-pve-1--pve-2-one-at-a-time)):
- pve-1: edge and pod-1 move to pve-3 by offline migration (shut down, copy, start; no live migration because `cpu = host`), CT 302 moves to pve-2, which has the same WiFi card, and IoT keeps running there
- pve-2: CT 302 goes back to pve-1 first, then netbird and pod-2 move to pve-3. Everything goes back after the rebuild
- The node is rebuilt like pve-3, with the same name and IP, and rejoins the cluster
- Semaphore is paused for the whole window, because the cluster has two nodes and an update or reboot on one of them stops it
- One LUKS passphrase per node, in Vaultwarden. The LUKS header backups are copied off the box and deleted from it
- ctl-1 is still open


- Enforced by: `argument_specs` and the hash check in `roles/pve_grub`. The rest of the setup is by hand, the runbook is in `docs/bootstrap.md` and `docs/new-hardware.md`

## Consequences

- Easier: a stolen or resold disk is unreadable
- Easier: the node still boots by itself after a power cut

- Harder: a changed Secure Boot state or a BIOS reset breaks the TPM unlock, and the passphrase has to be typed once
- Harder: PCR 7 also changes with a shim, SBAT, dbx or firmware update. Those reboots are supervised, and the TPM key is enrolled again after them
- Harder: the install is by hand, with more steps than the Proxmox ISO
- Harder: `/etc/grub.d/10_linux` is a dpkg config file, a grub update can drop `--unrestricted`. The role stops before it writes a menu that waits for a password
- Harder: a lost passphrase together with a dead TPM means lost data

- Accepted: an initramfs swap on `/boot` and a look-alike LUKS volume, see the list above
- Accepted: when the TPM refuses to unlock a node, I walk to the box and type the passphrase. There is no remote unlock
- Accepted: a running machine holds its keys in RAM, the disks are decrypted while it is up
- Accepted: the GRUB hash is in `grub.cfg`, which is root-only once it has a password
- Accepted: ctl-1 has no TPM, so it stays unencrypted until I pick another way
- Accepted: every VM of pve-1 and pve-2 is down while it migrates, twice
- Accepted: IoT is down for the minutes CT 302 takes to move, twice
- Accepted: LAN DNS is down about 5 minutes while edge migrates, SSO while pod-1 migrates, the VPN while pod-2 and the NetBird VM migrate, and monitoring (Gatus, Prometheus, Grafana) while pod-2 is parked
- Accepted: a TPM that refuses to unlock means a walk to the box, there is no remote recovery
- Accepted: with one node out the cluster has two, one more loss stops it

- Related: [0011](0011-proxmox-as-hypervisor.md) (Proxmox), [0016](0016-ansible-vault-for-secrets.md) (secrets), [0044](0044-pool-on-one-disk-pbs-on-the-ssd.md) (pool disk), [0045](0045-second-backup-copy-on-a-mirrored-usb-bay.md) (bay)
