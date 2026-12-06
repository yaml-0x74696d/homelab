# virtiofs tests

The 15 checks that decide whether pod-3's data can sit on virtiofs ([ADR 0053](adr/0053-virtiofs-for-pod-3-data.md)). They run on the new pve-3 during its standalone days, before the cutover ([new-hardware](new-hardware.md#replace-pve-3-the-swap)), against a throwaway Rocky Linux 10 VM and dummy data. Each test has the commands and the pass condition. A failed one has a fallback at the end.

Not every test can run in that window:

| Test | Where it runs |
|---|---|
| 1 to 4, 6 (EXDEV part), 7 to 11, 12 (SSD part) | the throwaway VM, now |
| 5 | now (the host-write part), Samba's side after the Samba deploy |
| 12 (disk part), 13, 15 | on the real pool after the swap, with pod-3 up |
| 6 (OpenCloud part), 14 | with the OpenCloud branch, it needs the app |

Every `# check:` below is a command or flag that was written from the docs and not run.

## Setup

Dummy data on the new box (the pool and bay disks aren't in it yet): a loop-mounted ext4 file for the pool, a ZFS dataset on the NVMe pool (`vmdata`) for the bay, the same property as the real one:

```bash
truncate -s 4G /var/lib/vz/vfs-ext4.img && mkfs.ext4 -q /var/lib/vz/vfs-ext4.img
mkdir -p /mnt/vfs-test/ext4 && mount -o loop /var/lib/vz/vfs-ext4.img /mnt/vfs-test/ext4
zfs create -o mountpoint=/mnt/vfs-test/zfs -o xattr=sa <vm_zfs_pool>/vfs-test
for d in ext4 zfs; do install -d -o 102900 -g 102900 -m 0750 /mnt/vfs-test/$d/data; touch /mnt/vfs-test/$d/.pool-ok; done
apt install -y virtiofsd                       # roles/pve_virtiofs does the same
pvesh create /cluster/mapping/dir --id t-ext4 --map node=pve-3,path=/mnt/vfs-test/ext4
pvesh create /cluster/mapping/dir --id t-zfs --map node=pve-3,path=/mnt/vfs-test/zfs
```

The VM, from the Rocky 10 cloud image tofu downloaded (`<image>` is the file in `/var/lib/vz/import/`), 2 GB with a balloon floor so test 7 works:

```bash
qm create 990 --name vfs-test --memory 2048 --balloon 1024 --cores 2 --cpu host --scsihw virtio-scsi-single \
  --scsi0 <vm_zfs_storage_id>:0,import-from=/var/lib/vz/import/<image>,discard=on,iothread=1 \
  --ide2 <vm_zfs_storage_id>:cloudinit --net0 virtio,bridge=<lan_bridge> --agent 1 \
  --ipconfig0 ip=<test ip>/<lan prefix>,gw=<gateway_ip> --ciuser <admin_user> --sshkeys <public key file>
qm resize 990 scsi0 20G
qm set 990 --virtiofs0 dirid=t-ext4,cache=auto,expose-xattr=1 --virtiofs1 dirid=t-zfs,cache=auto,expose-xattr=1   # check: the option syntax
qm start 990
```

In the VM, as root (`ssh <admin_user>@<test ip>`, `sudo -i`):

```bash
dnf -y install attr podman fio
dnf -y --enablerepo=crb install epel-release && dnf -y install inotify-tools
mkdir -p /srv/t-ext4 /srv/t-zfs
cat >> /etc/fstab <<'EOF'
t-ext4 /srv/t-ext4 virtiofs context="system_u:object_r:container_file_t:s0",nofail 0 0
t-zfs  /srv/t-zfs  virtiofs context="system_u:object_r:container_file_t:s0",nofail 0 0
EOF
systemctl daemon-reload && mount /srv/t-ext4 && mount /srv/t-zfs
getenforce; findmnt -t virtiofs
groupadd -g 102900 ocdata && useradd -u 102900 -g ocdata -M -s /usr/sbin/nologin ocdata
for u in ta tb; do useradd -m $u; loginctl enable-linger $u; done
```

`ta` and `tb` are two rootless users, standing in for two apps. For tests 3 and 4 each gets its own range and the extra line for the data uid, the same two lines `podman_app` writes for a `data_uid` app:

```bash
sed -i -E '/^(ta|tb):/d' /etc/subuid /etc/subgid
n=200000
for u in ta tb; do
  echo "$u:$n:65536" >> /etc/subuid; echo "$u:$n:65536" >> /etc/subgid
  echo "$u:102900:1"  >> /etc/subuid; echo "$u:102900:1"  >> /etc/subgid
  n=$((n + 65536))
done
```

`grep -c '^ta:' /etc/subuid` has to say 2.

Clean up at the very end: `qm stop 990; qm destroy 990 --purge`, `pvesh delete /cluster/mapping/dir/t-ext4`, same for `t-zfs`, `umount /mnt/vfs-test/ext4`, `zfs destroy <vm_zfs_pool>/vfs-test`, `rm /var/lib/vz/vfs-ext4.img`.

## 1. xattrs round trip (ext4 and ZFS)

OpenCloud keeps its identity in `user.oc.*` xattrs, they must survive both ways on both filesystems.

```bash
# VM
for d in t-ext4 t-zfs; do
  touch /srv/$d/data/x1 && setfattr -n user.oc.test -v from-guest /srv/$d/data/x1
  mkdir /srv/$d/data/xd && setfattr -n user.oc.space -v dirval /srv/$d/data/xd
done
# pve-3
getfattr -d -m user.oc /mnt/vfs-test/ext4/data/x1 /mnt/vfs-test/zfs/data/x1 /mnt/vfs-test/zfs/data/xd
setfattr -n user.oc.test -v from-host /mnt/vfs-test/ext4/data/x1
# VM
getfattr -d -m user.oc /srv/t-ext4/data/x1
```

**Pass:** the host shows `user.oc.test="from-guest"` and `user.oc.space="dirval"` on both filesystems, and the guest reads back `from-host`. A value that is missing or empty on one side fails.

## 2. The `context=` mount, no AVC from rootless podman

```bash
# VM
ls -dZ /srv/t-ext4/data /srv/t-ext4/data/x1
su - ta -c 'podman run --rm -v /srv/t-ext4/data:/d docker.io/library/alpine sh -c "echo hi > /d/ctx-test && cat /d/ctx-test"'
ausearch -m AVC -ts boot
```

**Pass:** both paths show `system_u:object_r:container_file_t:s0`, the container prints `hi`, and `ausearch` says `<no matches>`. The `-v` has no `:z` or `:Z` (a relabel on the mount would fail, and it must not be attempted). A plain permission denied without an AVC is not this test's failure: the folder is owned by 102900 and the container isn't mapped onto it yet, test 3 does that.

## 3. UIDMap onto the shared data uid, EL10's podman

`UIDMap=+1000:@102900:1` instead of keep-id, with the extra subuid line. The file has to be 102900 on the host (and 2900 in the storage CT later: `pct exec 300 -- stat -c %u:%g <file>` on the real data).

```bash
# VM
su - ta -c 'podman run --rm --uidmap=+1000:@102900:1 --gidmap=+1000:@102900:1 --user 1000:1000 \
  -v /srv/t-ext4/data:/d docker.io/library/alpine sh -c "id; touch /d/map-test; ls -ln /d/map-test; cat /proc/self/uid_map"'
stat -c '%u:%g %n' /srv/t-ext4/data/map-test
# pve-3
stat -c '%u:%g %n' /mnt/vfs-test/ext4/data/map-test
# the same mapping in a quadlet: [Container] UIDMap=+1000:@102900:1 / GIDMap=+1000:@102900:1 / User=1000:1000, and in a [Pod]
```

**Pass:** `id` in the container says `uid=1000 gid=1000`, the file is `102900:102900` in the guest and on the host, and writing works. Read `/proc/self/uid_map` too:
- container uid 1000 maps to host 102900, and container 0 to the user (`ta`'s uid) or its range
- the ids in between: `podman_app` expects the `+` fill to put the user on container 0, container `k` in 1..999 on `S + k - 1` and `k` above 1000 on `S + k - 2` (`S` = the user's subuid start). The data line sorts ahead of the user's range in podman's intermediate map, which is what shifts the ids by one and then two (this was worked out from podman's source, not run). Check the exact case, Paperless' Postgres dir (container uid 70) and one id above 1000, as `ta`:

  ```bash
  S=$(awk -F: '$1=="ta" && $3==65536{print $2}' /etc/subuid)
  M='--uidmap=+1000:@102900:1 --gidmap=+1000:@102900:1'
  su - ta -c "podman run --rm $M --user 1000:1000 -v /srv/t-ext4/data:/d docker.io/library/alpine touch /d/o0 /d/o70 /d/o1001"
  su - ta -c "podman run --rm $M -v /srv/t-ext4/data:/d docker.io/library/alpine sh -c 'chown 0:0 /d/o0; chown 70:70 /d/o70; chown 1001:1001 /d/o1001'"
  stat -c '%u %n' /srv/t-ext4/data/o0 /srv/t-ext4/data/o70 /srv/t-ext4/data/o1001
  echo "expected: $(id -u ta) $((S+69)) $((S+999))"
  ```

  Expected: `o0` is `ta`'s own uid, `o70` is `S + 69` (Postgres' data dir in `paperless/database`, `podman_app_dir_owner` gives the same), `o1001` is `S + 999`. If `o70` is `S + 70` or `S + 68` the formula in `roles/podman_app/tasks/main.yml` (`podman_app_subid_shift`) and the Phase C2 step 5 chown in `new-hardware.md` are wrong, fix them before the first deploy. Then the same with `podman unshare` (`su - ta -c 'podman unshare chown 70:70 /srv/t-ext4/data/o70'`, then `stat`): that shows why the runbook uses numeric ids and not `unshare`
- a `[Pod]` with `UIDMap=` gives the same table to a container in it

If the quadlet keys `UIDMap=`/`GIDMap=` aren't accepted in `[Pod]` on this podman, that is a failure of this test (fallback: one container per app instead of a pod, or keep-id and a different uid plan).

## 4. inotify between two containers on one mount

Paperless' consume watcher has to see what OpenCloud writes, and OpenCloud's watcher what Paperless deletes: different svc users, one mount, one mapped uid.

```bash
# VM, terminal 1: a watcher as ta
su - ta -c 'podman run --rm --name w --uidmap=+1000:@102900:1 --gidmap=+1000:@102900:1 --user 1000:1000 \
  -v /srv/t-ext4/data:/d docker.io/library/alpine sh -c "apk add -q inotify-tools && inotifywait -m -r /d"'
# VM, terminal 2: a writer and deleter as tb
su - tb -c 'podman run --rm --uidmap=+1000:@102900:1 --gidmap=+1000:@102900:1 --user 1000:1000 \
  -v /srv/t-ext4/data:/d docker.io/library/alpine sh -c "echo a > /d/n1; mv /d/n1 /d/n2; rm /d/n2"'
```

**Pass:** terminal 1 prints `CREATE`, `MOVED_FROM`/`MOVED_TO` and `DELETE` for the files within a second, and the same when the writer is a plain process in the guest (`touch /srv/t-ext4/data/n3`). `inotifywait` fails to start with "Failed to watch" means the watch budget is too small: `sysctl fs.inotify.max_user_watches` (the role sets 524288).

## 5. Host-side writes, and Samba no longer shows the data

OpenCloud's own writes inside the guest raise events. A write that lands on the host side doesn't have to, so what matters is what a listing shows.

```bash
# pve-3, with the watcher of test 4 running
date +%T.%N; echo host > /mnt/vfs-test/ext4/data/h1; chown 102900:102900 /mnt/vfs-test/ext4/data/h1
# VM, right away and after 2 s
ls -ln /srv/t-ext4/data/h1; sleep 2; ls -ln /srv/t-ext4/data/h1; cat /srv/t-ext4/data/h1
```

**Pass:** the file is listed and readable in the guest within 2 seconds (`cache=auto`). The watcher may stay silent for it, that is expected and written down (it is why nothing writes to these folders from the host side in normal operation).

Samba no longer exposes the app data (after `deploy-storage.yml -l storage`, from ctl-0):

```bash
smbclient -L //<storage_ip> -U <admin_user>
ansible storage -b -a 'testparm -s --parameter-name=path'
ansible storage -b -a 'ls /srv/storage /srv/storage-bay /srv/storage-data'
```

**Pass:** the share list has `homelab`, `timemachine`, `backups` and nothing else, no path of `testparm` lies in `/srv/storage-data`, and `/srv/storage-data` isn't writable from the CT (`ansible storage -b -a 'touch /srv/storage-data/x'` fails with read-only).

## 6. A bay folder under a pool folder: the rename across mounts

OpenCloud moves every upload with `rename` out of the space root's `.oc-tmp`. A space on the bay therefore needs its root on the bay's mount, and a bay folder bound into a pool folder would fail the rename. Check what the two mounts do, with the VM's two shares standing in for the pool and the bay:

```bash
# VM
mkdir -p /srv/t-ext4/data/projects/inner /srv/t-zfs/data/space-root/.tmp
mount --bind /srv/t-zfs/data/space-root /srv/t-ext4/data/projects/inner
python3 - <<'EOF'
import os
os.makedirs('/srv/t-zfs/data/space-root/.tmp', exist_ok=True)
open('/srv/t-zfs/data/space-root/.tmp/up1', 'w').write('x')
# inside one mount: fine
os.rename('/srv/t-zfs/data/space-root/.tmp/up1', '/srv/t-zfs/data/space-root/up1')
open('/srv/t-ext4/data/projects/inner/.tmp-a', 'w').write('y')
# the same folder seen through the other mount: what does rename say
try:
    os.rename('/srv/t-ext4/data/projects/inner/up1', '/srv/t-ext4/data/projects/up1-moved')
    print('rename across the bind: ok')
except OSError as e:
    print('rename across the bind:', e)
EOF
umount /srv/t-ext4/data/projects/inner
```

**Pass:** the rename inside one share works, and the one across the bind ends in `Invalid cross-device link` (EXDEV). That confirms the rule for the layout: the `archive` and `iso` space roots live on `bay/data` as whole folders, `opencloud/spaces/archive` bound over the pool's `spaces/archive`, never a sub-folder of a pool space.

### 6b. The OpenCloud half: spaces, the move-in, a bay space

The same flow as [Phase C2 step 6](new-hardware.md#phase-c2-pod-3s-data-virtiofs), on the throwaway VM with dummy data and the test shares in place of the pool and the bay. Deploy OpenCloud there with `-e opencloud_bay_binds=false` (the VM is built from the same `apps.yml`, `container_uid` mapped onto the test `ocdata`, the Authentik login of test 14 or a local admin from `opencloud init` with `OC_EXCLUDE_RUN_SERVICES` left empty for the test).

```bash
# VM, T=/srv/t-ext4/data/opencloud (storage root), B=/srv/t-zfs/data/opencloud/spaces (bay), as svc-opencloud for podman
# 1. UI: create the spaces Media and Archive. The folders must be there, with attributes
ls -ln $T/spaces                                              # media, archive, owner 102900
getfattr -d -m user.oc $T/spaces/archive | head               # user.oc.space.* present
# 2. stop, move dummy data in
systemctl --user stop opencloud
mkdir -p /srv/t-ext4/data/import/media && dd if=/dev/urandom of=/srv/t-ext4/data/import/media/a.bin bs=1M count=20
find /srv/t-ext4/data/import/media -mindepth 1 -maxdepth 1 -exec mv -t $T/spaces/media {} +
# 3. bay space: root onto the bay folder, attributes kept, bind over the pool folder
# lines end in &&, no \ (a trailing space breaks a pasted one); empty attributes fail the check
a=$(getfattr -d -m user.oc -e hex $T/spaces/archive | grep -v '^# file') && [ -n "$a" ] &&
mkdir -p $B/archive && rsync -aHAX --numeric-ids $T/spaces/archive/ $B/archive/ &&
diff -rq $T/spaces/archive $B/archive &&
[ "$a" = "$(getfattr -d -m user.oc -e hex $B/archive | grep -v '^# file')" ] &&
echo same && rm -rf $T/spaces/archive && install -d -o 102900 -g 102900 -m 0700 $T/spaces/archive   # nothing removed unless both checks pass
# 4. start with the bind on (opencloud_bay_binds true), then in the UI: upload a file into Archive, move it into a folder,
#    delete it, restore it from the trash, upload a new version and restore the old one
systemctl --user start opencloud
podman exec opencloud grep spaces /proc/mounts                # the image has no findmnt
podman logs opencloud 2>&1 | grep -i -E "invalid cross-device|exdev|error" | head
```

**Pass:** the create-over-an-existing-folder case fails as expected (make `spaces/x` by hand, then create a space `X`: the UI shows an error), the moved Media file is listed after the start (a.bin, 20 MB, with a checksum), the Archive space shows up under its old id after the root move and takes an upload, move, trash and restore and a version without any `Invalid cross-device link` in the log, and the file of each of those lands on the bay (`ls $B/archive`). **Fail:** the Archive space is gone or empty after the start: try `opencloud posixfs scan` or `posixfs index -r` for it (check: both subcommands in 9.2.0), and if that doesn't bring it back the bay spaces stay out of OpenCloud: Samba and Jellyfin only, drop the two binds and the two folders.


## 7. Ballooning with virtiofs

Only memory hotplug is a documented problem. pod-3 uses a balloon floor, so check it.

```bash
# VM, a memory eater and a writer on virtiofs at the same time
dnf -y install stress-ng
fio --name=w --directory=/srv/t-zfs/data --rw=randrw --size=1G --bs=64k --time_based --runtime=300 --ioengine=libaio --direct=0 &
stress-ng --vm 1 --vm-bytes 1500M --timeout 120s
# pve-3, meanwhile
qm monitor 990 <<< 'info balloon'; qm status 990 --verbose | grep -E 'balloon|mem'
# VM, afterwards
dmesg | grep -iE 'virtiofs|fuse|I/O error|hung task'; wait
```

**Pass:** fio finishes without errors, the VM shows no `hung task` or I/O error, the balloon value moves on the host and back. Fallback: `balloon = 0` for pod-3 in `tofu/locals.tf`.

## 8. A backup or snapshot of the VM with virtiofs attached

pod-3 is backed up per file (ADR 0013), but a `vzdump` by hand or a snapshot must not leave it hung.

```bash
# pve-3
qm snapshot 990 s1
vzdump 990 --mode snapshot --storage local --compress zstd; echo rc=$?
qm status 990; ssh <admin_user>@<test ip> 'ls /srv/t-ext4/data | head -3'
```

**Pass:** whichever way it goes, it is known and the VM stays usable afterwards. The expected result is an error for the snapshot (not supported with virtiofs) and either a refused or a working `vzdump`. A VM that hangs after the attempt fails, and `vzdump` must then be avoided for pod-3 (write it into [security](security.md) accepted risks, they are already there).

## 9. virtiofsd killed on purpose

```bash
# pve-3
pgrep -af 'virtiofsd.*t-ext4'; pkill -f 'virtiofsd.*t-ext4'
# VM
timeout 10 ls /srv/t-ext4/data; echo rc=$?        # hangs or errors
# pve-3, recovery
qm stop 990 && qm start 990
# VM
ls /srv/t-ext4/data | head -3; getfattr -d -m user.oc /srv/t-ext4/data/x1
```

**Pass:** the `ls` hangs or fails (so the failure is real), `qm stop` and `qm start` bring the mount back, the files and xattrs are intact. The steps are in [troubleshooting](troubleshooting.md). A plain guest reboot not being enough is part of the finding: try `reboot` once and note whether the mount comes back.

## 10. A disk missing at boot: stub dir, apps wait, no data loss

```bash
# pve-3: the stub dir as roles/pve_virtiofs makes it (a second mount of / shows what lies under the mount)
mkdir -p /run/vfs-root && mount --bind / /run/vfs-root
mkdir -p /run/vfs-root/mnt/vfs-test/ext4 && umount /run/vfs-root
qm stop 990 && umount /mnt/vfs-test/ext4 && ls -la /mnt/vfs-test/ext4          # an empty, root-owned stub
qm start 990
# VM: the gate lines of a podman_app container, as a user unit
mkdir -p ~ta/.config/systemd/user && cat > ~ta/.config/systemd/user/gate-test.service <<'EOF'
[Service]
ExecStartPre=/usr/bin/findmnt -t virtiofs /srv/t-ext4
ExecStartPre=/usr/bin/test -e /srv/t-ext4/.pool-ok
ExecStart=/usr/bin/sleep infinity
Restart=on-failure
RestartSec=5s
EOF
chown -R ta: ~ta/.config
su - ta -c 'XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user daemon-reload && XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user start --no-block gate-test; sleep 12; XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user status gate-test | head -5'
# pve-3: the disk comes back
qm stop 990; mount -o loop /var/lib/vz/vfs-ext4.img /mnt/vfs-test/ext4; qm start 990
# VM
su - ta -c 'XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user status gate-test | head -5'
```

**Pass:** with the stub the VM boots, `findmnt` succeeds and the marker check fails, the unit never reaches `active` (it sits in `activating (auto-restart)`), nothing is written to the stub (`ls -la /mnt/vfs-test/ext4` on the host stays empty). After the disk is back and the VM was stopped and started, the unit becomes `active` and the old data is there. This is the rule that OpenCloud must never start on an empty root.

## 11. The pool backup keeps `user.oc.*`

The storage CT pushes the pool with the PBS client; a restore has to bring the xattrs back.

```bash
# pve-3, a test repository: the real datastore with a test group, or the client against a scratch PBS (check: the flags below)
export PBS_REPOSITORY=<backup user>@<pve3 host>:<datastore> PBS_PASSWORD=<token secret>
getfattr -d -m user.oc -R /mnt/vfs-test/zfs/data > /tmp/before.txt
proxmox-backup-client backup t.pxar:/mnt/vfs-test/zfs/data --backup-id vfs-test --change-detection-mode metadata
mkdir /tmp/restore && proxmox-backup-client restore host/vfs-test/<time> t.pxar /tmp/restore
getfattr -d -m user.oc -R /tmp/restore | sed 's#/tmp/restore#/mnt/vfs-test/zfs/data#' > /tmp/after.txt
diff /tmp/before.txt /tmp/after.txt && echo identical
proxmox-backup-client forget host/vfs-test/<time>
```

**Pass:** `identical` (the client keeps xattrs by default, run it with the exact options of `roles/pbs`). Restoring the pool without the matching OpenCloud state needs `posixfs index` or a scan, that belongs to the OpenCloud runbook.

## 12. Jellyfin-style reads on `cache=auto`

Several sequential streams must not stutter. Compare virtiofs with the host, and `cache=auto` with `cache=never`.

```bash
# VM, a 4 GB file and four readers
dd if=/dev/urandom of=/srv/t-zfs/data/big bs=1M count=4096 status=none && sync
echo 3 > /proc/sys/vm/drop_caches
for i in 1 2 3 4; do (dd if=/srv/t-zfs/data/big of=/dev/null bs=1M skip=$((i * 800)) count=800 2>&1 | tail -1) & done; wait
# pve-3, the same without the VM
echo 3 > /proc/sys/vm/drop_caches
for i in 1 2 3 4; do (dd if=/mnt/vfs-test/zfs/data/big of=/dev/null bs=1M skip=$((i * 800)) count=800 2>&1 | tail -1) & done; wait
# cache=never: qm set 990 --virtiofs1 dirid=t-zfs,cache=never,expose-xattr=1, qm stop/start, repeat the guest run
```

**Pass (SSD):** each of the four streams in the guest reaches at least 70 percent of the same stream on the host, and no stream is under 40 MB/s (a 4K remux is about 10 MB/s). `cache=never` is only kept if `auto` shows stale listings in test 5, it may be slower. The same run on the real pool, spun-up disks and cold cache, is the real answer and runs after the swap (a stream that stutters on the HDD while a second one reads is the fail condition: raise `pool_read_ahead_kb`).

## 13. Time to take in the real media (checksum read)

OpenCloud reads every file once to compute its checksums. On the real pool, with the media in place after Phase C2:

```bash
# pod-3 (or the VM with the pool attached)
cd /srv/data/opencloud/spaces/media && time (find . -type f -print0 | xargs -0 -P2 -n50 sha1sum > /dev/null)
du -sh /srv/data/opencloud/spaces/media
```

**Pass:** the time is below what the household can live with: size divided by the measured rate is under 12 hours, and nothing else (Paperless, Immich) stalls meanwhile. The OpenCloud scan is then run once during a quiet night, with `auto_update: false` and the apps' timers away from it. The real scan is measured again in the OpenCloud branch.

## 14. Login, role mapping, sharing (OpenCloud branch)

Needs the app and the Authentik provider ([apps.md](apps.md#opencloud)). Two test users, `t-admin` in the Authentik group `opencloud-admins` and `t-user` in `opencloud-users`, and one `t-none` in neither.

```bash
# 1. log in as t-admin in a private window: the account is created, the role is Admin (Settings, account)
# 2. t-user: log in, role User, no Admin menu. t-none: login is refused (the log says no role mapping matched)
podman logs opencloud 2>&1 | grep -i -E "role|claim" | tail
# 3. t-admin shares the Scans space with t-user as Can View: only then is it in t-user's list. t-user can't upload there
# 4. the claim itself, to see what authentik sends (token from the browser's network tab, userinfo request):
curl -s -H "Authorization: Bearer <token>" https://auth.<domain>/application/o/userinfo/ | grep -o '"roles":[^]]*]'
# 5. an app token (account menu, Manage account, App tokens) and a WebDAV listing with it
curl -s -u t-admin:<app token> -X PROPFIND -H 'Depth: 1' https://drive.<domain>/remote.php/dav/spaces/<space id>/ | head
```

**Pass:** `t-admin` is created on the first login with the Admin role, `t-user` has User and sees a space only after it was shared, `t-none` gets no access, the userinfo carries `"roles"` with the mapped value, and the PROPFIND with the app token lists the space (a wrong token gives 401). Fail: no `roles` claim: the scope mapping isn't on the provider or `roles` is missing from `opencloud_oidc_scopes`. Login loops or a blank page: the CSP (`apps/opencloud/config/csp.yaml.j2`) doesn't name the Authentik host, see the browser console.

## 15. Spin-down with everything running

The disks have to stay asleep when nothing reads. On the real pool after the swap, pod-3 up with all apps:

```bash
# pve-3, nothing touching the disks (no browsing, no scan, outside the backup window)
for i in $(seq 1 20); do date +%T; hdparm -C /dev/disk/by-id/<pool disk id> /dev/disk/by-id/<bay disk 1 id> /dev/disk/by-id/<bay disk 2 id> | grep state; sleep 60; done
```

**Pass:** each disk reports `standby` for at least 10 consecutive minutes after the idle time (`pool_spindown_minutes`). If a disk wakes, find the reader (`lsof +D /mnt/storage/pool/data`, `iotop -oPa`, `blktrace`): the usual ones are Paperless' polling (`paperless_consumer_polling`), a Jellyfin scheduled scan, OpenCloud's scan at start, and smartd (`standby` in `pool_smartd_devicescan`).

## When one fails

- Test 1 or 2 fail: virtiofs can't carry OpenCloud's metadata or the labels. Fallback: CIFS stays (`cifs:` is still in `podman_app`), OpenCloud waits
- Test 3 fails: another uid plan (bindfs views or idmapped mounts, see the design notes), or keep-id with the data owned by the svc user of each app
- Test 4 or 5 fail: `cache=never` on that mapping, or Paperless polling (`paperless_consumer_polling`) and a restart-time scan for OpenCloud
- Test 7 fails: `balloon = 0` for pod-3
- Test 10 fails: the gate or the stub is wrong, don't deploy the apps on pod-3 until it passes
