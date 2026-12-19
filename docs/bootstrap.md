# Bootstrap

The whole lab from bare hardware, in order. Each step needs the one before it. Steps done by hand are marked **(hand)**, everything else is in the repo. `<...>` is a value from `network.yml`, `private.yml` or the vault.

- With backups: the apps come back with their data (step 7), SSO included, since Authentik's database holds every OIDC client
- Without backups: the same steps, the apps start empty and OIDC is set up per app by hand ([ADR 0014](adr/0014-authentik-as-idp.md))

## 0. Controller (ctl-0)

- Tools for `just setup` and `just check`: git, just, python3 with pre-commit, ansible, opentofu, nix with flakes on. pre-commit fetches the linters itself (ansible-lint, shellcheck, gitleaks, likec4 on node). podman for `just quadlet`, d2 for `just diagrams`
- The admin SSH key (`~/.ssh/id_ed25519`, `admin_ssh_pubkey_file`) comes from the secure storage, with the vault password

Two folders outside the repo hold what git must not:

```
<secure storage>/homelab/        encrypted, synced offsite, Syncthing never touches it
  .vault_pass, terraform.tfvars, terraform.tfstate
  sync-copy/                     daily one-way copy of ~/homelab-sync
~/homelab-sync/                  Syncthing with ctl-1, both ways
  apps/                          private_dir: the app config overlays
  aide/                          the accepted AIDE hashes
  vars/                          vault.yml (encrypted) and private.yml
  tofu/                          gpg copies of the tofu state and tfvars, for ctl-1 (ADR 0061)
```

Both are symlinked into the clone ([ADR 0016](adr/0016-ansible-vault-for-secrets.md), [ADR 0039](adr/0039-syncthing-between-ctl-0-and-ctl-1.md)):

```bash
git clone https://github.com/yaml-0x74696d/homelab.git ~/homelab && cd ~/homelab
P=<secure storage>/homelab
ln -s $P/.vault_pass     ansible/.vault_pass
ln -s $P/terraform.tfvars tofu/terraform.tfvars
ln -s $P/terraform.tfstate tofu/terraform.tfstate   # only with an existing lab

# overlays, hashes, vars: from the offsite copy on a new controller, empty on a new lab
mkdir -p ~/homelab-sync
cp -a $P/sync-copy/. ~/homelab-sync/ 2>/dev/null || mkdir -p ~/homelab-sync/{apps,aide,vars,tofu}
ln -s ~/homelab-sync/aide ansible/aide
ln -s ~/homelab-sync/vars/vault.yml   ansible/group_vars/all/vault.yml     # new lab: ansible-vault create it
ln -s ~/homelab-sync/vars/private.yml ansible/group_vars/all/private/private.yml   # new lab: from private.yml.example

just setup    # pre-commit hooks, ansible collections
just check    # must pass before anything is deployed
ssh-add <admin key>
```

- `private.yml` sets `private_dir: ~/homelab-sync`, `podman_app` reads the overlays from `<private_dir>/apps`
- `ansible/aide` stays a symlink: `aide-accept.yml` and `nixos/aide-accept.sh edge` write the new hashes there, Syncthing carries them to ctl-1
- Check the links: `ls -la ansible/aide ansible/.vault_pass ansible/group_vars/all/vault.yml ansible/group_vars/all/private/private.yml tofu/terraform.tf*`, each one points into one of the two folders. `tofu/` in `~/homelab-sync` is for `just tofu` ([jumpbox.md](jumpbox.md))
- If ctl-1 still runs, Syncthing fills `~/homelab-sync` from there too, the offsite copy is for when both are gone

Syncthing and the offsite copy, **(hand)** once ctl-1 exists (step 5), all steps in [roles/ctl_base/README.md](../ansible/roles/ctl_base/README.md#syncthing-with-ctl-0):
- Syncthing from the distro as a user service, LAN only (discovery, relays, NAT off), paired with ctl-1, folders `homelab-aide` → `~/homelab-sync/aide` (simple versioning) and `homelab-private` → `~/homelab-sync/apps`, both with "Ignore Permissions"
- `.stignore` with `.git` in `~/homelab-sync/apps`
- The copy timer: `roles/ctl_base/files/ctl-0/homelab-sync-copy.{service,timer}` into `~/.config/systemd/user/`, `~/.config/homelab-sync-copy.env` with `SYNC_COPY_DEST=<secure storage>/homelab/sync-copy`, `systemctl --user enable --now homelab-sync-copy.timer`

## 1. Proxmox nodes

**(hand)** Install each node encrypted, Debian first and Proxmox on top, on its IP from `network.yml` ([below](#pve-3-debian-with-luks-proxmox-on-top), [ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md)). Then:

```bash
# pve-1
pvecm create homelab
# pve-2, pve-3: root@pam has 2FA, so the join goes over ssh. First the new node's root key (ssh-keygen -N '')
# into the cluster's keys on pve-1: echo '<public key>' >> /etc/pve/priv/authorized_keys
pvecm add <pve1_ip> --use_ssh

# any node: the token for OpenTofu, its secret goes into terraform.tfvars
pveum user token add root@pam terraform --privsep 0
pvesm set local --content iso,vztmpl,backup,snippets,import --shared 0   # local is each node's own folder, never shared
```

- The token has to be exempt from 2FA, more in [tofu/README.md](../tofu/README.md), step 1

From ctl-0, keys first, then the disks on pve-3 (the storage CT bind-mounts them). The pool disk's UUID goes into `private.yml` as `storage_pool_uuid` (`blkid` on the mapped device, see below), the ZFS mirror has to exist with its datasets mounted (`bay/timemachine` and `bay/backups` below `storage_bay_host`, `bay/data` at `storage_bay_data_host`). The play also installs `virtiofsd` and makes the export folders pod-3 needs:

```bash
cd ~/homelab/ansible
ssh-copy-id root@<pve1_ip>   # one node is enough, root's authorized_keys is cluster-wide
ansible-playbook playbooks/push-keys.yml -l proxmox
ansible-playbook playbooks/deploy-storage.yml -l pve-3
```

PBS on pve-3 as a host package ([ADR 0013](adr/0013-pbs-file-level-backups.md)), datastore 1 on the SATA SSD, datastore 2 on the bay mirror ([ADR 0044](adr/0044-pool-on-one-disk-pbs-on-the-ssd.md), [ADR 0045](adr/0045-second-backup-copy-on-a-mirrored-usb-bay.md)). The paths are `pbs_datastore_path` and `pbs_bay_datastore_path` from `storage.yml`:

```bash
apt install proxmox-backup-server
# the install adds pbs-enterprise.sources enabled, apt update then fails with 401
E=/etc/apt/sources.list.d/pbs-enterprise.sources
grep -q '^Enabled:' $E && sed -i 's/^Enabled: .*/Enabled: false/' $E || echo 'Enabled: false' >> $E
install -d -o backup -g backup <pbs_datastore_path> <pbs_bay_datastore_path>   # the mount roots belong to root or the CT
# verify-new: a snapshot is verified right after its upload, so the copy to datastore 2 doesn't wait for the weekly job
proxmox-backup-manager datastore create homelab <pbs_datastore_path> --verify-new true --notification-mode notification-system
proxmox-backup-manager datastore create homelab-bay <pbs_bay_datastore_path> --gc-schedule daily --notification-mode notification-system
proxmox-backup-manager user create backup@pbs
proxmox-backup-manager user generate-token backup@pbs client   # secret into the vault as pbs_token_secret
proxmox-backup-manager cert info | grep -i fingerprint     # into the vault as pbs_fingerprint
# user and token both: a token only gets what its user has too
proxmox-backup-manager acl update /datastore/homelab DatastoreBackup --auth-id backup@pbs
proxmox-backup-manager acl update /datastore/homelab DatastoreBackup --auth-id 'backup@pbs!client'
# weekly verify of datastore 1 (new snapshots are verified on upload, this re-checks old ones), then the copy to datastore 2
proxmox-backup-manager verify-job create homelab-verify --store homelab --schedule 'sat 03:00' --ignore-verified true --outdated-after 30
proxmox-backup-manager sync-job create homelab-to-bay --store homelab-bay --remote-store homelab \
  --schedule '23:30' --verified-only true --remove-vanished true
```

- The token `backup@pbs!client` is the one every pod VM and the storage CT use, so any host with `/etc/pbs.env` can restore any group, the pool shares too ([ADR 0044](adr/0044-pool-on-one-disk-pbs-on-the-ssd.md))
- **(hand)** In the PBS UI: retention of datastore 1 (keep 7 daily / 4 weekly / 3 monthly) and daily garbage collection
- **(hand)** The heartbeats to Gatus from PBS' notifications: a webhook target per message, and a matcher that picks the message. A good sync pushes `gatus_sync_heartbeat`, a good verify pushes `gatus_verify_heartbeat`, a failed verify pushes the same endpoint with `success=false`. A missing push alerts too, like the backup heartbeats. Run `--help` on each command first, the flags differ between PBS versions. The webhook header and secret values are base64 in the API. The token is read without echo, so it isn't in the history. It is on the command line of the webhook commands for a moment, `ps` on that box shows it:

```bash
read -rsp 'gatus push token: ' T; echo
B=$(printf %s "$T" | base64 -w0); H=$(printf 'Bearer {{ secrets.token }}' | base64 -w0)
G='<gatus_push_url>/api/v1/endpoints/<gatus_push_group>'
hook() { proxmox-backup-manager notification endpoint webhook create "$1" --method post --url "$2" \
  --header "name=Authorization,value=$H" --secret "name=token,value=$B"; }
hook gatus-sync        "${G}_<gatus_sync_heartbeat>/external?success=true"
hook gatus-verify      "${G}_<gatus_verify_heartbeat>/external?success=true"
hook gatus-verify-fail "${G}_<gatus_verify_heartbeat>/external?success=false"
proxmox-backup-manager notification matcher create sync-ok --mode all \
  --match-severity info --match-field exact:type=sync --target gatus-sync
proxmox-backup-manager notification matcher create verify-ok --mode all \
  --match-severity info --match-field exact:type=verify --target gatus-verify
proxmox-backup-manager notification matcher create verify-failed --mode all \
  --match-severity error --match-field exact:type=verify --target gatus-verify-fail
unset T B H
```

- **(hand)** In the PVE UI: storage `pbs` pointing at datastore 1, used by the HAOS and build vzdump jobs

### pve-3: Debian with LUKS, Proxmox on top

The disks are encrypted and unlock through the TPM while Secure Boot is on ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md)). The PVE ISO has no LUKS option, so Debian 13 goes on first and Proxmox VE on top (the official "Install Proxmox VE on Debian 13" path). The passphrase and every LUKS header backup go into secure storage, never git. The order matters, it is the one that worked on the real install: dracut and the TPM key first (so every reboot after needs no screen), a static network before Proxmox, the Proxmox kernel before ZFS, and Secure Boot last, with every TPM key sealed again after it. Problems on the way are in [troubleshooting](troubleshooting.md#proxmox-nodes-install-and-boot).

**(hand)** Checks from a live USB before anything is installed. The live USB is only for these checks, not for the install (step 1):

```bash
free -g                                                        # 64 GB; memtest86+ one full pass from the USB menu
grep -m1 -o -w avx2 /proc/cpuinfo                              # must print avx2
/lib64/ld-linux-x86-64.so.2 --help | grep x86-64-v3            # must say "supported"
cat /sys/class/tpm/tpm0/tpm_version_major                      # 2, so the TPM is present and on
smartctl -a /dev/nvme0n1; smartctl -a /dev/sdX                 # nvme + sata ssd; the bay disks get a long test later
```

- BIOS: UEFI only, legacy option ROMs off, AHCI, VT-x and VT-d on, TPM on, power recovery "on" (the node is always on). Secure Boot and the BIOS password come at step 10, once everything boots
- pve-2 shows no TPM on its old BIOS: update the BIOS and turn the TPM on before its rebuild ([new-hardware](new-hardware.md#encrypt-pve-1--pve-2-one-at-a-time))

**(hand)** Install. On a swap, the new box is built next to the running old pve-3: only the NVMe and the SATA SSD are in it, it gets a temporary IP (`<temp ip>`) and doesn't join the cluster yet. The SSD is the new SATA SSD (the old one moves in at the cutover and becomes the pool disk). Steps 11 (pool and bay disks) and 13 (join) then happen at the cutover ([new-hardware](new-hardware.md#replace-pve-3-the-swap)). Disks are always named by `/dev/disk/by-id/...` with the serial checked (`lsblk -o NAME,SIZE,SERIAL`), the `sdX` names move, especially with the USB bay. The shell variables below hold the by-id paths, the serials stay out of this page:

```bash
N=/dev/disk/by-id/<nvme id>        # the NVMe
D=/dev/disk/by-id/<ssd id>         # the SATA SSD
```

1. Debian 13 from the **netinst** ISO, not the live one. The live image's installer copies the live system: no kernel or task questions, no SSH server, desktop leftovers (cups, avahi, wpasupplicant, sound), and no signed shim, so the firmware says "no bootable device" ([troubleshooting](troubleshooting.md#proxmox-nodes-install-and-boot)). Manual partitioning on the NVMe, nothing on the SATA SSD yet:
   - 1 GB EFI system partition, 1 GB ext4 `/boot`
   - one LUKS volume of about 66 GB, as the physical volume of the LVM group `pve`: root 56 GB and swap 8 GB. The rest of the NVMe stays free, it becomes the guest pool at step 8
   - hostname `pve-3`, software selection: only "SSH server" and "standard system utilities"
2. First boot, the checks that went wrong on the real install:
   - The mapper name in `/etc/crypttab` is the one to use for every `cryptsetup open` from now on. Another name makes the initramfs miss the unlock, the passphrase is asked twice ([troubleshooting](troubleshooting.md#proxmox-nodes-install-and-boot))
   - Root over SSH: Debian allows keys only. A temporary drop-in, the admin key copied (the `-i` matters, without it another key is offered), tested without a password, then the drop-in goes. `sshd_config` itself stays untouched:

     ```bash
     echo 'PermitRootLogin yes' > /etc/ssh/sshd_config.d/10-tmp.conf && systemctl reload ssh
     ssh-copy-id -i ~/.ssh/<admin key>.pub root@<temp ip>                  # from ctl-0
     ssh -o PasswordAuthentication=no -i ~/.ssh/<admin key> root@<temp ip> true
     rm /etc/ssh/sshd_config.d/10-tmp.conf && systemctl reload ssh
     ```

   - The clock. A used box can run its RTC on local time with no NTP, so it is an hour off: `apt install chrony util-linux-extra` (`hwclock` lives in the second one in Debian 13), wait for a sync, `chronyc makestep && hwclock --systohc`
   - The hostname and `/etc/hosts`: `hostnamectl set-hostname pve-3`, and the `127.0.1.1` line becomes `<pve3_ip or temp ip> pve-3.<domain> pve-3`. The installer's domain may be wrong. `pve-3` has to resolve to its LAN IP, not 127.0.1.1
   - SSH host keys, on a replaced node: the old `ssh_host_*` files back into `/etc/ssh`, `systemctl restart ssh`
3. The Proxmox apt sources and keyring, copied from a running node so the repo and major version are the same as on pve-1 (`pveversion -v` there). From ctl-0, `-3` sends it through the controller. `pve-enterprise.sources` stays as it is (commented out, answer N when dpkg asks later). The PBS install adds its own `pbs-enterprise.sources`, enabled ([section 1](#1-proxmox-nodes) turns it off):

   ```bash
   scp -3 'pve-1:/etc/apt/sources.list.d/*.sources' root@<temp ip>:/etc/apt/sources.list.d/
   scp -3 pve-1:/usr/share/keyrings/proxmox-archive-keyring.gpg root@<temp ip>:/usr/share/keyrings/
   ```

   On the new box the installer's `/etc/apt/sources.list` moves away (`mv /etc/apt/sources.list /root/`), then `apt update`. Long `apt` runs over SSH go into `tmux`
4. dracut builds the initramfs from here on. initramfs-tools doesn't hand `tpm2-device` to the root volume, dracut does it with systemd-cryptsetup:

   ```bash
   apt -s install dracut | grep -i '^Remv'                       # may remove initramfs-tools only, never proxmox-*
   apt install dracut systemd-cryptsetup tpm2-tools
   apt purge cryptsetup-initramfs                                 # asks "unlocked dm-crypt devices ... continue?": yes, dracut unlocks now
   printf 'add_dracutmodules+=" systemd crypt lvm tpm2-tss "\ninstall_optional_items+=" /etc/crypttab "\n' > /etc/dracut.conf.d/10-tpm2.conf
   ```

   `/etc/crypttab` for the NVMe root: `tpm2-device=auto` goes on every line, this one too (the key is enrolled at step 5, until then it asks for the passphrase):

   ```
   nvme0n1p3_crypt  UUID=<luks uuid>  none  luks,discard,tpm2-device=auto
   ```

   Check the image before every reboot from here on, it is built from the crypttab as it is at that moment. The `tss` user is missing in the initrd, those warnings are harmless:

   ```bash
   dracut --force --regenerate-all
   lsinitrd /boot/initrd.img-$(uname -r) | grep -c libtss2                              # more than 0: the TPM libraries are in the image
   lsinitrd -f etc/crypttab /boot/initrd.img-$(uname -r) | grep tpm2-device           # and the crypttab line
   ```

5. TPM2 for the root volume right away, so no reboot from here on needs a screen. The key is sealed to PCR 7 (the Secure Boot state), and it is sealed again after Secure Boot is switched on at step 10. The passphrase slot stays as the fallback:

   ```bash
   systemd-cryptenroll --tpm2-device=auto --tpm2-pcrs=7 ${N}-part3            # asks for the passphrase once
   dracut --force --regenerate-all
   reboot                                                                      # no passphrase prompt
   ```

6. The static network, **before** `proxmox-ve`. `proxmox-ve` brings ifupdown2 and its apparmor profile, and `dhclient` is denied its sockets on kernel 7.0.14-31: `networking.service` then waits without a limit, the node answers ping but has no SSH and no login. So no DHCP and no `inet6 auto` here. `/etc/network/interfaces`: the bridge `vmbr0` (`lan_bridge`) on the NIC, address `pve3_ip` (`<temp ip>` while the old box runs), gateway `gateway_ip`:

   ```bash
   apt install bridge-utils                     # plain Debian ifupdown can't make a bridge without it
   ip -br link                                  # the NIC name
   cat /etc/network/interfaces                  # vmbr0 static, bridge-ports <nic>, nothing on dhcp or auto inet6
   ifup --no-act -a                             # the file parses, before any reboot
   ```

7. Proxmox VE on top. The Proxmox kernel and the Secure Boot package first, then the Debian kernels go, then the rest:

   ```bash
   apt update && apt full-upgrade
   apt install proxmox-default-kernel proxmox-secure-boot-support         # signed shim, grub and Proxmox kernel
   apt-mark manual proxmox-secure-boot-support
   apt list --installed 'proxmox-kernel-*signed*' 2>/dev/null | grep -c signed          # at least 1
   k=$(ls /boot/vmlinuz-*-pve | sort -V | tail -1 | sed 's#.*/vmlinuz-##')              # the NEW kernel, not the running one
   lsinitrd /boot/initrd.img-$k | grep -c libtss2                                       # more than 0
   lsinitrd -f etc/crypttab /boot/initrd.img-$k | grep tpm2-device
   reboot
   ```

   On the Proxmox kernel, `proxmox-ve` in `tmux` (a dropped SSH session must not stop it). Proxmox swaps Debian's `firmware-*` for `pve-firmware` on the way, as expected:

   ```bash
   apt remove linux-image-amd64 'linux-image-6.12*' os-prober && update-grub
   tmux new -s pve
   apt install proxmox-ve postfix open-iscsi chrony                        # N when dpkg asks about pve-enterprise.sources
   reboot
   ```

   - **Pin check:** `dpkg -s proxmox-secure-boot-support` after every `apt full-upgrade`, before the reboot. An upgrade has removed the package once, and the node then failed to boot with Secure Boot on (0x1a)
   - Kernel 7.0.14-31 and newer also need the chronyd apparmor rules, or chrony doesn't start. `ansible-playbook playbooks/deploy-pve-apparmor.yml -l pve-3` once the node is in the inventory, [troubleshooting](troubleshooting.md#proxmox-nodes-install-and-boot) has the manual version
8. The guest pool and the SSD, each its own LUKS volume. ZFS is part of the Proxmox kernel, so this comes after step 7. The two volumes unlock later in the boot by systemd, not in the initrd, so a missing line in the initrd image is fine.

   The guest pool is a second LUKS partition on the NVMe, ZFS on the mapped device (`vm_zfs_pool`, in `storage.yml`; pve-1 and pve-2 keep their LVM-thin `local-lvm`, [ADR 0044](adr/0044-pool-on-one-disk-pbs-on-the-ssd.md)). `ashift=12`: 4K sectors, `acltype=posixacl` and `xattr=sa` for the CT subvolumes:

   ```bash
   sgdisk -n4:0:0 -t4:8309 "$N"                                 # the free space as partition 4 (8309 = Linux LUKS)
   partx -u "$N" && udevadm settle                              # partition 3 is in use, the kernel has to re-read the table
   cryptsetup luksFormat --type luks2 ${N}-part4
   cryptsetup open --allow-discards ${N}-part4 vmdata
   zpool create -o ashift=12 -o autotrim=on -O compression=lz4 -O xattr=sa -O acltype=posixacl -O mountpoint=/<vm_zfs_pool> <vm_zfs_pool> /dev/mapper/vmdata   # lxc disks are datasets and mount below it, vm disks are zvols
   ```

   The SATA SSD is LUKS with ext4, mounted at `/mnt/ssd`: PBS datastore 1 is `/mnt/ssd/pbs` (`pbs_datastore_path`), `/mnt/ssd/scratch` holds the temporary copy of a data move. ext4, not ZFS: PBS checksums its chunks and the weekly verify re-reads them. A used SSD is discarded first, that also trims the previous owner's data. `-m 1`: the default 5 % root reserve is wasted on a data disk:

   ```bash
   blkdiscard -f "$D"                                           # everything on it is gone, serial checked
   sgdisk -n1:0:0 -t1:8309 "$D"
   cryptsetup luksFormat --type luks2 ${D}-part1
   cryptsetup open --allow-discards ${D}-part1 ssd
   mkfs.ext4 -L ssd /dev/mapper/ssd && tune2fs -m 1 /dev/mapper/ssd
   mkdir /mnt/ssd && blkid -s UUID -o value /dev/mapper/ssd     # the ext4 UUID for fstab
   ```

   `/etc/crypttab` (`discard` passes the trim down) and `/etc/fstab`, then the TPM key of each volume, the same as step 5:

   ```
   vmdata  UUID=<luks uuid>  none  luks,discard,tpm2-device=auto
   ssd     UUID=<luks uuid>  none  luks,discard,tpm2-device=auto,nofail,x-systemd.device-timeout=30s
   ```

   ```
   UUID=<ext4 uuid>  /mnt/ssd  ext4  defaults,noatime,nofail,x-systemd.device-timeout=30s,x-systemd.before=proxmox-backup-proxy.service  0  2
   ```

   The SSD may be missing at boot, the node still comes up. PBS starts after the mount, and its datastore path only exists on the mounted SSD, so it can't write to the root disk instead

   ```bash
   systemctl daemon-reload && mount /mnt/ssd && mkdir /mnt/ssd/pbs /mnt/ssd/scratch
   for d in ${N}-part4 ${D}-part1; do systemd-cryptenroll --tpm2-device=auto --tpm2-pcrs=7 "$d"; done
   ```

   `fstrim.timer` is on by default and trims the SSD weekly
9. The pools are imported by name at boot and exported at shutdown (the guest pool now, the bay at its cutover, step 11). A pool left imported keeps its LUKS device busy, and the final LUKS close at shutdown then hangs for about 3.5 minutes. `deploy-pve-zfs.yml` sets this up from ctl-0 and also caps the ARC at `zfs_arc_max_gib` (8 GiB of the 64 GB), the guests need the rest. It needs `deploy-pve-thinpool.yml` before it (the textfile dir), and that needs node_exporter on the node (`apt install prometheus-node-exporter`, the listen address in `/etc/default/prometheus-node-exporter` as on pve-1). Until they can run (a swap box on `<temp ip>`), by hand, the same values:

   ```bash
   systemctl enable zfs-import@<vm_zfs_pool>.service
   zpool set cachefile=none <vm_zfs_pool>
   mkdir -p /etc/systemd/system/zfs-import@<vm_zfs_pool>.service.d
   printf '[Unit]\nBefore=pve-guests.service\nConflicts=shutdown.target\nBefore=shutdown.target\n[Service]\nExecStop=/usr/sbin/zpool export <vm_zfs_pool>\n' > /etc/systemd/system/zfs-import@<vm_zfs_pool>.service.d/export.conf
   systemctl daemon-reload
   echo "options zfs zfs_arc_max=$((8 * 1024**3))" > /etc/modprobe.d/zfs.conf
   echo $((8 * 1024**3)) > /sys/module/zfs/parameters/zfs_arc_max
   ```

   The unit has to be active for `ExecStop` to run: export once by hand, then start it. A reboot takes about 40 s after that:

   ```bash
   zpool export <vm_zfs_pool> && systemctl start zfs-import@<vm_zfs_pool>.service
   zpool list                                                  # imported again, by the unit
   systemctl is-enabled zfs-import-scan                        # should not say enabled, else it races with zfs-import@
   ```

   The storage entry is made once the node is in the cluster (step 13), `storage.cfg` is cluster-wide and replaces the node's own on the join. On a swap, the temporary copy goes into `/mnt/ssd/scratch`, see [new-hardware](new-hardware.md#replace-pve-3-the-swap)
10. Secure Boot and the BIOS password. In the BIOS: Secure Boot on (standard keys) and the BIOS password. The TPM keys were sealed to the old state, so this boot asks for the passphrase, once, at the console. Then check, and seal every TPM slot again (the volumes that are unlocked now: root, `vmdata`, `ssd`):

    ```bash
    mokutil --sb-state                           # SecureBoot enabled
    dpkg -s proxmox-secure-boot-support | grep -i '^Status'
    for d in ${N}-part3 ${N}-part4 ${D}-part1; do
      systemd-cryptenroll --wipe-slot=tpm2 --tpm2-device=auto --tpm2-pcrs=7 "$d"
    done
    dracut --force --regenerate-all
    lsinitrd /boot/initrd.img-$(uname -r) | grep -c libtss2
    reboot                                       # no passphrase prompt
    ```

    The header backups go to `/run` (RAM) with generic names, off the box into secure storage, then they are shredded. Take them now, after the slots are final, and again whenever a slot changes:

    ```bash
    cryptsetup luksHeaderBackup ${N}-part3 --header-backup-file /run/root.img
    cryptsetup luksHeaderBackup ${N}-part4 --header-backup-file /run/vmdata.img
    cryptsetup luksHeaderBackup ${D}-part1 --header-backup-file /run/ssd.img
    scp /run/root.img /run/vmdata.img /run/ssd.img <secure storage>: && shred -u /run/root.img /run/vmdata.img /run/ssd.img
    ```

    `quiet` goes out of `GRUB_CMDLINE_LINUX_DEFAULT` in `/etc/default/grub` for good (`update-grub`), so a hang shows where it stops
11. The pool disk (a SATA SSD) and the bay disks (at the cutover on a swap, [new-hardware](new-hardware.md#replace-pve-3-the-swap)): one LUKS volume each, `crypttab` line with `tpm2-device=auto` and `nofail` (a missing disk doesn't stop the boot), the timeout caps the wait, then `systemd-cryptenroll` and the header backups as in step 10:

    ```
    pool   UUID=<luks uuid>  none  luks,discard,tpm2-device=auto,nofail,x-systemd.device-timeout=30s
    bay-a  UUID=<luks uuid>  none  luks,tpm2-device=auto,nofail,x-systemd.device-timeout=30s
    bay-b  UUID=<luks uuid>  none  luks,tpm2-device=auto,nofail,x-systemd.device-timeout=30s
    ```

    ```bash
    P=/dev/disk/by-id/<pool disk id>-part1                     # blkdiscard -f on the whole disk first, it is an SSD
    cryptsetup luksFormat --type luks2 "$P" && cryptsetup open --allow-discards "$P" pool
    mkfs.ext4 -L pool /dev/mapper/pool && blkid -s UUID -o value /dev/mapper/pool     # = storage_pool_uuid
    ```

    The bay mirror comes last, after Proxmox is installed (step 7): ZFS is part of the Proxmox kernel, not of Debian. `ashift=12`: 4K sectors, `autoexpand=on`: the mirror grows when both disks are replaced by bigger ones:

    ```bash
    cryptsetup open /dev/disk/by-id/<bay disk 1 id>-part1 bay-a && cryptsetup open /dev/disk/by-id/<bay disk 2 id>-part1 bay-b
    zpool create -o ashift=12 -o autoexpand=on -O compression=lz4 -O mountpoint=none bay mirror /dev/mapper/bay-a /dev/mapper/bay-b
    zfs create -o mountpoint=<storage_bay_host>/timemachine bay/timemachine
    zfs create -o mountpoint=<storage_bay_host>/backups bay/backups
    zfs create -o mountpoint=<pbs_bay_datastore_path> bay/pbs
    zfs create -o mountpoint=<storage_bay_data_host> -o xattr=sa bay/data     # the virtiofs export for pod-3, roles/pve_virtiofs makes it too when it is missing
    ```

    The bay gets the same import and export as the guest pool at step 9 (it is in `pve_zfs_export_pools` on pve-3): run `deploy-pve-zfs.yml -l pve-3` now, then `zpool export bay && systemctl start zfs-import@bay.service`. The unit and the drop-in are for `bay`, `cachefile=none` goes on it too

12. The GRUB password, from ctl-0 (the hash is `grub_password_hash` in the vault, the password in Vaultwarden): `ansible-playbook playbooks/deploy-pve-grub.yml -l pve-3 --check --diff`, then without `--check`. It doesn't change PCR 7. The node still boots alone, a boot line can't be edited without the password
13. Join the cluster. `root@pam` has 2FA, so the join goes over SSH. First the new node's root key into the cluster's keys, on pve-1:

    ```bash
    # new node: a key if there is none, and the pve-1 host key accepted
    test -f /root/.ssh/id_ed25519 || ssh-keygen -q -t ed25519 -N '' -f /root/.ssh/id_ed25519
    ssh-keyscan -H <pve1_ip> >> /root/.ssh/known_hosts
    cat /root/.ssh/id_ed25519.pub                # paste it on pve-1 below
    # pve-1
    echo '<public key>' >> /etc/pve/priv/authorized_keys
    # new node
    pvecm add <pve1_ip> --use_ssh
    ```

    Then the storage entries, once, on any node (the config is cluster-wide). The guest disks of pve-3 go on the ZFS pool, the LVM-thin entry is limited to the nodes that have it:

    ```bash
    pvesm add zfspool <vm_zfs_storage_id> --pool <vm_zfs_pool> --content images,rootdir --sparse 1 --nodes pve-3
    pvesm set local-lvm --nodes pve-1,pve-2
    pvesm status                                 # <vm_zfs_storage_id> active on pve-3, local-lvm on pve-1 and pve-2 only
    ```

- A changed Secure Boot state or a BIOS reset breaks the TPM unlock: type the passphrase once, then `systemd-cryptenroll --wipe-slot=tpm2 --tpm2-device=auto --tpm2-pcrs=7 <dev>` for every volume
- A shim, SBAT, dbx or firmware update changes PCR 7 too: reboot it while someone is there, and enroll again if it asks for the passphrase
- If the TPM refuses to unlock after a reboot, someone goes to the box and types the passphrase, there is no remote unlock

## 2. Guests (OpenTofu)

- LXC template and HAOS image: [tofu/README.md](../tofu/README.md), steps 3 and 3b
- Rocky 9 image for the NetBird VM: [tofu/README.md](../tofu/README.md#3d-rocky-image-pve-2-by-tofu), tofu downloads it on pve-2
- A fresh guest has no guest agent yet: `agent { enabled = false }` for the first apply, back to `true` after step 3 (pod VMs, the NetBird VM) and step 4 (edge), see step 5 there
- The storage CT's bind mounts and hookscript need `root@pam`, a token can't set them: a root ticket in the environment, 2FA stays on (step 1 there, [ADR 0057](adr/0057-root-api-calls-with-a-root-ticket.md)). That apply runs without a saved plan, a plan file clashes with `-var`. `deploy-storage.yml -l pve-3` first, it copies the hookscript
- A new node has no LXC template, tofu doesn't download it: `pveam download local <file name of lxc_template>` on the node before its CTs
- Applied guest by guest, the log LXC first, since every other host ships its logs there:

```bash
cd ~/homelab/tofu
tofu init
for t in 'proxmox_virtual_environment_container.log' \
         'proxmox_virtual_environment_container.iot' \
         'proxmox_virtual_environment_vm.pod["pod-1"]' \
         'proxmox_virtual_environment_vm.pod["pod-2"]' \
         'proxmox_virtual_environment_vm.pod["pod-3"]' \
         'proxmox_virtual_environment_vm.netbird' \
         'proxmox_virtual_environment_vm.edge' \
         'proxmox_virtual_environment_vm.haos'; do
  tofu plan -target="$t" -out=g.plan && tofu apply g.plan; rm -f g.plan
done
# the storage CT with the root ticket in the env, no saved plan (tofu/README.md)
tofu apply -target=proxmox_virtual_environment_container.storage -var pve_api_token=
```

- The squid LXC and the build VM come later, each with its own rollout: [roles/squid](../ansible/roles/squid/README.md#rollout), then [docs/jumpbox.md](jumpbox.md#working-on-build)
- `tofu apply` asks nothing with a saved plan, so read each plan as it goes by, or run the targets one at a time
- The plan file sits inside `tofu/` (`*.plan` is gitignored) and is removed after each target, because plans hold secrets in clear
- **(hand)** Router: a DHCP reservation for HAOS on `macs.haos` (HAOS has no cloud-init), and port forwards to the NetBird VM only: 443/tcp, 3478/udp

## 3. Firewall and base

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/push-keys.yml -l '!ctl-1'   # ctl-1 comes in step 5
ansible-playbook playbooks/deploy-pve-firewall.yml
ansible-playbook playbooks/deploy-login-notify.yml
ansible-playbook playbooks/deploy-pve-thinpool.yml
ansible-playbook playbooks/deploy-pve-fail2ban.yml
ansible-playbook playbooks/deploy-pve-apparmor.yml
ansible-playbook playbooks/deploy-pve-zfs.yml     # pve-3 only: arc cap and zpool metrics
ansible-playbook playbooks/vm-preparation.yml    # pod-N + netbird: vm_base, podman_base, ufw (firewalld on pod-3 and netbird), aide
ansible-playbook playbooks/base.yml -l '!ctl-1'  # cron, journald, rsyslog, chrony, lxc hardening
ansible-playbook playbooks/deploy-storage.yml -l storage
```

The first run to each host learns its SSH host key (`StrictHostKeyChecking=accept-new` in `ansible.cfg`), a later change fails the run. Semaphore keeps its own `known_hosts` on ctl-1 and learns the hosts again on its first runs. A rebuilt host needs the old key removed on both ([troubleshooting](troubleshooting.md#proxmox-opentofu-vms), "A renamed VM keeps its old hostname").

## 4. The NetBird VM (Rocky) and edge (NixOS)

The NetBird VM runs Rocky Linux 9 on pve-2 ([ADR 0051](adr/0051-netbird-vm-on-rocky-linux-9.md)). OpenTofu builds it from the Rocky 9 cloud image ([tofu/README.md](../tofu/README.md#3d-rocky-image-pve-2-by-tofu)), then Ansible does the rest. It comes up on `netbird_ip` with `macs.netbird`. A rebuild next to a running VM is the cutover in [roles/netbird_server](../ansible/roles/netbird_server/README.md#cutover).

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/vm-preparation.yml -l netbird   # vm_base, firewalld (443/tcp, 3478/udp), aide
ansible-playbook playbooks/base.yml -l netbird
ansible-playbook playbooks/deploy-netbird.yml              # podman, the netbird pod, nginx + certbot, crowdsec
ansible-playbook playbooks/deploy-pbs.yml -l netbird       # sqlite jobs for the store
```

- **(hand)** Vault: `vault_netbird_datastore_key`, `vault_netbird_relay_secret`, `vault_netbird_oidc_client_secret`, `vault_netbird_session_cookie_key` (placeholders in `vault.yml.example`)
- **(hand)** Authentik: the `netbird` provider and application, redirect URIs in the role README
- **(hand)** Router: forward 443/tcp and 3478/udp to `.250`, nothing else

edge is installed once with nixos-anywhere, OpenTofu only made the empty Debian VM ([docs/nixos-layout.md](nixos-layout.md), [ADR 0050](adr/0050-nixos-for-edge.md), [ADR 0032](adr/0032-edge-vm-traefik-adguard-on-nixos.md)). `private.yml` is a symlink and nix copies links without their targets, so the system is built locally with `--override-input` first, then installed from the store paths. Otherwise it gets the example values, the example SSH keys included.

```bash
cd ~/homelab/nixos
H=edge
P=$(mktemp -d); cp "$(realpath ../ansible/group_vars/all/private/private.yml)" $P/   # private.yml alone, vault.yml sits next to the real one
SYS=$(nix build --no-link --print-out-paths --override-input private path:$P .#nixosConfigurations.$H.config.system.build.toplevel)
DISKO=$(nix build --no-link --print-out-paths --override-input private path:$P .#nixosConfigurations.$H.config.system.build.diskoScript)
ssh-add -L | cut -d' ' -f2 | grep -c -F -f - $SYS/etc/ssh/authorized_keys.d/root   # 1+, else the install locks you out. ctl-0: ssh-add the key first
# the secrets from the vault as one tree per host, in ram: /var/lib/secrets/<host>/..., /var/lib/secrets/aide/ntfy.env
S=$XDG_RUNTIME_DIR/nixos-secrets
(cd ../ansible && ansible-playbook playbooks/nixos-secrets.yml -e secrets_dir=$S)
nix run github:nix-community/nixos-anywhere -- --store-paths $DISKO $SYS --extra-files $S/$H --chown /var/lib/secrets 0:0 --target-host <admin_user>@<host ip>
rm -rf $S; ssh-keygen -R <host ip>
```

- `nixos-secrets.yml` takes the values from the vault (`cf_token`, `ntfy_url`, `ntfy_token`), the paths are the ones in [docs/nixos-layout.md](nixos-layout.md#deploy)
- NetBird itself is set up in step 7b, once Authentik is back
- Edge only holds `dns_ip` while `dns_ip_host` in `network.yml` says `edge`. On a fresh lab it does from the start

## 5. ctl-1 (Semaphore)

**(hand)** Flash a Debian trixie arm64 image: hostname `ctl-1`, user `admin_user` with the vault's `sudo_pass`, ssh on ([roles/ctl_base/README.md](../ansible/roles/ctl_base/README.md)). Then:

```bash
cd ~/homelab/ansible
ssh-copy-id <admin_user>@<dhcp ip>
ansible-playbook playbooks/ctl-preparation.yml -e ansible_host=<dhcp ip>
# reboot ctl-1, it comes back on ctl1_ip
ansible-playbook playbooks/base.yml -l ctl-1
ansible-playbook playbooks/deploy-app.yml -e app=semaphore
ansible-playbook playbooks/push-keys.yml   # semaphore's key onto every host (ADR 0031)
```

- Syncthing on ctl-1 comes with `ctl-preparation.yml` (tag `syncthing`), it pairs once `syncthing_ctl0_id` is in `private.yml`. Then ctl-0's half from step 0 (it accepts the folders, `homelab-vars` before anything else), and `ctl-preparation.yml -l ctl-1 -t syncthing,private-files` once more

Semaphore by hand, in its UI (its own database, no backup, [ADR 0031](adr/0031-semaphore-on-a-single-board-computer.md)):
- **(hand)** Key store: the vault password and an SSH key for Semaphore. Its public key into `semaphore_ssh_pubkey` in `private.yml` before the `push-keys.yml` run above
- **(hand)** The project, then the templates: `repo-pull`, `aide`, `aide-auto-accept`, `update`, `reboot` (no schedule), `app-versions`, `docs-publish`, `apps-converge`, and `aide-accept` with the survey var `aide_accept`
- **(hand)** The NetBird incident templates, no schedule ([runbook](netbird-egress-runbook.md)): `netbird-isolate` (survey `netbird_isolated`), `netbird-peer-block` (survey `peer_ip`, `blocked`, `cut_all`, all optional with no default: unused fields stay empty), `netbird-evidence-preflight`, `netbird-evidence` (survey `incident_id`, `incident_start`, `incident_end`). All four with the inventory's SSH key
- **(hand)** Schedules: `repo-pull` daily 11:45, `aide` daily 13:15, `aide-auto-accept` daily 17:00 (`aide_auto_accept_time`, after the check and clear of the Saturday update), `app-versions` daily 06:00, `apps-converge` daily 12:00 and `docs-publish` daily 12:30 (both after repo-pull, one at a time: ctl-1 has little memory), `update` Saturday 14:00 with `--limit 'all:!ctl-1'`. They live in the UI only
- **(hand)** A guest-role user and its API token for Gatus (`semaphore_gatus_token` in the vault), the template ids into `gatus_semaphore_templates` in `app_settings.yml`

## 6. Apps

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/site.yml --skip-tags pbs_timer
```

- `site.yml` holds the order: Authentik before the apps that log in through it (ingress and DNS are already up on edge), storage before the apps on pod-3 that mount its virtiofs shares, the PBS client last
- The PBS client comes without its timer, so no evening run pushes empty apps before step 7
- One app on its own: `deploy-app.yml -e app=<name>`, Authentik through `deploy-authentik.yml` (the same role plus its upgrade guards)
- Gitea without a backup has no admin yet, create it once (values from the vault, `gitea_admin_*`):
  `ssh -t pod-1 'cd / && sudo -u svc-gitea XDG_RUNTIME_DIR=/run/user/$(id -u svc-gitea) podman exec -u git gitea gitea admin user create --username <user> --email <email> --password <pw> --admin --must-change-password=false'`

## 7. Restore the data

Per app, after its deploy, so the user, subuid range, units and secrets exist: stop the units, restore from PBS, start ([docs/restore-rehearsal.md](restore-rehearsal.md) has the full walk-through).

- Authentik first: its database brings back every OIDC provider and the forward-auth outposts
- The pool disk's data except the media is in PBS as group `host/pool` (`paperless.pxar`, `homelab.pxar`, `photos.pxar`), pushed from the storage CT. The media and the bay (`timemachine`, `backups`, the `archive` and `iso` folders) aren't in PBS

On the target host:

```bash
pbc() { sudo bash -c 'export PATH=/usr/local/bin:$PATH; set -a; . /etc/pbs.env; set +a; exec proxmox-backup-client "$@"' pbc "$@"; }   # pod-3: the wrapper in /usr/local/bin
pbc snapshot list host/<host>                  # pick the newest <time>
R=/var/tmp/restore
pbc restore host/<host>/<time> dumps.pxar        ${R:?}/dumps
pbc restore host/<host>/<time> podman-apps.pxar  ${R:?}/podman-apps
cd /tmp                                        # sudo -u svc-<app> from the admin's home says "cannot chdir"
```

- `pbc` and `R` live in this shell only. A new shell or tmux window needs both again, `${R:?}` stops a command when `R` is empty instead of letting `rsync` or `install` do nothing (or the wrong thing)

Podman app with Postgres. `start <app>-db` alone isn't enough: a unit of the pod starts the whole pod (`podman pod start` starts every container), the app's server then migrates the empty database before the import. So the db comes up, the server stops, the database is made empty again from the maintenance db, then the import:

```bash
u="systemctl --user -M svc-<app>@"
sudo $u stop <app>-pod
sudo rsync -a --delete --exclude /<db dir> ${R:?}/podman-apps/<app>/ /srv/apps/<app>/   # <db dir>: postgres (immich), database (paperless, docmost, donetick)
sudo $u start <app>-db && sudo $u stop <app>                        # <app>: the server unit, the rest of the pod stays
sudo -u svc-<app> XDG_RUNTIME_DIR=/run/user/<uid> podman exec <app>-db \
  sh -c 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -c "drop database \"$POSTGRES_DB\" with (force)" -c "create database \"$POSTGRES_DB\""'
sudo -u svc-<app> XDG_RUNTIME_DIR=/run/user/<uid> podman exec -i <app>-db \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < ${R:?}/dumps/<app>.sql
sudo $u start <app>-pod
```

- The Postgres data dir is excluded from the backup, there is nothing to rsync for it, the deploy made it. Without the `--exclude`, `--delete` would remove it and the db container fails on its missing mount. The app folder in `podman-apps` may be empty (Immich)
- Immich: the dump goes through the `search_path` sed of [restore-rehearsal](restore-rehearsal.md#5-compose-app-immich) into `psql` instead of the `<`, Paperless needs none
- SQLite apps (Linkding, Memos, Jellyfin): stop, folder back, the dump in with the owner of the data dir, start. `--exclude` the dirs that aren't in the backup but must exist, the exclude also keeps `--delete` off them (Jellyfin: `--exclude /cache --exclude /config/transcodes`):

  ```bash
  sudo $u stop <app>
  sudo rsync -a --delete [--exclude ...] ${R:?}/podman-apps/<app>/ /srv/apps/<app>/
  d=<data dir of the db>; sudo install -m 0644 -o $(sudo stat -c %u $d) -g $(sudo stat -c %g $d) ${R:?}/dumps/<app>.db $d/<db file>
  sudo $u start <app>
  ```

- A unit that fails: `sudo journalctl --user-unit <app> -f` as root. `sudo -u svc-<app> journalctl --user` finds no files (the journal is in RAM, no per-user files). Podman's own errors (exit 125, a bad mount option) are in `sudo journalctl _UID=$(id -u svc-<app>)`
- A single-container app without a database only needs the stop, the `rsync` and a start of `<app>`
- Pool data: stop the apps that use it, then on the storage CT (it has `data/` read-only, so restore on the pve-3 host or mount it writable by hand for the restore) `pbc restore host/pool/<time> photos.pxar <data dir>/photos`, then `chown -R 2080:2080` and the modes of [Phase C2](new-hardware.md#phase-c2-pod-3s-data-virtiofs) (same `pbc` helper, `/etc/pbs.env` is there too)
- OpenCloud: its local state (idm with the users, `etc` with the secrets) is in pod-3's `podman-apps` snapshot, restored like any app (not on the first build after the swap: it wasn't in the backup yet, it starts fresh). The space data is `opencloud.pxar` of `host/pool` (Media's content isn't in it, only the folder). Restore it onto `data/opencloud` on the pve-3 host like the photos (`chown -R 102900:102900`), and the bay's Archive and ISO spaces come from nowhere (the bay is the second copy, not backed up). NATS, search and thumbnails aren't backed up: start OpenCloud once, the scan rebuilds them (test 11 in [virtiofs-tests](virtiofs-tests.md))
- **(hand)** HAOS: restore VM 210 from its vzdump in the PVE UI, then add the vzdump job again (Datacenter, Backup, first Saturday 15:00, [ADR 0030](adr/0030-haos-vm-on-pve-3.md)). HA's trusted proxies come back with it
- When every app is back, the backup timer: `ansible-playbook playbooks/deploy-pbs.yml --tags pbs_timer`

## 7b. NetBird

Once Authentik is back and before pod-2's agent is enrolled. Commands in `tofu/`, the agent from `ansible/` ([tofu/README.md](../tofu/README.md#6-netbird), [ADR 0040](adr/0040-netbird-policy-as-code.md)):

1. **(hand)** Open `https://nb.<domain>` and log in as the owner: through the Authentik connector once it exists in the server ([role README](../ansible/roles/netbird_server/README.md#6-the-idp-migration-embedded-idp)), or with the break-glass owner (`netbird_owner_email`)
2. **(hand)** The service user `tofu` and its PAT in `netbird_token` in `terraform.tfvars` ([netbird.md, the tofu token](netbird.md#administration))
3. **(hand)** Import the built-in policy: `tofu import netbird_policy.default <id>` (the id is in the dashboard URL of the `Default` policy). Target the import narrowly; if `data.netbird_peer.pod2` blocks it, use an `import {}` block in the stage 1 apply
4. Stage 1, targeted apply of the groups, policies, router, resources and setup keys (the `-target=` list is in `tofu/README.md`)
5. The `routing` setup key into the vault, then `deploy-netbird-agent.yml` ([netbird.md, re-enrolling pod-2](netbird.md#administration))
6. Stage 2, targeted apply of `netbird_nameserver_group.lab` and `netbird_dns_settings.this`
7. Enroll the devices with the `admin` and `household` keys ([netbird.md, onboarding](netbird.md#onboarding-a-device)), then add every peer id to `netbird_peers` in `private.yml` (pod-2 under `routing`) and run `tofu plan`, it must show no changes

## 8. AIDE baselines

The pod VMs, the NetBird VM and ctl-1 got their baseline in steps 3 and 5, before the apps. The PVE nodes, the LXCs and edge have none yet. Once the apps are in place:

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/aide.yml          # builds the missing baselines (pve nodes, lxcs)
ansible-playbook playbooks/aide-accept.yml   # pod vms + ctl-1: accept what the apps changed (netbird too)
../nixos/aide-accept.sh edge
```

- The hashes land in ctl-0's `ansible/aide`. Syncthing carries them to Semaphore's dir on ctl-1 and back, set it up first ([roles/ctl_base/README.md](../ansible/roles/ctl_base/README.md#syncthing-with-ctl-0)). Without it, Semaphore's first `aide` run finds no hash and reports every host as a mismatch

## 9. Verify

```bash
cd ~/homelab/ansible
ansible pod_vms:netbird_server -a 'apps ps'    # every container healthy
ansible pod_vms -b -a 'systemctl start pbs-backup.service'   # one backup now, then check the PBS UI
```

- Gatus: every check green
- One SSO login per app

## 10. pod-3 on Rocky Linux 10

pod-3 runs Rocky Linux 10 ([ADR 0047](adr/0047-pod-3-on-rocky-linux-10.md)), pod-1 and pod-2 stay Debian. The steps in 2 to 9 apply to it too, with these differences. There is no registration and no vendor account, so nothing in the vault is new.

On a pve-3 swap the Rocky rebuild is the same weekend as the swap: pod-3 is down from the cutover until step 7 is done, so everything under "Before" is ready first.

Before (hand steps and checks, all ready before the swap starts):
- `deploy-storage.yml -l pve-3` has run: `virtiofsd`, the export folders and their owners are on pve-3, and the tofu apply of pod-3 maps them (`virtiofs` devices need a cold start, `qm stop` and `qm start` after the apply)
- **(hand)** `rocky10_image_sha256` in `terraform.tfvars`, from the `.CHECKSUM` file next to the image on dl.rockylinux.org ([tofu/README.md](../tofu/README.md#3c-rocky-linux-10-image-by-tofu-on-pve-3)). Tofu downloads the image to pve-3 itself (on a swap, after the move: the new box has to exist)
- The PBS client needs nothing on the controller. There is no rpm, so `roles/pbs` builds a small Debian container with Proxmox's package on pod-3 itself (step 5). pod-3 needs to reach docker.io and download.proxmox.com for that
- Check the EPEL names: `dnf --enablerepo=epel info node-exporter` (`vm_base_packages` in `roles/vm_base/vars/RedHat.yml`: package `node-exporter`, unit `node_exporter`) and `dnf info catatonit`

Steps:
1. `tofu plan -target='proxmox_virtual_environment_vm.pod["pod-3"]'`, then apply the plan: one VM to add. The image is downloaded on the first apply and only counts when the disk is created. If the image has no guest agent, set `agent { enabled = false }` for this apply (see the guest agent note in [tofu/README.md](../tofu/README.md)). On a new pve-3 the plan also re-downloads the Debian image ("file does not exist in datastore, must be recreated", the state had the old box's file): harmless. The token is enough here, the virtiofs mappings need no root ticket. Then `qm stop 203` and `qm start 203`, virtiofs needs a cold start
2. `ssh-keygen -R <pod3_ip>` and `ssh-keygen -R pod-3` on ctl-0, and in Semaphore's `known_hosts` (`ssh -t ctl-1 ...`, sudo asks for a password, the command is in [troubleshooting](troubleshooting.md#proxmox-opentofu-vms))
3. `ansible-playbook playbooks/vm-preparation.yml -l pod-3`, twice. The second run must show `changed=0`. It enables CRB and EPEL (no registration), sets up firewalld, and fails if `getenforce` is not `Enforcing`
4. `base.yml`, `login-banner.yml` and `push-keys.yml` with `-l pod-3`
5. `deploy-pbs.yml -l pod-3`: installs podman, builds the client image and installs the wrapper `/usr/local/bin/proxmox-backup-client`. Then `systemctl stop pbs-backup.timer` on pod-3, so no empty snapshot is pushed before the restore
6. The apps as in 6 and 7 (`vm-preparation.yml` has mounted the virtiofs shares, the data move, the owners and OpenCloud's spaces are [Phase C2](new-hardware.md#phase-c2-pod-3s-data-virtiofs) steps 5 and 6): deploy, stop, restore from `host/pod-3` with the `pbc` helper (it runs the container, the restore target is mounted read-write), start. The svc uids come from `apps.yml`, so the numeric owners in the archive fit. Restored files land as `var_t`, the first start relabels them (`:Z`)
7. `systemctl start pbs-backup.service`, check the snapshot in the PBS UI, then `systemctl start pbs-backup.timer`. The timer is `Persistent=`, it catches up the missed run right after its start: expect a second snapshot a minute later
8. `aide.yml -l pod-3`, then `aide-accept.yml -l pod-3`

Checks:
- `getenforce` says Enforcing and `sudo ausearch -m AVC -ts boot` is empty. Run it after every step
- `sudo sshd -T | grep -E 'x11|permitroot|passwordauth'`: no, no, no
- `sudo firewall-cmd --list-rich-rules`: one rule per port and source, and `firewall-cmd --list-services` no `ssh`/`cockpit`
- `systemctl list-timers 'dnf-automatic*'`
- Immich takes an upload, Paperless picks up a file from the scans folder, Jellyfin scans a library (all on the virtiofs shares, `context=` on the mount, the tests are in [virtiofs-tests](virtiofs-tests.md))
- `sudo reboot`: every app is back without help (linger, quadlets, the virtiofs mounts)
- `update.yml -l pod-3 --check` first, then for real
