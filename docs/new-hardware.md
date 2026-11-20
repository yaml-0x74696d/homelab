# Fitting the lab to new hardware

Where the hardware is written down, and what to change when a node is replaced, added or removed. The steps it points to are in [bootstrap.md](bootstrap.md).

## Where the hardware lives

| What | Where |
|---|---|
| Node names and IPs | `inventory.yml` (`proxmox`), `group_vars/all/network.yml` (`pveN_ip`) |
| Which guest runs on which node | `guest_nodes` in `network.yml`, read by OpenTofu |
| Guest size: cores, RAM, balloon floor, disk | `vms` and `lxcs` in `tofu/locals.tf` |
| CPU type | `cpu { type = "host" }` in `tofu/vms.tf`: a guest needs the CPU level of the node it runs on ([ADR 0025](adr/0025-debian-guests-until-x86-64-v3.md)) |
| NIC MACs (they pin the DHCP leases) | `macs` in `private.yml` |
| Pool disk | `storage_pool_uuid` in `private.yml`, `roles/pool` |
| Bay mirror | ZFS pool `bay` on LUKS, by hand ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)), paths `storage_bay_host` and `pbs_bay_datastore_path` |
| PBS datastores | `pbs_datastore_path` on the pool disk, `pbs_bay_datastore_path` on the bay ([bootstrap step 1](bootstrap.md#1-proxmox-nodes)) |
| Thin pool Authentik's deploy watches | `authentik_pool_node` / `authentik_pool_lv` in `playbooks/deploy-authentik.yml` |
| IoT WiFi card | the node in `guest_nodes.iot`, passed into the IoT LXC ([ADR 0029](adr/0029-wifi-card-in-the-gateway.md)) |
| ctl-1 (ARM, outside the cluster) | `podman_hosts`, no PBS client, static network config on the host itself |

## Before any change

- A fresh PBS run on every pod VM: `ansible pod_vms -b -a 'systemctl start pbs-backup.service'`
- Check the RAM: the guests of a node have to fit its RAM at their balloon floor, with room for the host

## Replace a node (same name)

The new box takes over the old node's name, IP and guests.

1. Install Proxmox, give it the old name and IP, join the cluster ([bootstrap step 1](bootstrap.md#1-proxmox-nodes)). Remove the old node from the cluster first, on a remaining node: `pvecm delnode <name>`, then its leftover dir `rm -r /etc/pve/nodes/<name>`, or the new node finds the old one's guests and certs there
2. After the join: `pvecm updatecerts` on the new node. Remove the old host key on the controller (`ssh-keygen -R <ip>`) and in Semaphore's `known_hosts` ([troubleshooting](troubleshooting.md#proxmox-opentofu-vms), "A renamed VM keeps its old hostname")
3. If the CPU level differs (x86-64-v2 vs v3), every guest that will run on it has to match: `cpu = host` passes the node's CPU straight through
4. Storage that lived on the old box (the pool disk, the bay, the PBS datastores on pve-3): the new UUID into `storage_pool_uuid`, the datastores again
5. Its guests: `tofu apply -target=...` per guest ([bootstrap step 2](bootstrap.md#2-guests-opentofu)), then base, apps and data restore (steps 3 to 7). The MACs in `private.yml` stay, so the DHCP leases do too
6. AIDE baselines for the node and its guests (step 8)

## Add a node

1. `pveN_ip` in `network.yml`, the host in `inventory.yml` (`proxmox`), Proxmox installed and joined
2. PVE firewall, login-notify, thin pool metrics and fail2ban: `deploy-pve-firewall.yml`, `deploy-login-notify.yml`, `deploy-pve-thinpool.yml`, `deploy-pve-fail2ban.yml` (all run on their own, not from `site.yml`)
3. Monitoring: a Homepage tile in `apps/homepage/services.yaml.j2` (Servers) and a `pve-hosts` target in `apps/prometheus/config/prometheus.yml.j2`, both by hand. Gatus picks it up from the inventory on its next deploy (`just deploy-app gatus`)
4. AIDE baseline: `ansible-playbook playbooks/aide.yml -l pve-N`, then move guests onto it, see below
5. A fourth node changes the quorum math: with 4 nodes, losing 2 stops the cluster. Use an odd count or a QDevice

## Move a guest to another node

1. Migrate it in Proxmox first: `qm migrate <vmid> <node>` (VM, offline unless shared storage), `pct migrate <vmid> <node> --restart` (LXC)
2. Set its node in `guest_nodes`
3. `tofu plan -target=...` for that guest has to show no replace. The VMs have `prevent_destroy`, so a plan that wants to recreate one stops, fix the state, don't remove the guard. The LXCs don't: never apply a plan that replaces one ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md))
4. Moving the IoT LXC means moving the WiFi card with it: `iot_node` follows `guest_nodes.iot`, `iot_wifi_nic` if the card's name differs there

## Remove a node

1. Move its guests away (above), or retire them
2. Shut it down, `pvecm delnode <name>` on a remaining node
3. Remove it from `inventory.yml`, `network.yml` (`pveN_ip`), `infra_routes` in `apps.yml` (its UI route), and the Homepage node tile in `apps/homepage/services.yaml.j2` (Servers)
4. Gatus follows the inventory. Prometheus lists the nodes by hand (`pve-hosts` in `apps/prometheus/config/prometheus.yml.j2`). Edit, then `just deploy-app prometheus`, `just deploy-app gatus` and `just deploy-app homepage`

## Resize a guest

- RAM, balloon, cores: `tofu/locals.tf`, then a targeted apply. A RAM change needs a cold stop and start of the guest
- Disk: grow only. `disk` in `tofu/locals.tf`, a targeted apply, then grow the partition and file system inside ([troubleshooting](troubleshooting.md#podman-apps))
- The README's VM table lists the sizes, keep it in step

## Replace pve-3 (the swap)

pve-3 holds the pool, PBS, HAOS, the storage and log LXCs, pod-3 and the claude VM (VM 400, [ADR 0036](adr/0036-ai-assistant-in-a-sandbox.md), not in tofu). The new box is built next to it and takes over its name and IP at a cutover ([ADR 0045](adr/0045-full-disk-encryption-with-tpm2-and-secure-boot.md)). pod-3 is rebuilt on its own later: its backups move over, the VM doesn't. Commands use the IPs from `network.yml`, `<temp ip>` is a free LAN address for the new box. "(no way back)" marks a step that can't be undone.

The disks:
- The new box gets a new SATA SSD, the old SSD stays in the old box
- The old pool is a mergerfs union of four ext4 disks: `sdb` (new 3 TB, becomes the LUKS pool disk), `sdc` and `sdd` (old 3 TB, become the bay mirror) and `sde` (2 TB, failing: never a target, wiped and thrown out at the very end)
- The pool data is copied over the network onto a temporary volume on the new SSD while the old box runs. The old disks keep the second copy. `sdb` is the only disk that is wiped before its data is verified elsewhere, and `sdc` and `sdd` are wiped only after `sdb` is verified

**Phase 0, before the day**
1. Live USB checks on the new box: 64 GB and a memtest86+ pass, `avx2` and `x86-64-v3`, TPM 2.0 present and on, `smartctl` on the NVMe and the new SSD ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top))
2. `just check` green on the branch, a copy of this page on a machine that stays up
3. The LUKS passphrase is chosen and in secure storage
4. Sizes: `du -sh /mnt/storage/pool/*` on the old box (about 250 GB). **Checkpoint:** the SSD has about 300 GB free next to the VM area (the temporary volume below), and the whole pool fits on `sdb`

**Phase A, new box next to the old one (old box keeps running)**

1. Build the new box as in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top): hostname `pve-3`, address `<temp ip>`, Debian 13 with LUKS on the NVMe, the new SSD LUKS as volume group `pve` (`local-lvm`), TPM2, Secure Boot and the BIOS password, Proxmox VE on top. No hard disks yet, no `pvecm add`
   - Same hostname on purpose: PVE ties its config to the node name, so a rename at the cutover would be a second project. Only the IP changes then
   - On the SSD, leave the space free and make the temporary volume: `lvcreate -L <size, about 320G> -n swaptmp pve && mkfs.ext4 /dev/pve/swaptmp && mkdir -p <temp mount> && mount /dev/pve/swaptmp <temp mount>`. It holds `pool/` (the data) and `pbs/` (datastore 1 for now)
2. Old box, what the new one needs:

   ```bash
   mkdir -p /root/swap && cd /root/swap
   tar czf etc-pbs.tgz -C / etc/proxmox-backup
   tar czf ssh-hostkeys.tgz -C /etc/ssh $(cd /etc/ssh && ls ssh_host_*)
   cp /etc/network/interfaces /etc/hosts .
   lsblk -o NAME,SIZE,SERIAL,FSTYPE,UUID,MOUNTPOINT > lsblk.txt
   pveversion -v > pve.txt; proxmox-backup-manager versions > pbs.txt
   proxmox-backup-manager cert info | grep -i fingerprint > fp.txt     # equals pbs_fingerprint in the vault
   ```

   `/root/swap` holds PBS secrets and host keys: it goes into secure storage (`scp -r`) and to the new box, never git
3. New box, PBS with the old config:

   ```bash
   apt install proxmox-backup-server && systemctl stop proxmox-backup-proxy proxmox-backup
   tar xzf etc-pbs.tgz -C /                                        # owners stay backup:backup
   install -d -o backup -g backup <temp mount>/pbs
   systemctl start proxmox-backup proxmox-backup-proxy
   proxmox-backup-manager datastore remove homelab                 # the config only, the old path means nothing here
   proxmox-backup-manager datastore create homelab <temp mount>/pbs
   proxmox-backup-manager cert info | grep -i fingerprint          # equals fp.txt
   ```

   - The old certificate comes along, so the fingerprint stays and `pbs_fingerprint`, the PVE `pbs` storage entry and the Homepage token keep working. Its names are `pve-3` and the old IP, so a browser warns on `<temp ip>`. Clients pin the fingerprint, not the names, so nothing else notices
   - Users, tokens and ACLs come along (the ACL says `/datastore/homelab`). Retention and garbage collection live in the datastore config you just recreated: set them again by hand
   - Datastore 1 sits on the temporary volume for now. PBS keeps the path in `datastore.cfg` and the data is a plain folder, so at the cutover it is copied to its final place, `pbs_datastore_path` on `sdb`, and the path is changed. Waiting for `sdb` doesn't work, the pod-3 backups have to arrive before the old box goes down
4. Copy the pool through mergerfs, over the network. Root ssh from the old box to the new one for this (a temporary key), `-A` keeps ACLs and `--numeric-ids` keeps the 100000+ owners the storage CT mapping needs:

   ```bash
   # old box
   for d in /mnt/storage/disk?; do (cd "$d" && find . ! -type d); done | sort | uniq -d > /root/swap/pool-dupes.txt
   wc -l /root/swap/pool-dupes.txt                       # must be 0: the union shows one file per name, the other would be lost
   rsync -aHAX --numeric-ids --info=progress2 /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/
   rsync -aHAXn --checksum --numeric-ids -i /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/ | grep -v '^\.d'
   ```

   - The first run is the long one and runs while everything is up. The cutover repeats it with the storage CT stopped
   - **Checkpoint:** the checksum dry run lists no files (directory time lines are filtered out)
   - **Rollback:** nothing on the old box was changed
5. Pull the pod-3 history into the new PBS. PBS starts fresh otherwise, and only this group moves. Old box, a read-only token (after the config copy, so it doesn't travel):

   ```bash
   proxmox-backup-manager user create sync@pbs
   proxmox-backup-manager user generate-token sync@pbs pull          # the secret is shown once
   proxmox-backup-manager acl update /datastore/homelab DatastoreReader --auth-id sync@pbs
   proxmox-backup-manager acl update /datastore/homelab DatastoreReader --auth-id 'sync@pbs!pull'
   ```

   New box, a remote and a sync job without a schedule. The owner is the user the pod clients' token belongs to, so `backup@pbs!client` can add to the group afterwards:

   ```bash
   proxmox-backup-manager remote create old-pbs --host <old pve3_ip> --auth-id 'sync@pbs!pull' \
     --password '<secret>' --fingerprint '<fp.txt>'
   proxmox-backup-manager sync-job create pod3-pull --store homelab --remote old-pbs --remote-store homelab \
     --group-filter group:host/pod-3 --owner backup@pbs --remove-vanished false
   ```

   Run `--help` on both first, the flags differ between PBS versions. The job runs once at the cutover and is removed after
6. Semaphore: pause the scheduled templates, an update run during the window can reboot a node and with two nodes left that loses quorum. Tell the household and mute the ntfy topic, Gatus shows red for pod-3 until it is rebuilt

**Phase B, cutover (downtime starts)**
1. Old box, the last pod-3 backup, then the guests down:

   ```bash
   # ctl-0
   cd ~/homelab/ansible && ansible pod-3 -b -a 'systemctl start pbs-backup.service'
   # old pve-3
   qm shutdown 203; qm shutdown 210; qm shutdown 400; pct shutdown 301; pct shutdown 300
   ```

2. Old box, the VMs that aren't rebuilt (HAOS, claude) get a vzdump into the pool, so they travel with it. Then the last copy pass with the pool quiet (`--delete` makes the copy exact) and the proof:

   ```bash
   fuser -vm /mnt/storage/pool                          # nothing may hold it
   mkdir -p /mnt/storage/pool/vzdump && vzdump 210 400 --mode stop --dumpdir /mnt/storage/pool/vzdump
   rsync -aHAX --numeric-ids --delete --info=progress2 /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/
   rsync -aHAXn --checksum --numeric-ids -i /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/ | grep -v '^\.d'
   ```

   - **Checkpoint:** no files listed, both dumps are in `<temp mount>/pool/vzdump`
   - **Rollback:** `mount -a`, `pct start 300`, start the guests. The old box is still whole
3. New box: pull the pod-3 group, prove it, remove the job and the remote:

   ```bash
   proxmox-backup-manager sync-job run pod3-pull
   proxmox-backup-manager sync-job remove pod3-pull; proxmox-backup-manager remote remove old-pbs
   proxmox-backup-client snapshot list host/pod-3 --repository backup@pbs@127.0.0.1:homelab
   ```

   - **Checkpoint:** the newest pod-3 snapshot is the one from step 1. After this the new datastore holds the only copy of pod-3's history outside the old box
4. Old box off (`shutdown -h now`). From here nothing of it is touched. Its old SSD (guests, old PBS datastore) and `sde` stay in it. The data now lives on the new SSD's temporary volume and on the old disks, and the old disks `sdb`, `sdc`, `sdd` still hold it as shards
5. pve-1: take the node out (no way back)

   ```bash
   pvecm status                          # quorate, pve-3 offline
   cp -a /etc/pve/nodes/pve-3 /root/pve3-node-backup
   pvecm delnode pve-3
   rm -r /etc/pve/nodes/pve-3            # else the vmids 210, 300, 301, 400 stay taken
   pvecm status                          # 2 nodes, quorate
   ```

   - The old box must never come back on the LAN with its cluster config. If it has to be used again: unplug the network, remove the cluster config (`systemctl stop pve-cluster corosync; pmxcfs -l; rm -rf /etc/corosync/*; rm /etc/pve/corosync.conf; killall pmxcfs; systemctl start pve-cluster`), then join it like the new box
6. Move the disks: `sdb` into the new box (inside), `sdc` and `sdd` into the USB bay. `sde` stays in the old box
7. New box, the old identity and the cluster:

   ```bash
   tar xzf ssh-hostkeys.tgz -C /etc/ssh && systemctl restart ssh      # old host keys, no known_hosts churn
   # /etc/hosts and /etc/network/interfaces: <temp ip> -> pve3_ip, then
   reboot
   pvecm add <pve1_ip>                                                 # empty node, no guests
   ```

   - **Checkpoint:** `pvecm status` shows 3 nodes, quorate. `ssh -o BatchMode=yes root@<pve1_ip> true` works both ways
   - The hostname never changed and the PBS certificate stays, so its fingerprint and `pbs_fingerprint` stay too. Nothing in the vault changes. The PBS UI is on `pve3_ip` now, the certificate already lists that IP
8. The pool disk. `sdb` is the only disk wiped before its data is verified on another disk: until step 9 the complete copy is the temporary volume, plus the old shards on `sdc` and `sdd` (and `sde`). `sdb`'s own old shard exists nowhere else, which is why the copy on the SSD was proven twice. The share folders that belong on the bay stay behind for step 10:

   ```bash
   cryptsetup luksFormat --type luks2 <sdb partition> && cryptsetup open <sdb partition> pool
   mkfs.ext4 -L pool /dev/mapper/pool && mkdir -p /mnt/pool-new && mount /dev/mapper/pool /mnt/pool-new
   X='--exclude=/timemachine --exclude=/iso --exclude=/backups'      # the bay shares, from samba_shares (disk: bay)
   rsync -aHAX --numeric-ids --info=progress2 $X <temp mount>/pool/ /mnt/pool-new/
   ```

9. **Checkpoint, the proof on `sdb`:**

   ```bash
   rsync -aHAXn --checksum --numeric-ids -i $X <temp mount>/pool/ /mnt/pool-new/ | grep -v '^\.d'
   ```

   - No files listed: `sdb` holds the pool. `blkid -s UUID -o value /dev/mapper/pool` is `storage_pool_uuid`. `crypttab` and the TPM enrollment for `sdb` as in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), then `umount /mnt/pool-new`
   - Only now `sdc` and `sdd` may be wiped. The data lives on `sdb`, on the temporary volume, and (until step 10) on the old shards
10. The bay. `sdc` and `sdd` are wiped, LUKS and a ZFS mirror, then the bay shares come from the temporary volume:

    ```bash
    for d in <sdc partition> <sdd partition>; do cryptsetup luksFormat --type luks2 "$d"; done
    cryptsetup open <sdc partition> bay-a && cryptsetup open <sdd partition> bay-b
    zpool create -o ashift=12 -o autoexpand=on -O compression=lz4 -O mountpoint=none bay mirror /dev/mapper/bay-a /dev/mapper/bay-b
    zfs create -o mountpoint=<storage_bay_host> bay/shares
    zfs create -o mountpoint=<pbs_bay_datastore_path> bay/pbs
    for s in timemachine iso backups; do rsync -aHAX --numeric-ids <temp mount>/pool/$s/ <storage_bay_host>/$s/; done
    for s in timemachine iso backups; do rsync -aHAXn --checksum --numeric-ids -i <temp mount>/pool/$s/ <storage_bay_host>/$s/ | grep -v '^\.d'; done
    ```

    - **Checkpoint:** no files listed for any share. `media-archive` starts empty, files move into it by hand later. `crypttab` and the TPM enrollment for both disks as in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)
11. Datastore 1 to its final place, then datastore 2 and the jobs:

    ```bash
    systemctl stop proxmox-backup-proxy proxmox-backup
    install -d -o backup -g backup <pbs_datastore_path>
    rsync -aHAX --numeric-ids <temp mount>/pbs/ <pbs_datastore_path>/
    sed -i 's#<temp mount>/pbs#<pbs_datastore_path>#' /etc/proxmox-backup/datastore.cfg
    systemctl start proxmox-backup proxmox-backup-proxy
    proxmox-backup-client snapshot list host/pod-3 --repository backup@pbs@127.0.0.1:homelab    # still there
    ```

    Then datastore 2, the verify job, the sync job, the webhook and the retention from [bootstrap step 1](bootstrap.md#1-proxmox-nodes)
12. `ansible-playbook playbooks/deploy-storage.yml -l pve-3 --check --diff`, then without `--check`: it mounts `sdb` at `storage_pool_host`, checks the bay, makes the share folders and sets the spin-down. **Checkpoint:** `ls -ln /mnt/storage/pool` shows the owner 100000 and the share gids, `hdparm -C /dev/sdX` says `standby` after ten idle minutes
13. Clean up, last: `umount <temp mount> && lvremove pve/swaptmp && lvextend -l +100%FREE pve/data`, `wipefs -a` on `sde` (and it goes in the bin). The old SSD stays on the shelf until pod-3 is rebuilt from `host/pod-3` and has made its first backup

**Phase C, guests (ctl-0, on the branch, `--check --diff` first each time)**

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/deploy-pve-firewall.yml -l pve-3        # host.fw went with the node dir
ansible-playbook playbooks/deploy-login-notify.yml -l pve-3
ansible-playbook playbooks/journald.yml -l pve-3
ansible-playbook playbooks/login-banner.yml -l pve-3
cd ../tofu
tofu plan -target=proxmox_virtual_environment_container.log        # then apply the saved plan
tofu plan -target=proxmox_virtual_environment_container.storage    # mp0 + mp1: needs pve_password, 2FA off for the run
cd ../ansible
ansible-playbook playbooks/base.yml -l log,storage
ansible-playbook playbooks/deploy-storage.yml -l storage
ansible-playbook playbooks/deploy-pbs.yml -l storage               # the pool backup timer
```

- The storage and log LXCs are created fresh by tofu and Ansible, not restored. The Samba users come from the vault, the shares and their data are on the disks already. The logs start empty
- HAOS and the claude VM come back from the dumps that travelled with the pool, same vmids. The MACs come with the dump, so the DHCP pins hold, no `--unique`:

  ```bash
  qmrestore /mnt/storage/pool/vzdump/vzdump-qemu-210-<time>.vma.zst 210 --storage local-lvm && qm start 210
  qmrestore /mnt/storage/pool/vzdump/vzdump-qemu-400-<time>.vma.zst 400 --storage local-lvm && qm start 400
  ```

  Then `tofu plan -target=proxmox_virtual_environment_vm.haos` has to show no replace. Never apply a replace, fix the state ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md)). Delete the `vzdump` folder once both run (it shows up inside CT 300)
- pod-3 is not restored. It stays down until it is rebuilt from `host/pod-3` on datastore 1. Its size (24 GB, balloon floor 16 GB, `tofu/locals.tf`) applies when it is created again: `tofu apply -target='proxmox_virtual_environment_vm.pod["pod-3"]'`. On a running pod-3 the same targeted apply resizes it, after a cold stop and start ([Resize a guest](#resize-a-guest))

**Phase D, the rest**

```bash
ansible-playbook playbooks/deploy-pve-thinpool.yml -l pve-3
ansible-playbook playbooks/aide.yml -l pve-3                       # last: a new baseline and hash
```

- node_exporter on pve-3 by hand as on pve-1 (Prometheus scrapes `pve3_ip`)
- The first pool backup: `ansible storage -b -a 'systemctl start pbs-backup.service'`. Check the PBS UI (`host/pool`), the sync to datastore 2 and the Gatus heartbeats
- Semaphore schedules back on, ntfy unmuted
