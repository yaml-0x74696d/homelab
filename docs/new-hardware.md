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
| Guest disk storage | pve-1 and pve-2: LVM-thin `local-lvm`. Nodes in `vm_zfs_nodes` (pve-3): a ZFS pool on LUKS, `vm_zfs_pool` and `vm_zfs_storage_id` in `storage.yml`, made by hand ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)), the tofu datastore per node is `datastore` in `tofu/locals.tf` |
| Thin pool Authentik's deploy watches | `authentik_pool_node` / `authentik_pool_lv` in `playbooks/deploy-authentik.yml` |
| IoT WiFi card | the node in `guest_nodes.iot`, passed into the IoT LXC ([ADR 0029](adr/0029-wifi-card-in-the-gateway.md)) |
| ctl-1 (ARM, outside the cluster) | `podman_hosts`, no PBS client, static network config on the host itself |

## Before any change

- A fresh PBS run on every backup client, the pod VMs and the storage CT: `ansible pbs_clients -b -a 'systemctl start pbs-backup.service'`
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
2. PVE firewall, login-notify, thin pool metrics and fail2ban: `deploy-pve-firewall.yml`, `deploy-login-notify.yml`, `deploy-pve-thinpool.yml`, `deploy-pve-fail2ban.yml`, and `deploy-pve-zfs.yml` on a node in `vm_zfs_nodes` (ARC cap and zpool fill instead of a thin pool; all run on their own, not from `site.yml`)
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

pve-3 holds the pool, PBS, HAOS, the storage and log LXCs, pod-3 and the claude VM (VM 400, [ADR 0036](adr/0036-ai-assistant-in-a-sandbox.md), not in tofu). The new box is built next to it and takes over its name and IP at a cutover ([ADR 0045](adr/0045-full-disk-encryption-with-tpm2-and-secure-boot.md)). Commands use the IPs from `network.yml`, `<temp ip>` is a free LAN address for the new box. "(no way back)" marks a step that can't be undone.

The rules of the day:
- The swap and the pod-3 rebuild (RHEL, the `pod3-rhel` branch) happen on the same weekend. pod-3 is down from the cutover until it is rebuilt from `host/pod-3`, its prerequisites (the branch, the PBS client for it) are ready before the day. Gatus shows red for pod-3 until then, the ntfy topic is muted
- Everything runs from the branch `pve3-swap` on ctl-0. It describes the hardware after the swap, so it merges to `main` only after the cutover. Semaphore follows `main` and would deploy the new layout onto the old box
- Every disk is named by `/dev/disk/by-id/...`, never `sdX` (the names move, the USB bay shuffles them), and its serial is checked before anything is wiped or formatted

The disks:
- The new box has a new SATA SSD, the old SSD stays in the old box until pod-3 is rebuilt
- Old box: a mergerfs union of four ext4 disks. `sdb` (new 3 TB, becomes the LUKS pool disk), `sdc` and `sdd` (old 3 TB, become the bay mirror) and `sde` (2 TB, failing: never a target, wiped and thrown out at the very end)
- The pool data is copied over the network onto a temporary volume on the new SSD while the old box runs. `sdb` is wiped only after the temporary volume holds everything and is proven. Then everything goes onto `sdb`, and `sdc` and `sdd` are wiped only after `sdb` is proven
- The temporary volume goes last: only after the first host and pool snapshots exist on datastore 2 and are verified

**Phase 0, before the day**
1. Live USB checks on the new box: 64 GB and a memtest86+ pass, `avx2` and `x86-64-v3`, TPM 2.0 present and on, `smartctl` on the NVMe and the new SSD ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top))
2. `just check` green on the branch, a copy of this page on a machine that stays up. The branch is checked out on ctl-0
3. The LUKS passphrase is chosen and in secure storage. The GRUB password is in Vaultwarden and its hash (`grub-mkpasswd-pbkdf2`) is `grub_password_hash` in the vault
4. Sizes, old box: `du -sh /mnt/storage/pool/*`, the disk sizes of the VMs that get a vzdump (`qm config 210; qm config 400`) and the pod-3 data (`ansible pod-3 -b -a 'du -sh /srv/apps'`). The temporary volume is the sum of the three, plus 10 percent. **Checkpoint:** the new SSD has that much free next to the VM area, and the pool without the dumps fits on `sdb`
5. Old box: `pvesm status`. A PVE `cifs` storage on `iso` or `backups` that nothing uses is removed (`pvesm remove <id>`, the storage config is cluster-wide), one that is used keeps its server address and the share names
6. Pod-3 rebuild ready (its branch, the PBS client, the subscription), and the household told

**Phase A, new box next to the old one (old box keeps running)**

1. Build the new box as in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), steps 1 to 9: hostname `pve-3` (the same name from day one: PVE ties its config to the node name, so a rename at the cutover would be a second project, only the IP changes then), address `<temp ip>`, LUKS on the NVMe and the SSD, dracut, Secure Boot, TPM2, Proxmox VE on top. No hard disks yet, no `pvecm add`
   - On the SSD, leave the space free and make the temporary volume: `zfs create -o quota=<size from phase 0> -o mountpoint=<temp mount> <vm_zfs_pool>/swaptmp`, a dataset with a quota so the VM area keeps its room. It holds `pool/` (everything of the pool, vzdumps included), `pbs/` (datastore 1 for now) and the pod-3 snapshot
2. Old box, what the new one needs:

   ```bash
   umask 077; mkdir -p /root/swap && cd /root/swap
   tar czf etc-pbs.tgz -C / etc/proxmox-backup
   tar czf ssh-hostkeys.tgz -C /etc/ssh $(cd /etc/ssh && ls ssh_host_*)
   cp /etc/network/interfaces /etc/hosts .
   lsblk -o NAME,SIZE,SERIAL,FSTYPE,UUID,MOUNTPOINT > lsblk.txt
   for d in /dev/sd?; do echo "$d $(smartctl -i -d sat "$d" | grep -i 'serial number')"; done > serials.txt
   ls -l /dev/disk/by-id/ | grep -v part > by-id.txt
   pveversion -v > pve.txt; proxmox-backup-manager versions > pbs.txt
   proxmox-backup-manager cert info | grep -i fingerprint > fp.txt     # equals pbs_fingerprint in the vault
   ```

   `/root/swap` holds PBS secrets and host keys: it goes into secure storage (`scp -r`) and to the new box. It never goes into git, and it is shredded on the old box before that goes off (phase B, step 4)
3. New box, PBS with the old config:

   ```bash
   apt install proxmox-backup-server && systemctl stop proxmox-backup-proxy proxmox-backup
   tar xzf etc-pbs.tgz -C /                                        # owners stay backup:backup
   install -d -o backup -g backup <temp mount>/pbs
   systemctl start proxmox-backup proxmox-backup-proxy
   # --keep-job-configs: without it the remove also deletes the ACLs of /datastore/homelab and its jobs
   proxmox-backup-manager datastore remove homelab --keep-job-configs true
   proxmox-backup-manager datastore create homelab <temp mount>/pbs --gc-schedule daily --verify-new true --notification-mode notification-system
   proxmox-backup-manager acl list | grep homelab                  # the ACLs are still there
   proxmox-backup-manager cert info | grep -i fingerprint          # equals fp.txt
   ```

   - The old certificate comes along, so the fingerprint stays and `pbs_fingerprint`, the PVE `pbs` storage entry and the Homepage token keep working. Its names are `pve-3` and the old IP, so a browser warns on `<temp ip>`. Clients pin the fingerprint, not the names, so nothing else notices
   - Users, tokens, ACLs and the prune jobs come along. The datastore's own options are set again by the create (garbage collection, `verify-new`)
   - Datastore 1 sits on the temporary volume for now. PBS keeps the path in `datastore.cfg` and the data is a plain folder, so at the cutover it is copied to its final place, `pbs_datastore_path` (`<pool>/pbs` on `sdb`), and the path is changed. Waiting for `sdb` doesn't work, the pod-3 snapshot has to arrive before the old box goes down
4. Copy the pool through mergerfs, over the network, everything and nothing excluded. Root ssh from the old box to the new one for this, with a temporary key (removed again in phase D). `-A` keeps ACLs and `--numeric-ids` keeps the 100000+ owners the storage CT mapping needs:

   ```bash
   # old box
   ssh-keygen -t ed25519 -N '' -f /root/.ssh/swap_key && cat /root/.ssh/swap_key.pub    # onto the new box: ~/.ssh/authorized_keys
   R='ssh -i /root/.ssh/swap_key'
   for d in /mnt/storage/disk?; do (cd "$d" && find . ! -type d); done | sort | uniq -d > /root/swap/pool-dupes.txt
   wc -l /root/swap/pool-dupes.txt                       # must be 0: the union shows one file per name, the other would be lost
   rsync -e "$R" -aHAX --numeric-ids --info=progress2 /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/
   rsync -e "$R" -aHAXn --checksum --numeric-ids -i /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/ | grep -v '^\.d'
   ```

   - The first run is the long one and runs while everything is up. The cutover repeats it with the storage CT stopped
   - **Checkpoint:** the checksum dry run lists no files (directory time lines are filtered out)
   - **Rollback:** nothing on the old box was changed
5. Pull the newest pod-3 snapshot into the new PBS, only that one. Old box, a read-only token (after the config copy, so it doesn't travel). The secret is shown once, it is typed on the new box without echo, below:

   ```bash
   proxmox-backup-manager user create sync@pbs
   proxmox-backup-manager user generate-token sync@pbs pull
   proxmox-backup-manager acl update /datastore/homelab DatastoreReader --auth-id sync@pbs
   proxmox-backup-manager acl update /datastore/homelab DatastoreReader --auth-id 'sync@pbs!pull'
   ```

   New box, a remote and a sync job without a schedule. The owner is the token the pod clients use, so `backup@pbs!client` can add to the group afterwards. `--transfer-last 1` takes the newest snapshot of the group and nothing older:

   ```bash
   read -rsp 'sync token secret: ' P; echo       # not in the history
   proxmox-backup-manager remote create old-pbs --host <old pve3_ip> --auth-id 'sync@pbs!pull' \
     --password "$P" --fingerprint "$(awk '{print $NF}' fp.txt)"; unset P                   # the secret shows in ps for this one command
   proxmox-backup-manager sync-job create pod3-pull --store homelab --remote old-pbs --remote-store homelab \
     --group-filter group:host/pod-3 --owner 'backup@pbs!client' --transfer-last 1 --remove-vanished false
   ```

   Run `--help` on both first, the flags differ between PBS versions. The job runs once at the cutover and is removed after
6. Semaphore: pause the scheduled templates. An update run during the window can reboot a node, and with two nodes left that loses quorum. Mute the ntfy topic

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
   rsync -e "$R" -aHAX --numeric-ids --delete --info=progress2 /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/
   rsync -e "$R" -aHAXn --checksum --numeric-ids -i /mnt/storage/pool/ root@<temp ip>:<temp mount>/pool/ | grep -v '^\.d'
   ```

   - **Checkpoint:** no files listed, both dumps are in `<temp mount>/pool/vzdump`
   - **Rollback:** the pool is on the old disks untouched. `mount -a` if needed, `pct start 300`, start the guests
3. New box: pull the pod-3 snapshot, prove it, remove the job and the remote. The repository is `root@pam` with the password in the environment (the `backup@pbs` user has no password, only its token):

   ```bash
   read -rsp 'root@pam password: ' PBS_PASSWORD; export PBS_PASSWORD; echo
   export PBS_REPOSITORY=root@pam@127.0.0.1:homelab PBS_FINGERPRINT="$(awk '{print $NF}' fp.txt)"
   proxmox-backup-manager sync-job run pod3-pull
   proxmox-backup-manager sync-job remove pod3-pull; proxmox-backup-manager remote remove old-pbs
   proxmox-backup-client snapshot list host/pod-3
   ```

   - **Checkpoint:** exactly one pod-3 snapshot, the one from step 1. After this the new datastore holds the only copy of it outside the old box
4. Old box: shred what must not stay on it, then off:

   ```bash
   shred -u -r /root/swap /root/.ssh/swap_key           # the copies are in secure storage and on the new box
   shutdown -h now
   ```

   From here nothing of it is touched. Its old SSD (guests, old PBS datastore) and `sde` stay in it. The data now lives on the new SSD's temporary volume and on the old disks `sdb`, `sdc`, `sdd` (as shards)
5. pve-1: take the node out (no way back)

   ```bash
   pvecm status                          # quorate, pve-3 offline
   cp -a /etc/pve/nodes/pve-3 /root/pve3-node-backup
   pvecm delnode pve-3
   rm -r /etc/pve/nodes/pve-3            # else the vmids 210, 300, 301, 400 stay taken
   pvecm status                          # 2 nodes, quorate
   ```

   - The old box must never come back on the LAN with its cluster config. If it has to be used again: unplug the network, remove the cluster config (`systemctl stop pve-cluster corosync; pmxcfs -l; rm -rf /etc/corosync/*; rm /etc/pve/corosync.conf; killall pmxcfs; systemctl start pve-cluster`), then join it like the new box
6. Move the disks: `sdb` into the new box (inside), `sdc` and `sdd` into the USB bay. `sde` stays in the old box. Then, on the new box, the ids and the serials:

   ```bash
   ls -l /dev/disk/by-id/ | grep -v part                # compare with by-id.txt from the old box
   SDB=/dev/disk/by-id/<sdb id>; SDC=/dev/disk/by-id/<sdc id>; SDD=/dev/disk/by-id/<sdd id>
   for d in $SDB $SDC $SDD; do echo "$d $(smartctl -i -d sat "$d" | grep -i 'serial number')"; done    # equal to serials.txt, line by line
   hdparm -C $SDC $SDD                                  # active/idle or standby, not "unknown"
   ```

   - A bay that doesn't answer `smartctl -d sat` or `hdparm -C` ignores ATA commands: the spin-down won't work there and the disks stay spinning. The mirror still works
7. New box, the old identity and the cluster:

   ```bash
   tar xzf ssh-hostkeys.tgz -C /etc/ssh && systemctl restart ssh      # old host keys, no known_hosts churn
   # /etc/hosts and /etc/network/interfaces: <temp ip> -> pve3_ip, then
   reboot
   ```

   Then the join over SSH, as in [bootstrap step 12](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top): the new node's root key into `/etc/pve/priv/authorized_keys` on pve-1, then `pvecm add <pve1_ip> --use_ssh` (`root@pam` has 2FA, the password join fails). An empty node, no guests. Then the storage entries from the same step: the ZFS storage for pve-3, `local-lvm` limited to pve-1 and pve-2
   - **Checkpoint:** `pvecm status` shows 3 nodes, quorate. `ssh -o BatchMode=yes root@<pve1_ip> true` works both ways
   - The hostname never changed and the PBS certificate stays, so its fingerprint and `pbs_fingerprint` stay too. Nothing in the vault changes. The PBS UI is on `pve3_ip` now, the certificate already lists that IP
8. The pool disk. `sdb` is the only disk wiped before its data is proven elsewhere: the complete copy is the temporary volume, plus the old shards on `sdc` and `sdd` (and `sde`). Everything goes onto it, the bay shares too. Check the serial first:

   ```bash
   smartctl -i -d sat $SDB | grep -i 'serial number'          # the serial of sdb in serials.txt
   wipefs -a ${SDB}-part* "$SDB"                               # the old ext4 shard goes now
   sgdisk -n1:0:0 -t1:8309 "$SDB"
   cryptsetup luksFormat --type luks2 ${SDB}-part1 && cryptsetup open ${SDB}-part1 pool
   mkfs.ext4 -L pool /dev/mapper/pool && mkdir -p /mnt/pool-new && mount /dev/mapper/pool /mnt/pool-new
   mkdir /mnt/pool-new/shares /mnt/pool-new/pbs
   rsync -aHAX --numeric-ids --info=progress2 <temp mount>/pool/ /mnt/pool-new/shares/
   ```

9. **Checkpoint, the proof on `sdb`:**

   ```bash
   rsync -aHAXn --checksum --numeric-ids -i <temp mount>/pool/ /mnt/pool-new/shares/ | grep -v '^\.d'
   ```

   - No files listed: `sdb` holds the whole pool. `blkid -s UUID -o value /dev/mapper/pool` is `storage_pool_uuid` in `private.yml`. `crypttab` line, TPM enrollment and the header backup as in [bootstrap step 10](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), then `umount /mnt/pool-new`
   - Only now `sdc` and `sdd` may be wiped
10. The bay. Serials checked, wiped, LUKS and a ZFS mirror (ZFS comes with the Proxmox kernel, so Proxmox has to be installed first, it is), then the bay shares come from the temporary volume, the second copy next to the one on `sdb`:

    ```bash
    for d in $SDC $SDD; do smartctl -i -d sat $d | grep -i 'serial number'; done      # serials.txt
    for d in $SDC $SDD; do wipefs -a ${d}-part* "$d"; sgdisk -n1:0:0 -t1:8309 "$d"; cryptsetup luksFormat --type luks2 ${d}-part1; done
    cryptsetup open ${SDC}-part1 bay-a && cryptsetup open ${SDD}-part1 bay-b
    zpool create -o ashift=12 -o autoexpand=on -O compression=lz4 -O mountpoint=none bay mirror /dev/mapper/bay-a /dev/mapper/bay-b
    zfs create -o mountpoint=<storage_bay_host> bay/shares
    zfs create -o mountpoint=<pbs_bay_datastore_path> bay/pbs
    for s in timemachine iso backups; do rsync -aHAX --numeric-ids <temp mount>/pool/$s/ <storage_bay_host>/$s/; done
    for s in timemachine iso backups; do rsync -aHAXn --checksum --numeric-ids -i <temp mount>/pool/$s/ <storage_bay_host>/$s/ | grep -v '^\.d'; done
    ```

    - **Checkpoint:** no files listed for any share. `media-archive` starts empty, files move into it by hand later. `crypttab` lines, TPM enrollment and header backups for both disks as in [bootstrap step 10](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top). `zpool status bay` after the next reboot shows both disks
11. Mount the pool disk through the role, and only then copy datastore 1 onto it. ctl-0, `storage_pool_uuid` is set:

    ```bash
    cd ~/homelab/ansible && ansible-playbook playbooks/deploy-storage.yml -l pve-3 --check --diff && ansible-playbook playbooks/deploy-storage.yml -l pve-3
    ```

    The play mounts `sdb` at `storage_pool_host`, makes the shares folder and sets the spin-down, read-ahead and smartd. **Checkpoint:** `ls -ln /mnt/storage/pool/shares` shows the owner 100000 and the share gids, `hdparm -C <ids>` says `standby` after ten idle minutes. The bay shares are still on `sdb` as a second copy, they leave it now that the bay copy is proven (step 10):

    ```bash
    mountpoint -q /mnt/storage/pool || { echo "pool not mounted"; exit 1; }
    for s in timemachine iso backups; do rm -r /mnt/storage/pool/shares/$s; done
    ```

12. Datastore 1 to its final place, then datastore 2 and the jobs. The guard keeps the copy off the bare mountpoint:

    ```bash
    mountpoint -q /mnt/storage/pool || { echo "pool not mounted"; exit 1; }
    systemctl stop proxmox-backup-proxy proxmox-backup
    install -d -o backup -g backup <pbs_datastore_path>
    rsync -aHAX --numeric-ids <temp mount>/pbs/ <pbs_datastore_path>/
    sed -i 's#<temp mount>/pbs#<pbs_datastore_path>#' /etc/proxmox-backup/datastore.cfg
    systemctl start proxmox-backup proxmox-backup-proxy
    proxmox-backup-client snapshot list host/pod-3      # still there (PBS_REPOSITORY and PBS_PASSWORD from step 3 of this phase)
    ```

    Then datastore 2, the verify job, the sync job, the webhooks and the retention from [bootstrap step 1](bootstrap.md#1-proxmox-nodes). The PBS-side secrets (webhook token) are read without echo there

**Phase C, guests (ctl-0, on the branch, `--check --diff` first each time)**

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/deploy-pve-firewall.yml -l pve-3        # host.fw went with the node dir
ansible-playbook playbooks/deploy-login-notify.yml -l pve-3
ansible-playbook playbooks/journald.yml -l pve-3
ansible-playbook playbooks/login-banner.yml -l pve-3
ansible-playbook playbooks/deploy-pve-grub.yml -l pve-3            # grub password, entries stay open
cd ../tofu
tofu plan -out=log.plan -target=proxmox_virtual_environment_container.log && tofu apply log.plan
tofu plan -out=storage.plan -target=proxmox_virtual_environment_container.storage    # mp0 + mp1: needs pve_password, 2FA off for the run
tofu apply storage.plan; rm -f log.plan storage.plan
cd ..
ssh-keygen -R <storage_ip>; ssh-keygen -R <log_ip>                 # the rebuilt CTs have new host keys
ssh ctl-1 'sudo -u svc-semaphore XDG_RUNTIME_DIR=/run/user/2060 podman exec semaphore ssh-keygen -R <storage_ip> -f /var/lib/semaphore/known_hosts'   # and the same for <log_ip>
cd ansible
ansible-playbook playbooks/base.yml -l log,storage
ansible-playbook playbooks/deploy-storage.yml -l storage
just deploy-app gatus                                              # the heartbeat endpoints first, then the pool backup pushes to them
ansible-playbook playbooks/deploy-pbs.yml -l storage               # the pool backup timer
```

- Semaphore's `known_hosts` is explained in [troubleshooting](troubleshooting.md#a-renamed-vm-keeps-its-old-hostname-or-ssh-keys). `accept-new` trusts the first key it sees and refuses a changed one, so both controllers need the old line gone before the first run
- The storage and log LXCs are created fresh by tofu and Ansible, not restored. The Samba users come from the vault, the shares and their data are on the disks already. The logs start empty.
- HAOS and the claude VM come back from the dumps that travelled with the pool, same vmids. The MACs come with the dump, so the DHCP pins hold, no `--unique`:

  ```bash
  qmrestore /mnt/storage/pool/shares/vzdump/vzdump-qemu-210-<time>.vma.zst 210 --storage <vm_zfs_storage_id> && qm start 210
  qmrestore /mnt/storage/pool/shares/vzdump/vzdump-qemu-400-<time>.vma.zst 400 --storage <vm_zfs_storage_id> && qm start 400
  ```

  Then `tofu plan -target=proxmox_virtual_environment_vm.haos` has to show no replace. Never apply a replace, fix the state ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md)). Delete the `vzdump` folder once both run (it shows up inside CT 300)
- pod-3 is not restored. It is rebuilt from `host/pod-3` on datastore 1 the same weekend, with the steps of its own runbook. Its size (24 GB, balloon floor 16 GB, `tofu/locals.tf`) applies when it is created: `tofu apply -target='proxmox_virtual_environment_vm.pod["pod-3"]'`. `ssh-keygen -R <pod3_ip>` on ctl-0 and in Semaphore first, as for the CTs

**Phase D, the rest**

```bash
ansible-playbook playbooks/deploy-pve-thinpool.yml -l pve-3
ansible-playbook playbooks/deploy-pve-zfs.yml -l pve-3             # arc cap and zpool metrics
ansible-playbook playbooks/aide.yml -l pve-3,storage,log           # baselines for the node and the rebuilt CTs
ansible-playbook playbooks/aide-accept.yml -l pve-3,storage,log    # after deploy-pbs, which changed files since
```

- node_exporter on pve-3 by hand as on pve-1 (Prometheus scrapes `pve3_ip`)
- The first pool backup reads the whole pool and takes hours, `pbs_timeout` for the storage CT is 12h. Start it detached and follow it: `ansible storage -b -a 'systemctl start --no-block pbs-backup.service'`, `ansible storage -b -a 'journalctl -u pbs-backup -n 20 --no-pager'`. A host backup of every pod VM too (`ansible pbs_clients -b -a 'systemctl start pbs-backup.service'`, `pbs_clients` is the pod VMs and the storage CT)
- Semaphore schedules back on, ntfy unmuted. Check the PBS UI (`host/pool`), the sync to datastore 2 (run `homelab-to-bay` by hand if it isn't night) and the Gatus heartbeats
- **Checkpoint, before any cleanup:** the first `host/pool` snapshot and the pod-3 snapshot are on datastore 2 and verified:

  ```bash
  proxmox-backup-client snapshot list host/pool --repository root@pam@127.0.0.1:homelab-bay --output-format json-pretty | grep -A2 verification
  proxmox-backup-client snapshot list host/pod-3 --repository root@pam@127.0.0.1:homelab-bay --output-format json-pretty | grep -A2 verification
  ```

**Cleanup, in this order**
1. The temporary volume, only after the checkpoint above: `zfs destroy <vm_zfs_pool>/swaptmp` (it unmounts the dataset, the space is back in the pool)
2. The temporary root key: remove its line from `/root/.ssh/authorized_keys` on the new box (the private half was shredded in phase B)
3. `/root/swap` copies on any machine other than secure storage: `shred -u -r`. The LUKS header backups were deleted from `/run` at the bootstrap steps, they only exist in secure storage
4. `sde`: `wipefs -a /dev/disk/by-id/<sde id>`, then `shred -v -n1` on it if it still reads (it held shards of the pool), and it goes in the bin
5. The old SSD stays on the shelf until pod-3 is rebuilt and has made its first backup. Then it and the old box's system disk (if that is another disk) are erased before they are shelved or binned, from a live USB: `blkdiscard -f /dev/disk/by-id/<id>` for a SATA SSD, `nvme format -s 1 /dev/nvme0n1` for an NVMe (or `hdparm --security-erase` when the drive supports it). Check with `lsblk -f`: nothing left
