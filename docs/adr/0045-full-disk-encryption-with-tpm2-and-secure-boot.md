# 45. Full-disk encryption with TPM2 and Secure Boot

Status: Accepted

## Context

- A stolen pve box holds everything: the PBS datastore with database dumps and SSO secrets, the pool, the SSH host keys
- pve-3 is rebuilt on a new box, so this is the moment to install it encrypted
- The nodes run unattended and come back after a power cut, so nobody types a passphrase at boot
- pve-1 and pve-2 have a TPM 2.0 with Secure Boot off today. ctl-1 is a single-board computer without a TPM

- Alternatives:
  - No encryption (why not: one stolen box leaks every secret in the lab)
  - Only the data disks (why not: the root disk holds the keys, tokens and host keys)
  - A passphrase at every boot (why not: an unattended node after a power cut stays down)
  - ZFS native encryption (why not: covers one pool, not the root, the SSD or the pool disk)
  - The Proxmox ISO installer (why not: it has no LUKS option, so Proxmox goes on top of Debian)
- Why: LUKS under every disk, unlocked by the TPM and bound to the Secure Boot state, keeps the node unattended

## Decision

The setup:
- pve-3 is installed as Debian 13 with LUKS on the NVMe (root and swap), the SATA SSD and the hard disks. Proxmox VE goes on top, by the official install-on-Debian path ([bootstrap](../bootstrap.md))
- Each LUKS volume gets a TPM2 key slot: `systemd-cryptenroll --tpm2-device=auto --tpm2-pcrs=7`. `crypttab` has `tpm2-device=auto` and the initramfs carries the unlock
- PCR 7 is the Secure Boot state, so the disks only unlock while Secure Boot is on with my keys. A kernel or bootloader update doesn't change it
- Secure Boot is on and the BIOS has a password, or anyone could switch it off and boot a stick
- Every volume keeps its passphrase slot. The passphrase and the LUKS header backups go into secure storage, never git
- The bay disks are LUKS too, unlocked the same way before ZFS imports `bay` ([0044](0044-second-backup-copy-on-a-mirrored-usb-bay.md))

Later, as their own project: pve-1, pve-2 and ctl-1.

- Enforced by: nothing in the repo, the setup is by hand. The runbook is in `docs/bootstrap.md` and `docs/new-hardware.md`

## Consequences

- Easier: a stolen or resold disk is unreadable
- Easier: the node still boots by itself after a power cut

- Harder: a changed Secure Boot state or a BIOS reset breaks the TPM unlock, and the passphrase has to be typed once
- Harder: the install is by hand, with more steps than the Proxmox ISO
- Harder: a lost passphrase together with a dead TPM means lost data

- Accepted: someone who steals the whole box and attacks the TPM with lab equipment gets in
- Accepted: a running machine holds its keys in RAM, the disks are decrypted while it is up
- Accepted: ctl-1 has no TPM, so it stays unencrypted until I pick another way

- Related: [0011](0011-proxmox-as-hypervisor.md) (Proxmox), [0016](0016-ansible-vault-for-secrets.md) (secrets), [0043](0043-pool-on-one-disk-pbs-on-the-pool-disk.md) (pool disk), [0044](0044-second-backup-copy-on-a-mirrored-usb-bay.md) (bay)
