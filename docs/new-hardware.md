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
| Bay mirror | ZFS pool `bay` on LUKS, by hand ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)), datasets `timemachine` and `backups` below `storage_bay_host`, `data` at `storage_bay_data_host` (the virtiofs export), `pbs` at `pbs_bay_datastore_path` |
| Pool disk folders | `samba/` (`storage_shares_dir`) and `data/` (`storage_data_dir`, the virtiofs export for pod-3), see [Phase C2](#phase-c2-pod-3s-data-virtiofs) |
| PBS datastores | `pbs_datastore_path` on the SATA SSD (ext4 on LUKS, `/mnt/ssd`), `pbs_bay_datastore_path` on the bay ([bootstrap step 1](bootstrap.md#1-proxmox-nodes)) |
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
4. Storage that lived on the old box (the pool disk, the bay, the SSD with datastore 1 on pve-3): the new UUID into `storage_pool_uuid`, the datastores again
5. Its guests: `tofu apply -target=...` per guest ([bootstrap step 2](bootstrap.md#2-guests-opentofu)), then base, apps and data restore (steps 3 to 7). The MACs in `private.yml` stay, so the DHCP leases do too
6. AIDE baselines for the node and its guests (step 8)

## Add a node

1. `pveN_ip` in `network.yml`, the host in `inventory.yml` (`proxmox`), Proxmox installed and joined
2. PVE firewall, login-notify, thin pool metrics, fail2ban and the chronyd apparmor rules: `deploy-pve-firewall.yml`, `deploy-login-notify.yml`, `deploy-pve-thinpool.yml`, `deploy-pve-fail2ban.yml`, `deploy-pve-apparmor.yml` and `deploy-pve-zfs.yml` on a node in `vm_zfs_nodes` (ARC cap and zpool fill instead of a thin pool; all run on their own, not from `site.yml`)
3. Monitoring: a Homepage tile in `apps/homepage/services.yaml.j2` (Servers) and a `pve-hosts` target in `apps/prometheus/config/prometheus.yml.j2`, both by hand. Gatus picks it up from the inventory on its next deploy (`just deploy-app gatus`)
4. AIDE baseline: `ansible-playbook playbooks/aide.yml -l pve-N`, then move guests onto it, see below
5. A fourth node changes the quorum math: with 4 nodes, losing 2 stops the cluster. Use an odd count or a QDevice

## Move a guest to another node

1. Migrate it in Proxmox first: `qm migrate <vmid> <node>` (VM, offline unless shared storage; to or from pve-3 add `--targetstorage` with the storage the target node has: `vmdata` there, `local-lvm` on pve-1 and pve-2), `pct migrate <vmid> <node> --restart` (LXC)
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

pve-3 holds the pool, PBS, HAOS, the storage and log LXCs, pod-3 and the claude VM (VM 400, [ADR 0036](adr/0036-ai-assistant-in-a-sandbox.md), not in tofu). The new box is built next to it and takes over its name and IP at a cutover ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md)). Commands use the IPs from `network.yml`, `<temp ip>` is a free LAN address for the new box. "(no way back)" marks a step that can't be undone.

The rules of the day:
- The swap and the pod-3 rebuild (Rocky Linux, the `pod3-rhel` branch) happen on the same weekend. pod-3 is down from the cutover until it is rebuilt from `host/pod-3`, its prerequisites (the branch, the PBS client for it) are ready before the day. Gatus shows red for pod-3 until then, the ntfy topic is muted
- Everything runs from the branch `pve3-swap` on ctl-0. It describes the hardware after the swap, so it merges to `main` only after the cutover. Semaphore follows `main` and would deploy the new layout onto the old box
- Every disk is named by `/dev/disk/by-id/...`, never `sdX` (the names move, the USB bay shuffles them), and its serial is checked before anything is wiped or formatted

The disks:
- The new box has a new SATA SSD: LUKS and ext4 at `/mnt/ssd`, with PBS datastore 1 (`pbs_datastore_path`) and a scratch folder. The NVMe holds Proxmox and the guest pool
- The old box's SATA system SSD (its root, guests and the old PBS datastore) moves into the new box and becomes the pool disk (LUKS and ext4). It is an SSD: no spin-down, `discard` on its LUKS line ([ADR 0055](adr/0055-pool-on-the-old-sata-ssd.md))
- Old box: a mergerfs union of four ext4 disks. `sdb` (3 TB) and `sdc` (old 3 TB) become the bay mirror, `sdd` (old 3 TB) is the bay's cold spare, `sde` (2 TB, failing: never a target, wiped and thrown out at the very end)
- The pool data is copied over the network into the scratch folder (`/mnt/ssd/scratch`, `<temp mount>`) on the new SSD while the old box runs. The old SSD is wiped only after the scratch folder holds everything and is proven and the old PBS history is imported from it. Then everything goes onto it, and `sdb` and `sdc` are wiped only after the pool disk is proven
- The scratch folder goes last: only after the first host and pool snapshots exist on datastore 2 and are verified

**Phase 0, before the day**
1. Live USB checks on the new box: 64 GB and a memtest86+ pass, `avx2` and `x86-64-v3`, TPM 2.0 present and on, `smartctl` on the NVMe and the new SSD ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top))
2. `just check` green on the branch, a copy of this page on a machine that stays up. The branch is checked out on ctl-0
3. The LUKS passphrase is chosen and in secure storage. The GRUB password is in Vaultwarden and its hash (`grub-mkpasswd-pbkdf2`) is `grub_password_hash` in the vault
4. Sizes, old box: `du -sh /mnt/storage/pool/*`, the disk sizes of the VMs that get a vzdump (`qm config 210; qm config 400`) and the pod-3 data (`ansible pod-3 -b -a 'du -sh /srv/apps'`). The scratch folder is the sum of the three, plus 10 percent. **Checkpoint:** the new SSD has that much free next to datastore 1, and the pool without the dumps fits on the old SSD
5. Old box: `pvesm status`. A PVE `cifs` storage on `iso` is removed in any case (the share is gone, `pvesm remove <id>`, the storage config is cluster-wide). One on `backups` that nothing uses is removed too, one that is used keeps its server address and the share name (`backups` stays a Samba share). `local` is a node's own folder: if `grep -A5 '^dir: local$' /etc/pve/storage.cfg` shows `shared 1`, `pvesm set local --shared 0`
6. Pod-3 rebuild ready (its branch, the PBS client), and the household told

**Phase A, new box next to the old one (old box keeps running)**

1. Build the new box as in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), steps 1 to 10: hostname `pve-3` (the same name from day one: PVE ties its config to the node name, so a rename at the cutover would be a second project, only the IP changes then), address `<temp ip>`, LUKS on the NVMe and the SSD, dracut, Secure Boot, TPM2, Proxmox VE on top. No hard disks yet, no `pvecm add`
   - The SSD is LUKS and ext4 at `/mnt/ssd` by then (bootstrap). Make the scratch folder and the datastore folder: `install -d /mnt/ssd/scratch /mnt/ssd/pbs`. Scratch holds `pool/` (everything of the pool, vzdumps included) and the pod-3 snapshot. `<temp mount>` below is `/mnt/ssd/scratch`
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
   grep -H Enabled /etc/apt/sources.list.d/pbs-enterprise.sources  # the install adds it enabled: "Enabled: false" in it, else apt update fails with 401
   tar xzf etc-pbs.tgz -C /                                        # owners stay backup:backup
   install -d -o backup -g backup <pbs_datastore_path>
   systemctl start proxmox-backup proxmox-backup-proxy
   # --keep-job-configs: without it the remove also deletes the ACLs of /datastore/homelab and its jobs
   proxmox-backup-manager datastore remove homelab --keep-job-configs true
   proxmox-backup-manager datastore create homelab <pbs_datastore_path> --gc-schedule daily --verify-new true --notification-mode notification-system
   proxmox-backup-manager acl list | grep homelab                  # the ACLs are still there
   proxmox-backup-manager cert info | grep -i fingerprint          # equals fp.txt
   ```

   - The old certificate comes along, so the fingerprint stays and `pbs_fingerprint`, the PVE `pbs` storage entry and the Homepage token keep working. Its names are `pve-3` and the old IP, so a browser warns on `<temp ip>`. Clients pin the fingerprint, not the names, so nothing else notices
   - Users, tokens, ACLs and the prune jobs come along. The datastore's own options are set again by the create (garbage collection, `verify-new`)
   - Datastore 1 is at its final place from the start, `pbs_datastore_path` on the SSD. The pod-3 snapshot has to arrive before the old box goes down, and the SSD is there already, so nothing is copied at the cutover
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
   # the copies are in secure storage and on the new box. shred has no -r
   find /root/swap -type f -exec shred -u {} + && rm -r /root/swap && shred -u /root/.ssh/swap_key
   shutdown -h now
   ```

   From here it is only a source of disks. `sde` stays in it. The data now lives in the scratch folder on the new SSD and on the old disks `sdb`, `sdc`, `sdd` (as shards), the old PBS history on the old SSD
5. pve-1: take the node out (no way back)

   ```bash
   pvecm status                          # quorate, pve-3 offline
   cp -a /etc/pve/nodes/pve-3 /root/pve3-node-backup
   pvecm delnode pve-3
   rm -r /etc/pve/nodes/pve-3            # else the vmids 210, 300, 301, 400 stay taken
   pvecm status                          # 2 nodes, quorate
   ```

   - The old box must never come back on the LAN with its cluster config. If it has to be used again: unplug the network, remove the cluster config (`systemctl stop pve-cluster corosync; pmxcfs -l; rm -rf /etc/corosync/*; rm /etc/pve/corosync.conf; killall pmxcfs; systemctl start pve-cluster`), then join it like the new box
6. Move the disks: the old SSD into the new box (inside, SATA), `sdb` and `sdc` into the USB bay. `sdd` goes on the shelf, `sde` stays in the old box.

   **Warning, before the first boot with the old SSD in:** it carries the volume group `pve` of the old install, the same name as the new box's root. With two VGs called `pve` the boot can mount the old root and stop in emergency mode. At the emergency shell (root password), rename the old one by its UUID, then reboot:

   ```bash
   vgs -o vg_name,vg_uuid,pv_name                       # two "pve": the old one sits on the old SSD's partition
   vgrename <uuid of the old one> pve-old && reboot
   uname -r; findmnt /; vgs                             # the new kernel, root from the NVMe, pve and pve-old
   ```

   Then, on the new box, the ids and the serials:

   ```bash
   ls -l /dev/disk/by-id/ | grep -v part                # compare with by-id.txt from the old box
   dmesg | grep -E 'ata[0-9]+: SATA link up'            # 6.0 Gbps for each SSD
   POOL=/dev/disk/by-id/<old ssd id>; BA=/dev/disk/by-id/<sdb id>; BB=/dev/disk/by-id/<sdc id>
   for d in $POOL $BA $BB; do echo "$d $(smartctl -i -d sat "$d" | grep -i 'serial number')"; done    # equal to serials.txt, line by line
   hdparm -C $BA $BB                                    # active/idle or standby, not "unknown"
   ```

   - A bay that doesn't answer `smartctl -d sat` or `hdparm -C` ignores ATA commands. Some bridges answer but reject `hdparm -S` and sleep on their own timer, and need kernel quirks so a write to a sleeping disk doesn't reset them ([troubleshooting](troubleshooting.md#storage-pool-disk-and-bay)). The mirror still works
7. New box, the old identity and the cluster:

   ```bash
   tar xzf ssh-hostkeys.tgz -C /etc/ssh && systemctl restart ssh      # old host keys, no known_hosts churn
   # /etc/hosts and /etc/network/interfaces: <temp ip> -> pve3_ip, then
   reboot
   ```

   Then the join over SSH, as in [bootstrap step 13](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top): the new node's root key into `/etc/pve/priv/authorized_keys` on pve-1, then `pvecm add <pve1_ip> --use_ssh` (`root@pam` has 2FA, the password join fails). An empty node, no guests. Then the storage entries from the same step: the ZFS storage for pve-3, `local-lvm` limited to pve-1 and pve-2
   - **Checkpoint:** `pvecm status` shows 3 nodes, quorate. `ssh -o BatchMode=yes root@<pve1_ip> true` works both ways
   - The hostname never changed and the PBS certificate stays, so its fingerprint and `pbs_fingerprint` stay too. Nothing in the vault changes. The PBS UI is on `pve3_ip` now, the certificate already lists that IP
8. The old PBS history, then the pool disk. The old SSD holds the old datastore 1, the snapshots from before the cutover. They come into the new datastore 1 first, a local sync, no remote. A sync skips snapshots older than the newest one of a group in the target, and `host/pod-3` already has the newest (step 3), so pod-3's older ones go into a namespace `old-box`:

   ```bash
   lvchange -ay pve-old/data pve-old/pbs                       # pbs is a thin volume, its pool first
   mkdir -p /mnt/old-pbs && mount /dev/pve-old/pbs /mnt/old-pbs  # read-write: PBS writes a lock file even to read
   proxmox-backup-manager datastore create old /mnt/old-pbs --reuse-datastore true
   proxmox-backup-manager acl update /datastore/old DatastoreReader --auth-id backup@pbs
   proxmox-backup-manager acl update /datastore/old DatastoreReader --auth-id 'backup@pbs!client'   # the sync owner reads the source
   proxmox-backup-manager sync-job create import-old --store homelab --remote-store old --owner 'backup@pbs!client' --remove-vanished false
   proxmox-backup-manager sync-job run import-old
   proxmox-backup-debug api create /admin/datastore/homelab/namespace --name old-box
   proxmox-backup-manager sync-job create import-pod3 --store homelab --ns old-box --remote-store old --group-filter group:host/pod-3 --owner 'backup@pbs!client' --remove-vanished false
   proxmox-backup-manager sync-job run import-pod3
   for s in /mnt/old-pbs /mnt/ssd/pbs /mnt/ssd/pbs/ns/old-box; do echo "$s $(ls -d $s/*/*/20* | wc -l) snapshots"; done
   ```

   - **Checkpoint:** the root namespace plus `old-box` hold every old snapshot. Run a verify of datastore 1 in the PBS UI (or wait for `homelab-verify`)
   - Then the source goes: `proxmox-backup-manager datastore remove old` (without `--keep-job-configs`, so the two jobs and the ACLs go with it), `umount /mnt/old-pbs`, `vgchange -an pve-old`
   - A restore from `old-box` is like any other, with the namespace picked (`--ns old-box`)

   Now the pool disk. The old SSD is the only disk wiped before its data is proven elsewhere: the complete copy is the scratch folder, plus the old shards on `sdb`, `sdc`, `sdd` (and `sde`), the old guests are in the vzdumps and the old PBS history is in datastore 1. Everything goes onto it, the bay shares too, into one staging folder `samba/` that the data move of Phase C2 sorts out. Check the serial first:

   ```bash
   smartctl -i -d sat $POOL | grep -i 'serial number'         # the serial of the old SSD in serials.txt
   blkdiscard -f "$POOL"                                       # an SSD: trims everything, the old root and datastore go now
   sgdisk -n1:0:0 -t1:8309 "$POOL" && partx -u "$POOL" && udevadm settle
   cryptsetup luksFormat --type luks2 ${POOL}-part1 && cryptsetup open --allow-discards ${POOL}-part1 pool
   mkfs.ext4 -L pool /dev/mapper/pool && mkdir -p /mnt/pool-new && mount /dev/mapper/pool /mnt/pool-new
   mkdir /mnt/pool-new/samba /mnt/pool-new/data
   rsync -aHAX --numeric-ids --info=progress2 <temp mount>/pool/ /mnt/pool-new/samba/
   ```

9. **Checkpoint, the proof on the pool disk:**

   ```bash
   rsync -aHAXn --checksum --numeric-ids -i <temp mount>/pool/ /mnt/pool-new/samba/ | grep -v '^\.d'
   ```

   - No files listed: the pool disk holds the whole pool. `blkid -s UUID -o value /dev/mapper/pool` is `storage_pool_uuid` in `private.yml`. `crypttab` line (with `discard`), TPM enrollment and the header backup as in [bootstrap step 11](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), then `umount /mnt/pool-new`
   - Only now `sdb` and `sdc` may be wiped
10. The bay. Serials checked, wiped, LUKS and a ZFS mirror (ZFS comes with the Proxmox kernel, so Proxmox has to be installed first, it is), then the bay datasets and the bay shares that stay on Samba come from the scratch folder, the second copy next to the one on the pool disk (`iso` goes into the bay export, it is an OpenCloud space later):

    ```bash
    for d in $BA $BB; do smartctl -i -d sat $d | grep -i 'serial number'; done      # serials.txt
    for d in $BA $BB; do wipefs -a ${d}-part* "$d"; sgdisk -n1:0:0 -t1:8309 "$d"; cryptsetup luksFormat --type luks2 ${d}-part1; done
    cryptsetup open ${BA}-part1 bay-a && cryptsetup open ${BB}-part1 bay-b
    zpool create -o ashift=12 -o autoexpand=on -O compression=lz4 -O mountpoint=none bay mirror /dev/mapper/bay-a /dev/mapper/bay-b
    zfs create -o mountpoint=<storage_bay_host>/timemachine bay/timemachine
    zfs create -o mountpoint=<storage_bay_host>/backups bay/backups
    zfs create -o mountpoint=<pbs_bay_datastore_path> bay/pbs
    zfs create -o mountpoint=<storage_bay_data_host> -o xattr=sa bay/data     # pve_virtiofs makes it too when it is missing
    for s in timemachine backups; do rsync -aHAX --numeric-ids <temp mount>/pool/$s/ <storage_bay_host>/$s/; done
    mkdir -p <storage_bay_data_host>/opencloud/spaces/iso && rsync -aHAX --numeric-ids <temp mount>/pool/iso/ <storage_bay_data_host>/opencloud/spaces/iso/
    for s in timemachine backups; do rsync -aHAXn --checksum --numeric-ids -i <temp mount>/pool/$s/ <storage_bay_host>/$s/ | grep -v '^\.d'; done
    rsync -aHAXn --checksum --numeric-ids -i <temp mount>/pool/iso/ <storage_bay_data_host>/opencloud/spaces/iso/ | grep -v '^\.d'
    ```

    - **Checkpoint:** no files listed for any share. The `archive` folder of the bay export starts empty (it was `media-archive`), files move into it by hand later. `crypttab` lines, TPM enrollment and header backups for both disks as in [bootstrap step 11](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top). `zpool status bay` after the next reboot shows both disks
    - The bay's import and export come from `deploy-pve-zfs.yml -l pve-3` (the import waits for both unlocks, PBS for the import), and that needs node_exporter and `deploy-pve-thinpool.yml` first (the textfile dir). On the node, the listen address as on pve-1: `apt install prometheus-node-exporter`, `scp -3 pve-1:/etc/default/prometheus-node-exporter root@<pve3_ip>:/etc/default/` from ctl-0, `systemctl restart prometheus-node-exporter`. Then from ctl-0 `deploy-pve-apparmor.yml`, `deploy-pve-thinpool.yml` and `deploy-pve-zfs.yml`, each `-l pve-3`, and `zpool export bay && systemctl start zfs-import@bay.service` as in [bootstrap step 11](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)
11. Mount the pool disk through the role. ctl-0, `storage_pool_uuid` is set:

    ```bash
    cd ~/homelab/ansible && ansible-playbook playbooks/deploy-storage.yml -l pve-3 --check --diff && ansible-playbook playbooks/deploy-storage.yml -l pve-3
    ```

    The play mounts the pool disk at `storage_pool_host`, makes the `samba` folder, the `data` export with its folders and the bay export's, copies the storage CT's start gate (`storage-gate`) into the `local` snippets, and sets spin-down, read-ahead and smartd for the rotational disks (the bay; the pool is an SSD and is left alone). **Checkpoint:** `ls -ln /mnt/storage/pool/samba` shows the owner 100000 and the share gids, `ls -ln /mnt/storage/pool/data` the folders with owner 102900 (`photos` 2080). The bay copies are still on the pool disk as a second copy, they leave it now that the bay copy is proven (step 10):

    ```bash
    mountpoint -q /mnt/storage/pool || { echo "pool not mounted"; exit 1; }
    for s in timemachine iso backups; do rm -r /mnt/storage/pool/samba/$s; done
    ```

12. Datastore 2, the verify job, the sync job, the webhooks and the retention from [bootstrap step 1](bootstrap.md#1-proxmox-nodes). The PBS-side secrets (webhook token) are read without echo there. Datastore 1 is on the SSD already, `proxmox-backup-client snapshot list host/pod-3` still shows the pod-3 snapshot (`PBS_REPOSITORY` and `PBS_PASSWORD` from step 3 of this phase)

**Phase C, guests (ctl-0, on the branch, `--check --diff` first each time)**

```bash
cd ~/homelab/ansible
ansible-playbook playbooks/deploy-login-notify.yml -l pve-3
ansible-playbook playbooks/journald.yml -l pve-3
ansible-playbook playbooks/login-banner.yml -l pve-3
ansible-playbook playbooks/deploy-pve-grub.yml -l pve-3            # grub password + the bay's usb quirks, entries stay open
cd ../tofu
ssh root@<pve3_ip> pveam download local <lxc_template>             # the template isn't in tofu, a new node has none
tofu plan -out=log.plan -target=proxmox_virtual_environment_container.log && tofu apply log.plan; rm -f log.plan
# storage CT: bind mounts and hookscript need root@pam, the root ticket in the env (tofu/README.md, ADR 0057). No saved plan, it clashes with -var
tofu apply -target=proxmox_virtual_environment_container.storage -var pve_api_token=
cd ..
ssh-keygen -R <storage_ip>; ssh-keygen -R storage; ssh-keygen -R <log_ip>; ssh-keygen -R log      # the rebuilt CTs have new host keys, by IP and by name
ssh -t ctl-1 'cd / && sudo -u svc-semaphore XDG_RUNTIME_DIR=/run/user/2060 podman exec semaphore ssh-keygen -R <storage_ip> -f /var/lib/semaphore/known_hosts'   # and the same for <log_ip>; -t: sudo asks for a password
cd ansible
ansible-playbook playbooks/base.yml -l log,storage
ansible-playbook playbooks/deploy-storage.yml -l storage
ansible-playbook playbooks/deploy-app.yml -e app=gatus             # the heartbeat endpoints, and its ufw lets storage and pve-3 in. Then the pool backup pushes to them
ansible-playbook playbooks/deploy-pbs.yml -l storage               # the pool backup timer
```

- The PVE firewall: `host.fw` went with the node dir. The full `deploy-pve-firewall.yml` only after the NetBird cutover, before it the role rewrites `250.fw` without the coturn rules. Until then `host.fw` by hand, the content the role renders (`--check --diff` shows it), into `/etc/pve/nodes/pve-3/host.fw`
- `deploy-pve-grub.yml` needs `grub_password_hash` in the vault and `bay_usb_bridge_id` in `private.yml`. Quirks put into `/etc/default/grub` by hand earlier come out of `GRUB_CMDLINE_LINUX_DEFAULT` first, else they are on the kernel line twice. Reboot after it, `cat /proc/cmdline` shows them
- The storage CT apply: `deploy-storage.yml -l pve-3` has run (Phase B step 11), so the hookscript is in the snippets. The root ticket: [tofu/README.md](../tofu/README.md) step 1, [ADR 0057](adr/0057-root-api-calls-with-a-root-ticket.md), 2FA stays on. `<lxc_template>` is the file name of `lxc_template` in `tofu/variables.tf`, without `local:vztmpl/`
- Semaphore's `known_hosts` is explained in [troubleshooting](troubleshooting.md#proxmox-opentofu-vms). `accept-new` trusts the first key it sees and refuses a changed one, so both controllers need the old line gone before the first run
- The storage and log LXCs are created fresh by tofu and Ansible, not restored. The Samba users come from the vault (admin and backup only), the shares and their data are on the disks already. The logs start empty.
- HAOS and the claude VM come back from the dumps that travelled with the pool, same vmids. The dumps are plain `.vma`, `vzdump --dumpdir` doesn't compress without `--compress`. The MACs come with the dump, so the DHCP pins hold, no `--unique`:

  ```bash
  qmrestore /mnt/storage/pool/samba/vzdump/vzdump-qemu-210-<time>.vma 210 --storage <vm_zfs_storage_id> && qm start 210
  qmrestore /mnt/storage/pool/samba/vzdump/vzdump-qemu-400-<time>.vma 400 --storage <vm_zfs_storage_id> && qm start 400
  ```

  Then `tofu plan -target=proxmox_virtual_environment_vm.haos` has to show no replace. Never apply a replace, fix the state ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md)). Delete the `vzdump` folder once both run (it shows up inside CT 300)
- pod-3 is not restored. It is rebuilt from `host/pod-3` on datastore 1 the same weekend, with the steps of its own runbook and Phase C2 for its data. Its size (24 GB, balloon floor 16 GB, `tofu/locals.tf`) applies when it is created: `tofu apply -target='proxmox_virtual_environment_vm.pod["pod-3"]'`. `ssh-keygen -R <pod3_ip>` and `ssh-keygen -R pod-3` on ctl-0 and in Semaphore first, as for the CTs. The plan on the new node also wants the Debian image again ("file does not exist in datastore, must be recreated": the state had the old box's file), a harmless re-download

### Phase C2, pod-3's data (virtiofs)

pod-3's apps read and write pve-3's disks over virtiofs, not CIFS ([ADR 0053](adr/0053-virtiofs-for-pod-3-data.md)). This phase gives the old share folders their new places and owners. It runs after `deploy-storage.yml -l pve-3` (Phase B step 11, which makes the folders), before pod-3 is rebuilt, with everything on pod-3 off. The data is moved, not copied: pool folders are renames on one filesystem and take no time. The tests that go with it: [virtiofs-tests](virtiofs-tests.md).

The layout after it, on the pool disk (`/mnt/storage/pool`) and the bay (`/mnt/storage/bay-data`):

| Was | Is | Owner |
|---|---|---|
| `samba/media` | `data/import/media`, then into the Media space `data/opencloud/spaces/media` (step 6) | ocdata (102900) |
| `samba/documents/media` | `data/paperless` | ocdata |
| `samba/documents/consume` | `data/import/scans`, then into the Scans space `data/opencloud/spaces/scans` (step 6) | ocdata |
| `samba/photos` | `data/photos` | 2080 (svc-immich), `0755`/`0644` |
| `samba/iso` (copied to the bay in Phase B step 10) | `<bay data>/opencloud/spaces/iso`, the ISO space's root is moved onto it (step 6) | ocdata |
| `media-archive` (empty) | `<bay data>/opencloud/spaces/archive`, the Archive space's root is moved onto it (step 6) | ocdata |
| `samba/homelab`, `bay/timemachine`, `bay/backups` | unchanged paths, still Samba | as before |
| `samba/nextcloud` | gone, see below | |

1. **Nextcloud export first.** Nextcloud is retired and its few files go to Tim's OpenCloud personal space by hand. The files are plain folders on the pool, Nextcloud doesn't need to run. Before anything is moved, into the admin-only `homelab` share, with the owner and group Samba expects (`<user>` is the Nextcloud user's folder name, `ls /mnt/storage/pool/samba/nextcloud`):

   ```bash
   N=/mnt/storage/pool/samba/nextcloud; H=/mnt/storage/pool/samba/homelab/nextcloud-export
   mkdir -p $H
   rsync -a --chown=100000:$((100000 + 3001 + 5)) $N/<user>/files/ $H/       # 3001 = samba_gid_base, 5 = the index of homelab
   [ "$(find $N/<user>/files -type f | wc -l)" = "$(find $H -type f | wc -l)" ] && echo same
   ```

   - Only `files/` (what the user sees), not `files_trashbin`, `files_versions` or the database. Contacts and calendars aren't in there, export them from Nextcloud's own UI first if they matter
   - When OpenCloud runs: upload the folder into the personal space (web UI, or WebDAV with an app token), check it, delete `nextcloud-export`, then `samba/nextcloud` and the pod-3 leftovers (below). The files stay in the PBS snapshots until the retention drops them
2. **Move the pool data** (storage CT can stay up, it doesn't see `data/`, Samba no longer shares these folders). Media and the scans go to a staging folder `import/` first: OpenCloud can't create a space over a folder that exists, so they move into their spaces in step 6, after the spaces are made:

   ```bash
   S=/mnt/storage/pool/samba; D=/mnt/storage/pool/data
   mountpoint -q /mnt/storage/pool || { echo "pool not mounted"; exit 1; }
   # the role made these empty, rename needs the target free
   rmdir $D/paperless $D/photos
   mkdir $D/import
   mv $S/media $D/import/media
   mv $S/documents/media $D/paperless
   mv $S/documents/consume $D/import/scans
   mv $S/photos $D/photos
   chown -R 102900:102900 $D/import $D/opencloud $D/paperless
   chown -R 2080:2080 $D/photos
   find $D/photos -type d -exec chmod 0755 {} + ; find $D/photos -type f -exec chmod 0644 {} +
   ```

   - 2080 is `apps.immich.uid` (`svc-immich`). Immich is root in its container, so its files are 2080 on the disk. The storage CT doesn't map 2080, its backup reads the photos through `other`, hence the modes
   - The old Samba modes (`0660`, setgid dirs) are fine for ocdata, OpenCloud makes its own files `0600` and dirs `0700`
   - **Checkpoint:** `ls -ln $D` shows the owners above (`opencloud` is empty), `find $D -xdev -mindepth 1 -not -name .pool-ok -printf '%u\n' | sort | uniq -c` shows only 102900 and 2080 (`data/` itself and `.pool-ok` stay root-owned, a plain `find $D` also counts them as 0), `ls $S` shows `homelab`, the rest of the old folders (`documents` empty, `nextcloud` until the export is uploaded)
   - **Rollback:** `mv` the folders back, the old paths are the same filesystem
3. **The bay:** `chown -R 102900:102900 /mnt/storage/bay-data/opencloud`, then `ls -ln /mnt/storage/bay-data/opencloud/spaces` (`iso` has the files, `archive` is empty). The bay data is a second dataset, so nothing is renamed between `bay/timemachine`, `bay/backups` and it, `iso` was copied in Phase B
4. **Tofu and the guest**, after the folders are right. The CT mounts changed (samba, bay datasets, data read-only), the mappings and the pod-3 devices are new:

   ```bash
   cd ~/homelab/tofu
   tofu plan -out=vfs.plan -target='proxmox_virtual_environment_vm.pod["pod-3"]' && tofu apply vfs.plan; rm -f vfs.plan
   ```

   The target pulls the two mappings in (`proxmox_hardware_mapping_dir.virtiofs`). A virtiofs device needs a cold start, so pod-3 gets `qm stop 203` and `qm start 203` after the apply, a guest reboot is not enough. On a freshly created pod-3 the devices are there from the start
5. **pod-3 after its restore** ([bootstrap step 7](bootstrap.md#7-restore-the-data)): `ansible-playbook playbooks/vm-preparation.yml -l pod-3` (the `pod_virtiofs` role mounts `/srv/data` and `/srv/archive`, makes `ocdata`, sets the inotify watches), then the apps, except Jellyfin and Paperless: they mount space folders that don't exist before step 6, so they come after it. The restored app folders carry their old owners, the data-uid apps need the shared one:

   ```bash
   ansible pod-3 -b -a 'chown -R 102900:102900 /srv/apps/jellyfin/config /srv/apps/jellyfin/cache /srv/apps/paperless/data'
   ```

   Jellyfin's database and cache and Paperless' `data` were `svc-jellyfin` and `svc-paperless`, they are `ocdata` now (the container's uid 1000 is mapped onto it). Only `config` and `cache` for Jellyfin, not its app dir itself: that stays the svc user's, the next deploy would flip it back.

   Paperless' Postgres dir needs nothing: the database dirs aren't in the backup (`data_dir` is excluded), the deploy makes them fresh with the right owner and the dump fills them. If the restore ran before the deploy, deploy first so the users and the `/etc/subuid` lines exist. OpenCloud comes first, with the Archive and ISO binds off (step 6 explains why) and after the Authentik provider exists ([apps.md](apps.md#opencloud)): `ansible-playbook playbooks/deploy-app.yml -e app=opencloud -e opencloud_bay_binds=false`. On the first build after the swap OpenCloud isn't in pod-3's backup (new app), it starts fresh.

   - `drive.<domain>` is a new route: edge needs a rebuild from the branch for its Traefik route and the DNS rewrite (`nixos/update.sh edge`, [nixos-layout](nixos-layout.md#deploy)). edge builds nightly from `main`, so the route goes again overnight until the branch is merged: `ssh root@<edge_ip> systemctl stop nixos-upgrade.timer` until then, `start` after the merge (a reboot or any switch arms it again too)
   - Nextcloud's remains: on a rebuilt pod-3 it was never deployed, so there is no `svc-nextcloud`, and its folder from the backup isn't restored. On a pod-3 that kept its disk: `ansible pod-3 -b -a 'userdel -r svc-nextcloud'` and `rm -rf /srv/apps/nextcloud`, then the `svc-nextcloud` lines out of `/etc/subuid` and `/etc/subgid`
6. **OpenCloud's spaces.** Log in to `https://drive.<domain>` as the admin (the first login creates the account). Check first: `ansible pod-3 -b -a 'ls -ln /srv/data/opencloud'` shows the folder owned by 102900 and empty or with `users` only. OpenCloud makes the space folders itself, so each space is created empty and the data moves in afterwards:

   1. In the web UI, Spaces, create **Media**, **Scans**, **Archive** and **ISO**. The folder name is the lower-case space name (`spaces/media`, ...). Look: `ansible pod-3 -b -a 'ls -ln /srv/data/opencloud/spaces'` shows four folders owned by 102900, and `getfattr -d -m user.oc /srv/data/opencloud/spaces/media` (in the container: `podman exec opencloud getfattr -d -m user.oc /storage/spaces/media`) the `user.oc.*` attributes
   2. Stop it, as `svc-opencloud` on pod-3 (uid 2230, `apps.opencloud.uid`): `cd /tmp && sudo -u svc-opencloud XDG_RUNTIME_DIR=/run/user/2230 systemctl --user stop opencloud`
   3. Media and Scans, on the pve-3 host (same filesystem, renames, instant). Hidden files included, the space folder itself and its attributes stay:

      ```bash
      D=/mnt/storage/pool/data
      for s in media scans; do find $D/import/$s -mindepth 1 -maxdepth 1 -exec mv -t $D/opencloud/spaces/$s {} +; done
      find $D/import -mindepth 1 -maxdepth 1 -type d -empty -delete; rmdir $D/import
      ```

   4. Archive and ISO have their roots on the bay, not the pool: an upload renames inside the space root, which can't cross a filesystem. Move the created space root, with its attributes, onto the bay folders (`archive` is empty, `iso` already holds the ISO files from Phase B, they are merged under the same root). Copy, check, then empty the pool-side folder, which becomes the mountpoint of the bind:

      ```bash
      D=/mnt/storage/pool/data; B=/mnt/storage/bay-data/opencloud/spaces
      command -v getfattr || apt install attr      # not on a fresh pve node, without it the check compares empty to empty
      for s in archive iso; do
        a=$(getfattr -d -m user.oc -e hex $D/opencloud/spaces/$s | grep -v '^# file') &&
        [ -n "$a" ] &&
        rsync -aHAX --numeric-ids $D/opencloud/spaces/$s/ $B/$s/ &&
        diff -rq $D/opencloud/spaces/$s $B/$s &&
        [ "$a" = "$(getfattr -d -m user.oc -e hex $B/$s | grep -v '^# file')" ] &&
        echo "$s same" &&
        rm -rf $D/opencloud/spaces/$s &&
        install -d -o 102900 -g 102900 -m 0700 $D/opencloud/spaces/$s ||
        echo "$s: copy or check failed, pool side left as it is, stop here"
      done
      ```

      The pool-side folder is only removed for a space whose attributes were read (not empty), whose copy and both checks passed. The lines end in `&&` and `||`, no `\` continuations: a trailing space after a `\` breaks the pasted loop. A space that prints the last line keeps its pool folder and is the only copy of its `user.oc.*` identity: don't go on, look at the diff first

   5. Start it with the binds on, `opencloud_bay_binds` is `true` by default: `ansible-playbook playbooks/deploy-app.yml -e app=opencloud` (the unit changes, the app starts). The start scans the tree and takes in the moved files, the media takes hours (test 13 of [virtiofs-tests](virtiofs-tests.md)). Follow it: `sudo journalctl --user-unit opencloud -f` (as the svc user `journalctl --user` finds no files, the journal is in RAM and has no per-user files; `sudo journalctl _UID=2230` also shows podman's own errors). Watch for a restart loop: the unit is `Notify=healthy` with `HealthOnFailure=kill`, so if the proxy doesn't answer `/` while the first scan runs, podman kills the container once `HealthStartPeriod` is over and systemd retries it from the start (`unhealthy`, `Failed with result 'timeout'` or `'exit-code'`, the counter in `systemctl --user status opencloud` climbing). The first scan of the whole library can take hours, longer than the defaults (`opencloud_health_start_period` 3m, `start_timeout` 10min in `apps.yml`). For that run raise both: `-e opencloud_health_start_period=6h` and `start_timeout: 6h` on the opencloud entry in `apps.yml` (a local edit on ctl-0, not committed), deploy again, and set both back after the first scan finished. check: not known whether the proxy answers during the scan, the image wasn't run
   6. **Checkpoint:** the four spaces list their files in the UI, and `cd /tmp && sudo -u svc-opencloud XDG_RUNTIME_DIR=/run/user/2230 podman exec opencloud grep spaces /proc/mounts` shows the binds (the image has no `findmnt`). If a moved space doesn't list its files, stop the app and scan it: `podman exec` can't, the container isn't running then, so `podman run --rm` the same image with the same mounts and `opencloud posixfs scan <space root>` (check: the subcommand and its flags in 9.2.0, `opencloud posixfs --help`)
   7. Now Jellyfin and Paperless: `just deploy-app jellyfin`, `just deploy-app paperless`. Their binds (`spaces/media`, `spaces/archive`, `spaces/scans`) exist from here on. Before that they fail to start and retry
   - Never create an Archive or ISO space while the bind is on: the mountpoint exists, the creation fails. A fresh space of another name later is a normal UI action (a pool space, no bind)
   - **Rollback:** nothing was deleted before step 4's last line. The data of Media and Scans can be moved back out of `spaces/<name>` into `import/`
7. **ctl-0**: the Samba mounts of `media`, `documents`, `photos`, `nextcloud`, `iso` and `media-archive` are gone with their shares. Remove them on ctl-0 by hand (nothing in this repo manages them): the fstab or automount lines for `//<storage_ip>/<share>` and their credential files (`grep -rn '<storage_ip>' /etc/fstab /etc/systemd/system ~/.config 2>/dev/null`, `sudo umount` first). What stays: `homelab`, `timemachine`, `backups`. Files in OpenCloud are reached over WebDAV instead, the mounts are set up by hand ([apps.md](apps.md#webdav-mounts-on-ctl-0))
8. Samba: `ansible-playbook playbooks/deploy-storage.yml -l storage` (Phase C) already left `homelab`, `timemachine` and `backups`. Check from ctl-0: `smbclient -L //<storage_ip> -U <admin_user>` lists those three and nothing else

**Phase D, the rest**

```bash
ansible-playbook playbooks/deploy-pve-zfs.yml -l pve-3             # again, if it ran before the bay existed (Phase B step 10)
ansible-playbook playbooks/aide.yml -l pve-3,storage,log           # baselines for the node and the rebuilt CTs
ansible-playbook playbooks/aide-accept.yml -l pve-3,storage,log    # after deploy-pbs, which changed files since
```

- node_exporter and the thin pool metrics are on pve-3 since Phase B step 10 (Prometheus scrapes `pve3_ip`)
- The first pool backup reads the whole pool and takes hours, `pbs_timeout` for the storage CT is 12h. Start it detached and follow it: `ansible storage -b -a 'systemctl start --no-block pbs-backup.service'`, `ansible storage -b -a 'journalctl -u pbs-backup -n 20 --no-pager'`. A host backup of every pod VM too (`ansible pbs_clients -b -a 'systemctl start pbs-backup.service'`, `pbs_clients` is the pod VMs and the storage CT)
- Semaphore schedules back on, ntfy unmuted. Check the PBS UI (`host/pool`), the sync to datastore 2 (run `homelab-to-bay` by hand if it isn't night) and the Gatus heartbeats
- **Checkpoint, before any cleanup:** the first `host/pool` snapshot and the pod-3 snapshot are on datastore 2 and verified:

  ```bash
  proxmox-backup-client snapshot list host/pool --repository root@pam@127.0.0.1:homelab-bay --output-format json-pretty | grep -A2 verification
  proxmox-backup-client snapshot list host/pod-3 --repository root@pam@127.0.0.1:homelab-bay --output-format json-pretty | grep -A2 verification
  ```

**Cleanup, in this order**
1. The scratch folder, only after the checkpoint above: `mountpoint -q /mnt/ssd && rm -r /mnt/ssd/scratch` (the guard keeps `rm` off the root disk if the SSD is not mounted)
2. The temporary root key: remove its line from `/root/.ssh/authorized_keys` on the new box (the private half was shredded in phase B). The old box's root key out of the cluster's `/etc/pve/priv/authorized_keys` (`grep -n 'root@pve-3'` shows two, the one that isn't `/root/.ssh/id_ed25519.pub` of the new node goes), and `ssh-keygen -R <temp ip>` on ctl-0
3. `/root/swap` copies on any machine other than secure storage: `find <dir> -type f -exec shred -u {} + && rm -r <dir>` (shred has no `-r`). The LUKS header backups were deleted from `/run` at the bootstrap steps, they only exist in secure storage
4. `sde`: `wipefs -a /dev/disk/by-id/<sde id>`, then `shred -v -n1` on it if it still reads (it held shards of the pool), and it goes in the bin
5. `sdd`, the bay's cold spare: it still holds shards of the old pool, so the same wipe as `sde` before it goes on the shelf. The old SSD was discarded when it became the pool disk (Phase B step 8). Any other disk of the old box is erased before it is shelved or binned, from a live USB: `blkdiscard -f /dev/disk/by-id/<id>` for a SATA SSD, `nvme format -s 1 /dev/nvme0n1` for an NVMe (or `hdparm --security-erase` when the drive supports it). Check with `lsblk -f`: nothing left

## Encrypt pve-1 / pve-2 (one at a time)

After pve-3 runs encrypted, pve-1 and then pve-2 are rebuilt the same way ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md)): Debian 13 with LUKS on the disk, TPM2 unlock bound to Secure Boot, a BIOS password, Proxmox on top, same name and IP, back into the cluster. Their guests run on pve-3 meanwhile (CT 302 on pve-2). A VM moves by offline migration (shut down, copy the local disk, start; no live migration because `cpu = host`), so it is down while it moves, twice. One node at a time, pve-2 only after pve-1 is done and checked.

Who is on which node (`guest_nodes` in `network.yml`) and where it waits:

| Node | Guests | Wait on | Down while it moves | Down for the window |
|---|---|---|---|---|
| pve-1 | edge (VM 200), pod-1 (VM 201) | pve-3 | edge: LAN DNS and every Traefik route, about 5 minutes (accepted). pod-1: its apps, Authentik with them, so SSO logins | nothing, but pod-1's apps while it is parked |
| pve-1 | iot (CT 302) | pve-2 | the IoT WiFi and sensors, the minutes of shutdown, copy and start | nothing, it runs on pve-2 |
| pve-2 | iot (CT 302, back first) | pve-1 | as above, again | nothing |
| pve-2 | netbird (VM 250), pod-2 (VM 202) | pve-3 | pod-2: the routing peer (VPN to the LAN) and `dns-relay`, and Gatus, Prometheus and Grafana, so monitoring is down while pod-2 is parked. NetBird VM: the VPN | monitoring until pod-2 is back |

CT 302 does not wait on pve-3: pve-2 has the same WiFi card ([iot](iot.md#move-to-pve-2)), so the CT runs there while pve-1 is rebuilt and goes back to pve-1 before pve-2 is rebuilt. IoT keeps running except for the two short moves.

The encryption steps are in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), they are not repeated here. Where this page says "the bootstrap step", that section is meant.

**First, ahead of the window**

- pve-2: update its BIOS and turn the TPM on, before anything else. pve-1 shows a TPM 2.0, pve-2 is the same board but shows none (`/sys/class/tpm` is empty) on its older BIOS. After the update and the switch, `cat /sys/class/tpm/tpm0/tpm_version_major` prints 2
- Every node: `ansible-playbook playbooks/deploy-pve-apparmor.yml` before the node's next reboot into a newer kernel. They run an older one with newer ones installed, and chrony doesn't start under the newer kernel without the rule ([troubleshooting](troubleshooting.md#proxmox-nodes-install-and-boot))

**Phase 0, pre-checks**

1. The day before: update and reboot pve-3 (`apt full-upgrade`, `reboot`), then check it is healthy and the cluster is quorate: `pvecm status` shows 3 nodes, `systemctl --failed` is empty on pve-3, the pool, the bay and the PBS datastores are up. The other nodes are not touched during the window
2. Semaphore: pause every schedule for the whole rebuild window. The reason is the 2-node window: an `apt` run, a kernel change or a reboot on one of the two remaining nodes loses quorum, and a changed host is missing anyway. Gatus shows red for the parked guests, mute the ntfy topic and tell the household
3. pve-3 has room for the guests of the node. tim checks: `free -g` and `pvesm status` on pve-3 (the ZFS storage `vm_zfs_storage_id`, `vmdata`). Needed: pve-1 is edge 1.5 GB + pod-1 4 GB RAM and 16 + 32 GB disk, pve-2 is netbird 2 GB + pod-2 4 GB RAM and 20 + 32 GB disk, on top of what pve-3 runs ([README](../README.md#vmlxc)). pve-2 has room for CT 302 (512 MB, 8 GB). pve-3 has no `local-lvm` (it is limited to pve-1 and pve-2), so a VM's disk changes storage on the way: `--targetstorage vmdata` to pve-3 and `--targetstorage local-lvm` back. CT 302 only moves between pve-1 and pve-2, both `local-lvm`
4. Pre-checks per guest to move, on the node it leaves:

   ```bash
   qm listsnapshot <vmid>                                       # no snapshots left behind
   qm config <vmid> | grep -E 'cdrom|ide2'                      # media=cdrom must be "none", an ISO on local storage blocks the move
   pvesm status                                                 # pbs active on both ends, vmdata on pve-3, local-lvm on pve-1 and pve-2
   pvesh get /nodes/<node>/qemu/<vmid>/migrate --target <target>   # lists local disks and anything that blocks it; for CT 302: .../lxc/302/migrate
   ```

   **Move one small guest each way first** (pod-1 is the least critical, or a throwaway VM): to pve-3 with `--targetstorage vmdata`, start it, check it, then back with `--targetstorage local-lvm`. Nobody has run an offline migrate between LVM-thin and a zpool here, and it may stop with "no common transport format" or a similar storage error. If it does, the fallbacks are:

   - an online migrate, which copies the disks through QEMU: `qm migrate <vmid> <target> --online --with-local-disks --targetstorage <storage>` (the guest keeps running. `cpu = host` ties it to the node's CPU, [ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md), so only try this where the two nodes have the same CPU model, tim checks)
   - vzdump and restore: dump it into PBS (`vzdump <vmid> --mode stop --storage pbs`), `qm destroy <vmid>` on the old node once the dump is listed, then `qmrestore pbs:backup/vm/<vmid>/<time> <vmid> --storage vmdata` on pve-3 (the MAC is in the dump, so the DHCP pin holds)

   Don't start phase 1 before one guest has gone both ways

5. Fresh PBS backups: `ansible pod_vms:netbird_server -b -a 'systemctl start pbs-backup.service'`, then the PBS UI shows today's snapshot per pod and for NetBird. Edge has no file backup, so take a dump into PBS first: `vzdump 200 --mode snapshot --storage pbs` (pve-1). CT 302 is migrated, not restored: its dump is taken in phase 1 right before the move, only as insurance, and the gateway can also be rebuilt from [iot](iot.md#build-the-gateway)
6. Back up what the rebuild loses, from the node itself, to another machine (not the node, never git). Take the facts the partitioning is decided from at the same time:

   ```bash
   mkdir -p /root/enc && cd /root/enc
   tar czf etc.tgz /etc                                          # all of /etc, incl. /etc/pve and /etc/default
   cp -a /etc/pve/nodes/<node> node-dir                          # host.fw, lxc/302.conf on pve-1
   dpkg --get-selections > packages.txt; apt-mark showmanual > manual.txt
   lsblk -o NAME,SIZE,SERIAL,FSTYPE,UUID,MOUNTPOINT > lsblk.txt
   vgs -o +vg_free > vgs.txt; lvs -a > lvs.txt
   pveversion -v > pve.txt
   cd / && tar czf /root/<node>-enc.tgz -C /root enc
   scp /root/<node>-enc.tgz root@<ctl-0 ip>:                     # by IP, off the box
   ```

   **Verify checkpoint, before anything is wiped:** `sha256sum` of the file matches on both ends, `tar tzf <node>-enc.tgz | grep -c .` is not 0, and `ssh_host_*` are in it. The SSH host keys come back from this copy, so the other nodes' known hosts stay valid
7. BIOS, at the machine, before the day: TPM on (pve-2 shows none until its BIOS is updated, see above), AHCI, VT-x and VT-d, power recovery "on". Secure Boot is off today: the bootstrap step turns it on at the end, after the first TPM enrol, and every key is sealed again then. A BIOS password lost is a box lost: it goes into Vaultwarden first
8. The LUKS passphrase is a Vaultwarden entry per node (`luks pve-1`, `luks pve-2`, plus pve-3's own), one passphrase per node on all of its volumes. The header backups are per volume
9. `just check` green on the branch, and a copy of this page on a machine that stays up

- Be on site, on the LAN, with the NetBird client on ctl-0 stopped (`netbird down`: the VPN and LAN DNS drop while edge or the NetBird VM move, and a client that routes through them stalls the session). Work in `tmux` on the node, so a lost SSH session doesn't stop a migration half way. Address everything by IP (`<pve1_ip>`, `<pve2_ip>`, `<pve3_ip>`), not by name, DNS is down while edge is off
- Timing: edge is a 16 GB disk over the LAN. Time one pod VM (`time qm migrate ...`) first and plan from that. Roughly 3 to 10 minutes per guest with the shutdown and the start, tim checks
- Do it at night. While the node is rebuilt the cluster has 2 nodes: do not reboot pve-3 or the other node in that window, one more loss stops the cluster (`/etc/pve` read-only, nothing can start or join)
- **Rollback:** nothing changed yet

**Phase 1, guests off the node (on the node, one guest at a time)**

A shutdown that doesn't finish must not turn into a pulled plug, so the helper waits for the real status and stops on a timeout. `qm start` and `pct start` run on the target over SSH by IP:

```bash
move() {   # move <vmid> <target node> <target storage> ; VMs only
  qm shutdown "$1" --timeout 180 || return 1
  [ "$(qm status "$1")" = "status: stopped" ] || return 1
  qm migrate "$1" "$2" --targetstorage "$3"   # vmdata on pve-3, local-lvm on pve-1 and pve-2
}
Z=vmdata   # vm_zfs_storage_id
```

pve-1:

```bash
# pod-1 first: the least critical, and it tells how long a disk takes
move 201 pve-3 "$Z" && ssh root@<pve3_ip> qm start 201
# edge next: LAN DNS is down from the shutdown until it is up on pve-3
move 200 pve-3 "$Z" && ssh root@<pve3_ip> qm start 200
# iot: the stop hook hands the card back to the host, the CT goes to pve-2
# only moves on if 302 really stopped; a plain exit here would close the shell
if pct shutdown 302 --timeout 60 && [ "$(pct status 302)" = "status: stopped" ]; then
  vzdump 302 --mode stop --storage pbs && pvesm list pbs --vmid 302 &&   # insurance: the new dump has to be listed
  pct migrate 302 pve-2                                                      # the migrate is the way, the dump is only the fallback
else echo "302 is not stopped, stop here"; fi
```

Then the CT starts on pve-2 with the card there. `guest_nodes.iot` stays `pve-1`, so tell the play where the CT is:

```bash
cd ~/homelab/ansible
ip -br link                                                     # on pve-2: the card's name, if not iot_wifi_nic pass -e iot_wifi_nic=<name>
ansible-playbook playbooks/deploy-iot.yml --limit pve-2,iot -e iot_node=pve-2 --check --diff
ansible-playbook playbooks/deploy-iot.yml --limit pve-2,iot -e iot_node=pve-2
```

The first play installs `iw`, sets the regulatory domain, the hook and the card's lines in the CT config. If the lines were already identical nothing restarts the CT: then `ssh root@<pve2_ip> pct start 302`. Checks in [iot](iot.md#check-it).

pve-2 (CT 302 goes back to pve-1 first, which is rebuilt by now):

```bash
# only moves on if 302 really stopped; a plain exit here would close the shell
if pct shutdown 302 --timeout 60 && [ "$(pct status 302)" = "status: stopped" ]; then
  vzdump 302 --mode stop --storage pbs && pvesm list pbs --vmid 302 &&   # insurance: the new dump has to be listed
  pct migrate 302 pve-1                                                      # the migrate is the way, the dump is only the fallback
else echo "302 is not stopped, stop here"; fi
# on pve-1: the hook and the card's lines come with deploy-iot (the default iot_node is pve-1)
cd ~/homelab/ansible && ansible-playbook playbooks/deploy-iot.yml --limit pve-1,iot
# then, if the play did not restart it
ssh root@<pve1_ip> pct start 302

# the routing peer: VPN down from here
move 202 pve-3 "$Z" && ssh root@<pve3_ip> qm start 202
# the NetBird VM
move 250 pve-3 "$Z" && ssh root@<pve3_ip> qm start 250
```

- Edge: all LAN DNS is down while it is off, because `dns_ip` is the only DNS server the router hands out ([ADR 0010](adr/0010-lan-dns-on-a-service-ip.md)). Expect the shutdown, the copy and the start, so roughly 5 minutes (tim checks with the pod-1 timing), accepted. The service IP follows the VM on its own, `dns_ip_host` stays `edge`. Cached answers on clients carry some devices through. Every Traefik route and every Authentik login is down for the same time. The same gap again when edge goes back
- NetBird: VPN clients can't reach the LAN while pod-2 is off (it is the only routing peer). Whether already connected clients keep their tunnels while the NetBird VM is off: tim checks. Plan for a VPN outage from the pod-2 shutdown until the NetBird VM is up on pve-3, minutes, not hours. `dns-relay` on pod-2 is down too, so VPN clients have no DNS then. Gatus, Prometheus and Grafana run on pod-2, so there is no monitoring and no alert until pod-2 is back
- Each moved guest: `qm config <vmid>` on pve-3 shows the same MAC (the DHCP pins hold), the guest answers on its IP, Gatus is green for it
- The tofu `guest_nodes` entries stay as they are, `iot_node` follows them. Read-only plans work, applies don't: [tofu/README.md](../tofu/README.md#parked-guests). No `deploy-authentik.yml` while pod-1 is parked
- **Checkpoint:** `qm list` and `pct list` on the node show nothing running, the moved guests run on their target node, the edge dump is in PBS (`proxmox-backup-client snapshot list vm/<vmid> --repository backup@pbs@<pve3_ip>:homelab`, or the PBS UI)
- **Rollback:** a moved guest goes back with `qm migrate <vmid> <node> --targetstorage local-lvm` (CT: `pct migrate`) and a start. Nothing on the node is touched yet

**Phase 2, rebuild (the node is empty, no way back from the delnode on)**

1. Shut the node down. On pve-3 (or the other remaining node):

   ```bash
   pvecm status                                  # quorate, the node offline, 2 of 3 votes
   cp -a /etc/pve/nodes/<node> /root/<node>-node-backup      # host.fw, and lxc/302.conf on pve-1
   pvecm delnode <node>
   rm -r /etc/pve/nodes/<node>
   pvecm status                                  # 2 nodes, quorate
   ```

   - `/root/<node>-node-backup` is a copy of what phase 0 saved: it goes off the box too
2. The cluster still holds the old node's SSH trust. Before the new install joins, on pve-3:

   ```bash
   grep -n 'root@<node>' /etc/pve/priv/authorized_keys     # the old root key: delete that line
   grep -n '<node>' /etc/pve/priv/known_hosts              # the HostKeyAlias entries: they match while the old host keys are restored, else delete the line
   ```

3. Wipe and install as in [bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top), with these differences:
   - Partition by hand, no guided install: the ESP, an ext4 `/boot`, one LUKS2 volume with volume group `pve` on it: root and swap as logical volumes, the rest a thin pool `pve/data` (`local-lvm`). The shared `storage.cfg` expects those two names. The sizes come from `lsblk.txt` and `vgs.txt` taken in phase 0. Create the pool with `lvcreate --type thin-pool -l 95%FREE -n data pve`, the rest stays free for the pool's metadata spare
   - Hostname `pve-1` or `pve-2`, `/etc/hosts` and `/etc/network/interfaces` from the backup (`pve1_ip` / `pve2_ip`, `lan_bridge`, `gateway_ip`), the old `ssh_host_*` files back into `/etc/ssh`, so the other nodes' known hosts don't change
   - The pool disk and bay steps don't apply
   - The PVE repo and major version as pve-3 (`pveversion -v` there, compare with `pve.txt`)
   - The Secure Boot, TPM2 and BIOS password steps as written there, the header backups copied off the box and then deleted from it. Reboot: the disks must unlock without a prompt. This is the checkpoint, no join before it
4. Join the cluster with the same name and IP, over SSH as in the bootstrap step (`pvecm add <pve3_ip> --use_ssh`; the root account has 2FA, and the new node's root key has to be in the cluster's `authorized_keys` first, the bootstrap step says how). The token for OpenTofu, the `pbs` storage, users and firewall options come with the cluster config, nothing in the vault changes
   - If the node's certificate or the SSH trust looks off after the join: `pvecm updatecerts` on the node
   - **Checkpoint:** `pvecm status` shows 3 nodes, quorate. `ssh -o BatchMode=yes root@<node ip> true` works both ways. `pvesm status` shows `local-lvm` on the node
- **Rollback:** before the delnode, power the node on and migrate the guests back, nothing is lost. After the delnode and before the wipe, the old install still boots but still believes it is in the cluster: boot it with the network cable unplugged, remove its cluster config as in the pve-3 swap ([new-hardware](#replace-pve-3-the-swap), step 5 of phase B), and only then plug it in and join it as it was. Plugged in too early it fights the cluster over its name and IP. After the wipe there is no old install: the forward path is the only way, with the guests on pve-3 and pve-2 and the dumps in PBS. If the TPM unlock never works, the passphrase slot unlocks every volume by hand and the troubleshooting line in bootstrap applies. A TPM that refuses to unlock after a firmware or Secure Boot change means a walk to the box ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md))

**Phase 3, host config and guests back**

Order matters: node_exporter first, `deploy-pve-thinpool.yml` asserts that Debian's node_exporter and its `/etc/default` file exist.

```bash
# on the node
apt install prometheus-node-exporter
cp /root/enc/etc/default/prometheus-node-exporter /etc/default/   # from the unpacked etc.tgz (etc/default/...), the listen address
systemctl restart prometheus-node-exporter

cd ~/homelab/ansible
ansible-playbook playbooks/deploy-pve-firewall.yml -l <node> --check --diff    # host.fw went with the node dir
ansible-playbook playbooks/deploy-login-notify.yml -l <node>
ansible-playbook playbooks/journald.yml -l <node>
ansible-playbook playbooks/login-banner.yml -l <node>
ansible-playbook playbooks/deploy-pve-thinpool.yml -l <node>
```

- Run each play with `--check --diff` first, then without. Prometheus scrapes the node IP, the PVE `pbs` storage needs nothing
- The guests back, shut down first, one at a time, with `move` from the other node (define it there too, target storage `local-lvm`), by IP. Edge is the DNS gap again, so it goes first or last as suits the hour:

  ```bash
  ssh root@<pve3_ip> 'qm shutdown 200 --timeout 180 && [ "$(qm status 200)" = "status: stopped" ] && qm migrate 200 pve-1 --targetstorage local-lvm' && ssh root@<pve1_ip> qm start 200
  ```

- CT 302 is not part of this on pve-1: it runs on pve-2 until pve-2's own phase 1 (above). Afterwards it is on pve-1 and `guest_nodes.iot` is true again
- AIDE: a new baseline for the node, the hash goes to Semaphore through Syncthing, so check it arrived before Semaphore's next `aide` run:

  ```bash
  ansible-playbook playbooks/aide.yml -l <node>
  ```

- The pod VMs, edge and NetBird kept their AIDE baselines on their own disks. If the next `aide` run reports a diff for a moved guest, look at it, then `aide-accept.yml` (pod VMs, NetBird) or `../nixos/aide-accept.sh edge`
- **Rollback:** a guest that doesn't come up on the rebuilt node migrates back to pve-3 (`--targetstorage vmdata`) and runs there. The rebuilt node can stay empty until it is fixed

**Phase 4, checks and cleanup**

- Gatus: every check green. `pvecm status`: 3 nodes, quorate. `qm list` / `pct list` on every node match `guest_nodes` and nothing is left on pve-3 or pve-2 that belongs elsewhere
- `cd ~/homelab/tofu && tofu plan` (default endpoint again). Expected on the rebuilt node: one create, `proxmox_download_file.debian["<node>"]`, because the new install has no Debian image yet. Apply only that: `tofu apply -target='proxmox_download_file.debian["<node>"]'`. Any other diff is a guest on the wrong node or a changed config: fix the guest, don't apply ([ADR 0005](adr/0005-prevent-destroy-on-stateful-vms.md))
- A PBS snapshot of each pod VM from after the move, then the dump of 200 or 250 may be removed from PBS
- Semaphore schedules back on, ntfy unmuted
- Next node: repeat from phase 0. ctl-1 is not part of this, it has no TPM ([ADR 0046](adr/0046-full-disk-encryption-with-tpm2-and-secure-boot.md))
