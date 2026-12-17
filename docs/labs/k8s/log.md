# Lab log

Every step of the lab in order: the command, its output, and what it showed. Commands and outputs are tidied up for reading; every value (names, numbers, times) comes from the run. The raw captures are in [outputs/](outputs/). Summary in [README.md](README.md), the rebuild steps in [guide.md](guide.md).

## Part 0 to 4: subnet, VMs, nodes, control plane

### Before the lab

A short k3s test on a sandbox VM gave a first RAM number to compare against. Then a check of pve-3 before any SDN change.

> **Finding:** k3s v1.37.3 with `--cluster-init --disable servicelb` used +774 MB after 19 min, the pods 80 MiB. The unit's MemoryCurrent (1.77 GiB) includes page cache, so it overstates.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# grep -n 'interfaces.d' /etc/network/interfaces
16:source /etc/network/interfaces.d/*
root@pve-3:~# pveversion -v | grep -E 'ifupdown2|libpve-network-perl'
ifupdown2: 3.3.0-1+pmx14
libpve-network-perl: 1.6.15
root@pve-3:~# pvesh get /cluster/sdn/zones
root@pve-3:~# sysctl net.ipv4.ip_forward
net.ipv4.ip_forward = 0
```

> **Finding:** no SDN zones yet, 23 GB RAM available. `ip_forward` is 0, to check again after the subnet with SNAT is applied.

### Part 0: the subnet

A simple SDN zone on pve-3 with one VNet and the lab subnet 10.10.0.0/24, pve-3 as gateway, SNAT out to the LAN.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# pvesh create /cluster/sdn/zones --type simple --zone k8slab --nodes pve-3 --ipam pve
root@pve-3:~# pvesh create /cluster/sdn/vnets --vnet k8s --zone k8slab
root@pve-3:~# pvesh create /cluster/sdn/vnets/k8s/subnets --subnet 10.10.0.0/24 --type subnet \
    --gateway 10.10.0.1 --snat 1
root@pve-3:~# pvesh set /cluster/sdn
root@pve-3:~# ip -br addr show k8s
k8s              UNKNOWN        10.10.0.1/24
root@pve-3:~# sysctl net.ipv4.ip_forward
net.ipv4.ip_forward = 0
```

> **Finding:** UNKNOWN is normal for a bridge with no ports yet. `ip_forward` is still 0 five seconds after the apply.

> **Finding:** the apply reloads the network config on all three cluster nodes (pve-1, pve-2, pve-3), even with the zone limited to pve-3. Harmless here (ifreload, no link drop seen), but worth knowing before an apply on a busy cluster.

### SNAT does not load

<sub>bash · pve-3</sub>
```console
root@pve-3:~# cat /etc/network/interfaces.d/sdn
...
	address 10.10.0.1/24
	post-up iptables -t nat -A POSTROUTING -s 10.10.0.0/24 -o vmbr0 -j SNAT --to-source .103
	...
	ip-forward on
...
root@pve-3:~# iptables -t nat -S
iptables v1.8.11 (legacy): can't initialize iptables table 'nat': Table does not exist
```

> **Finding:** the file also has a raw `CT --zone 1` rule for `fwbr+`. SNAT is not active: the post-up hook runs the legacy iptables, which has no nat table on this host. The rule never loaded and ifreload didn't complain.

> **Finding:** `ip-forward on` is per interface (`net.ipv4.conf.k8s.forwarding`). The global `ip_forward` stays 0.

Next, the iptables backend, forwarding per interface and the loaded modules.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# update-alternatives --display iptables
...
  link currently points to /usr/sbin/iptables-legacy
...
root@pve-3:~# sysctl net.ipv4.conf.k8s.forwarding net.ipv4.conf.vmbr0.forwarding
net.ipv4.conf.k8s.forwarding = 1
net.ipv4.conf.vmbr0.forwarding = 1
root@pve-3:~# lsmod | grep -E '^(ip_tables|iptable|nf_tables)'
...
nf_tables             ...  641 nft_compat,...
ip_tables             ...  iptable_filter,iptable_raw
root@pve-3:~# nft list tables
root@pve-3:~# modprobe -n -v iptable_nat
FATAL: Module iptable_nat not found in directory /lib/modules/7.0.14-31-pve
```

> **Finding:** forwarding is 1 on both `k8s` and `vmbr0`, so the global `ip_forward = 0` doesn't matter. No `iptable_nat` loaded, `nft list tables` prints nothing. Only the SNAT is missing.

> **Finding:** all three nodes use `xtables-legacy-multi`, set with an explicit `update-alternatives --set` at install time. No modprobe.d block. pve-1/2 run kernel 7.0.14-26-pve with `iptable_nat` present, pve-3 runs 7.0.14-31-pve where `/lib/modules/<kver>/kernel/net/ipv4/netfilter/` doesn't exist at all. So SNAT would work on pve-1/2.

> **Finding:** the PVE docs (chapter-pvesdn, 9.3) describe SNAT only as "traffic of the subnet that leaves through an uplink gets the address of the uplink", no backend named. The connection tracking section says "This needs the proxmox-firewall package on the nodes, even if the nftables-based firewall is not used". The generated sdn file shows it's an iptables post-up hook.

### The real cause: a removed kernel

<sub>bash · pve-3</sub>
```console
root@pve-3:~# find /lib/modules/7.0.14-31-pve
find: '/lib/modules/7.0.14-31-pve': No such file or directory
root@pve-3:~# ls /boot/config-7.0.14-31-pve
ls: cannot access '/boot/config-7.0.14-31-pve': No such file or directory
root@pve-3:~# ls /lib/modules
6.12.117+deb13  6.12.118+deb13  7.0.14-33-pve
root@pve-3:~# dpkg -l 'proxmox-kernel-7.0.14-31*' | grep ^rc
rc  proxmox-kernel-7.0.14-31-pve-signed  ...
root@pve-3:~# proxmox-boot-tool kernel list
Manually selected kernels:
None.

Automatically selected kernels:
...
7.0.14-33-pve
root@pve-3:~# grep -B4 'Remove: proxmox-kernel-7.0.14-31' /var/log/apt/history.log
...
Commandline: apt-get ... dist-upgrade --auto-remove
...
Remove: proxmox-kernel-7.0.14-31-pve-signed...
```

> **Finding:** pve-3 runs a kernel whose files are gone, so no module that isn't loaded yet can load. filter and raw were loaded at boot, nat never was. Not an SDN or iptables problem. The 6.12 kernels are installer leftovers. proxmox-firewall 1.2.7 is installed.

> **Finding:** the apt run is the Ansible update role (`roles/update/tasks/main.yml`, apt `upgrade: dist` + `autoremove: true`). It installed -33 and removed -31 while -31 was still running, and pve-3 was never rebooted. The chain: autoremove → running kernel's modules deleted → no new modules load → SDN SNAT hook fails silently.

> **Fix:** reboot pve-3 into -33. The update role must not leave a node running a removed kernel (open in the repo).

> **Finding:** the TPM2 token on the system disk is sealed to PCR 7 only (`tpm2-hash-pcrs: 7`), so a kernel change doesn't break the unlock and no screen is needed. All crypttab entries use `tpm2-device=auto`.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# reboot
```

Reboot at about 17:20.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# uname -r
7.0.14-33-pve
root@pve-3:~# systemctl is-active networking chrony
active
active
root@pve-3:~# pvecm status | grep Quorate
Quorate:          Yes
root@pve-3:~# iptables -t nat -S POSTROUTING
...
-A POSTROUTING -s 10.10.0.0/24 -o vmbr0 -j SNAT --to-source .103
```

> **Fix:** `/lib/modules/7.0.14-33-pve` is present and the SNAT rule is in. The unlock went through without a screen (PCR 7). SDN SNAT works as shipped once the node runs a kernel with its modules.

> **Finding:** the other lab VMs on pve-3 (an old k3s sandbox, a Patroni lab, older templates) stay off to free RAM for the k8s VMs.

### Part 1: the VMs

Three linked clones of a cloud-init template, on the new VNet, 4 GB RAM without ballooning, 30 GB disk.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# for i in 1 2 3; do id=$((180+i)); qm clone 9001 $id --name k8s-$i && \
    qm set $id --memory 4096 --balloon 0 --net0 virtio,bridge=k8s,firewall=0 \
    --ipconfig0 ip=10.10.0.1$i/24,gw=10.10.0.1 --nameserver .1 && \
    qm disk resize $id scsi0 30G; done
create full clone of drive ide2 (vmdata:vm-9001-cloudinit)
create linked clone of drive scsi0 (vmdata:base-9001-disk-0)
...
root@pve-3:~# qm list | grep k8s
       181 k8s-1                stopped    4096              30.00 0
       182 k8s-2                stopped    4096              30.00 0
       183 k8s-3                stopped    4096              30.00 0
```

> **Finding:** about 18 s for all three. A linked clone still copies the cloud-init drive in full (it's per-VM data), only the system disk is linked.

### Part 0: the router route

A static route on the router sends the lab subnet to pve-3: network 10.10.0.0, mask 255.255.255.0, gateway .103, active.

### Part 1: start and reach test

<sub>bash · pve-3</sub>
```console
root@pve-3:~# for id in 181 182 183; do qm start $id; done
generating cloud-init ISO
generating cloud-init ISO
generating cloud-init ISO
```

Then a ping from ctl-0, through the router route.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ping -c1 10.10.0.11
...
From .1 icmp_seq=1 Redirect Host(New nexthop: .103)
...
--- 10.10.0.11 ping statistics ---
1 packets transmitted, 0 received, ...
```

> **Finding:** .12 and .13 answer (0.4-2.5 ms, so the route works). .11 (k8s-1) doesn't, also on a second try about 25 s later.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# ping -c1 10.10.0.11
64 bytes from 10.10.0.11: icmp_seq=1 ... time=0.2 ms
...
root@pve-3:~# ip neigh show dev k8s
10.10.0.11 lladdr ... REACHABLE
10.10.0.12 lladdr ... REACHABLE
10.10.0.13 lladdr ... REACHABLE
```

> **Finding:** the VM itself is fine. net0 and ipconfig0 match the others.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ip route get 10.10.0.11
10.10.0.11 via .1 dev ... src .2 ...
tim@ctl-0:~$ sysctl net.ipv4.conf.all.accept_redirects net.ipv4.conf.default.accept_redirects
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.default.accept_redirects = 0
```

> **Finding:** the router route hairpins. ctl-0 sends to the router (its default gateway). The router sees pve-3 on the same LAN and answers with an ICMP redirect ("go to .103 directly"), and only sometimes forwards as well. ctl-0 ignores redirects, which is correct hardening, so it always goes through the router. The router route alone is not reliable for LAN clients.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ sudo ip route add 10.10.0.0/24 via .103
```

> **Fix:** with a route on the client, .11, .12 and .13 all answer (0.4-0.7 ms). LAN clients that need the lab get their own route to pve-3, stored in NetworkManager on ctl-0 and ctl-1 (ping .11 from ctl-1: 1.2 ms). The redirect hardening stays.

> **Decision:** the router route stays as a fallback for other devices.

ssh names on ctl-0 and ctl-1: `Host k8s-N`, `HostName 10.10.0.1N`, `User <user>` in `~/.ssh/config`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh k8s-1 hostname
** WARNING: connection is not using a post-quantum key exchange algorithm.
...
k8s-1
```

> **Finding:** cloud-init set the hostname. Rocky 9's OpenSSH (8.7 + RHEL crypto policy) offers no PQ key exchange, the newer client on ctl-0 flags it. Harmless for the lab.

### Rename k8s-N to kube-N

Done before the first upgrade. cloud-init takes the VM name as hostname. Older steps above keep the old names.

<sub>bash · pve-3, fish · ctl-0</sub>
```console
root@pve-3:~# for n in 1 2 3; do qm set 18$n --name kube-$n; done
update VM 181: -name kube-1
update VM 182: -name kube-2
update VM 183: -name kube-3
tim@ctl-0:~$ sed -i "s/^Host k8s-/Host kube-/" ~/.ssh/config
```

The sed runs on ctl-1 too.

> **Finding (expected):** the name is part of the cloud-init user-data, so the instance id changes and cloud-init runs as a new instance on the next boot. New hostname, but also new ssh host keys. Old known_hosts entries for 10.10.0.11-13 have to go (`ssh-keygen -R`), after the reboot.

### Decision: node OS

> **Decision:** AlmaLinux 10 v2 build for the lab (SELinux + firewalld, the Red Hat path). Round 7 repeats the winner on Debian 13, and the production OS is decided by that measurement. Trigger: Rocky 9 active support ends 2027-05-31 (security to 2032-05-31). Rocky 10 and RHEL 10 need x86-64-v3, pve-1/2 only do v2, so Rocky 10 is out for nodes there. Options were Rocky 9, AlmaLinux 10 v2 and Debian 13.

Rebuild: a new template 9003 from the Alma 10 v2 cloud image, VMs 181-183 destroyed and re-cloned from it before any upgrade, same IDs, names, IPs.

### Part 1 again: AlmaLinux 10 v2 template and VMs

The repo `https://repo.almalinux.org/almalinux/10/cloud/x86_64_v2/images/` has GenericCloud 10.3 builds 20261116.0 and 20261207.0, each as default (XFS) and `-ext4`, plus `latest` links. The dated XFS build keeps the guide reproducible and matches RHEL's default.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# cd /var/lib/vz/template/iso/
root@pve-3:/var/lib/vz/template/iso# sha256sum -c alma10v2.sha256
AlmaLinux-10-GenericCloud-10.3-20261207.0.x86_64_v2.qcow2: OK
```

sha256 `877de4a3c1d95784b030f5f0314cdb2e20306434bfa2f7d9eb40533e26bea5fe`.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm create 9003 --name alma10v2-tmpl --cores 2 --cpu x86-64-v2-AES --memory 2048 --balloon 0 \
    --ostype l26 --scsihw virtio-scsi-single --net0 virtio,bridge=vmbr0,firewall=0 \
    --serial0 socket --agent enabled=1 --onboot 0
root@pve-3:~# qm set 9003 --scsi0 vmdata:0,import-from=<img>,iothread=1,discard=on,ssd=1
...
root@pve-3:~# qm set 9003 --ide2 vmdata:cloudinit --boot order=scsi0 --ciuser <user> \
    --sshkeys /root/lab.pub --ciupgrade 0
...
root@pve-3:~# qm template 9003
root@pve-3:~# qm config 9003 | grep -E '^(scsi0|template)'
scsi0: vmdata:base-9003-disk-0 ... size=10G
template: 1
```

> **Finding:** the Alma cloud image is 10 GB virtual (Rocky's was smaller). The clones get resized to 30 GB anyway.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm stop 181; qm destroy 181 --purge; qm clone 9003 181 --name kube-1
...
root@pve-3:~# qm list | grep kube
       181 kube-1               running    4096              30.00 ...
       182 kube-2               running    4096              30.00 ...
       183 kube-3               running    4096              30.00 ...
```

Same for 182 and 183, with the same `qm set` and resize as before, then started.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh-keygen -R 10.10.0.11
...
tim@ctl-0:~$ ssh -o StrictHostKeyChecking=accept-new kube-1 'hostname; grep PRETTY_NAME /etc/os-release'
...
kube-1
PRETTY_NAME="AlmaLinux 10.3 (Mauve Lion)"
```

> **Finding:** same for kube-2 and kube-3, on ctl-0 and ctl-1. The post-quantum ssh warning from Rocky 9 is gone on Alma 10 (newer OpenSSH offers a PQ key exchange).

### Part 2: upgrade

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3; ssh $h 'sudo dnf -y -q upgrade && sudo systemctl reboot'; end
```

> **Finding:** one node after another, 378 s for all three. Per node: kernel 6.12.0-264.25.1.el10_3 newly installed, glibc 2.39-147, openssl 3.5.10, glib2, libzstd, kernel-tools upgraded. All packages carry the `x86_64_v2` arch tag.

Baseline after the reboot ([outputs/01](outputs/01-node-baseline.txt)): kernel, SELinux, firewalld, swap lines, cgroup fs, RAM.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h 'echo "== $(hostname) $(uname -r)"; getenforce; systemctl is-active firewalld
        swapon --noheadings | wc -l; stat -fc %T /sys/fs/cgroup
        free -m | awk "/^Mem/ {print \"used \" \$3 \" MB, available \" \$7 \" MB\"}"'
end
== kube-1 6.12.0-264.25.1.el10_3.x86_64_v2
Enforcing
inactive
0
cgroup2fs
used 391 MB, available 3518 MB
== kube-2 6.12.0-264.25.1.el10_3.x86_64_v2
Enforcing
inactive
0
cgroup2fs
used 388 MB, available 3521 MB
== kube-3 6.12.0-264.25.1.el10_3.x86_64_v2
Enforcing
inactive
0
cgroup2fs
used 419 MB, available 3490 MB
```

> **Finding:** firewalld is not set up in the cloud image, no swap. This is round 0, the bare OS.

### Part 2: the homelab VM config by hand

The same login banner and sysctl hardening the homelab VMs get, as plain files plus an `install.sh`. EPEL is added for fastfetch, the lab's only extra repo besides the Kubernetes ones.

> **Decision:** login banner + vm_base sysctl hardening. Not taken: the hardened package set, and dnf-automatic (it would change packages mid-round and blur the numbers).

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    scp -r node-files $h:/tmp/
    ssh $h 'sudo bash /tmp/node-files/install.sh'
end
...
kube-1: done
...
kube-2: done
...
kube-3: done
tim@kube-1:~$ sysctl net.ipv4.conf.all.rp_filter net.ipv6.conf.all.disable_ipv6
net.ipv4.conf.all.rp_filter = 1
net.ipv6.conf.all.disable_ipv6 = 1
tim@kube-1:~$ ls -Z /etc/systemd/system/login-status.service
...:object_r:systemd_unit_file_t:s0 /etc/systemd/system/login-status.service
tim@kube-1:~$ systemctl is-enabled login-status.timer
enabled
```

> **Finding:** on login kube-1 shows the fastfetch banner: AlmaLinux 10.3, Memory 484 MiB / 3.82 GiB, xfs root 28.74 GiB, eth0 10.10.0.11/24, Failed units none, Updates none, SELinux Enforcing.

> **Finding:** `install` creates new files, so SELinux gives them the target dir's label. `mv` from /tmp would keep `tmp_t`, and systemd couldn't read the unit.

> **Finding:** `rp_filter = 1` (strict) and IPv6 off may clash with Calico or Cilium. If a CNI round breaks on it, that's a finding for production, not a reason to drop it silently.

> **Finding:** fastfetch shows 484 MiB used vs 391 MB in round 0 (before the VM config, and fastfetch counts differently from `free`). Round 0 gets measured again with `free -m` right before round 1.

### Part 2: kernel modules and k8s sysctls

`/etc/modules-load.d/k8s.conf` lists overlay and br_netfilter ([configs/node/etc-modules-load.d-k8s.conf](configs/node/etc-modules-load.d-k8s.conf)).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo modprobe -a overlay br_netfilter
modprobe: FATAL: Module br_netfilter not found in directory /lib/modules/6.12.0-264.25.1.el10_3.x86_64_v2
```

Same on all three. The chain stopped there, `99-k8s.conf` was not written yet.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ rpm -qa 'kernel-modules*'
kernel-modules-core-6.12.0-264.24.1...
kernel-modules-6.12.0-264.24.1...
kernel-modules-core-6.12.0-264.25.1...
kernel-modules-6.12.0-264.25.1...
tim@kube-1:~$ dnf provides "*/br_netfilter.ko*"
...
kernel-modules-extra-...
Repo        : baseos
...
```

> **Finding:** only `kernel-modules-extra` (and its debug variant) has br_netfilter. 264.24.1 is the image kernel, 264.25.1 the upgrade. The EL10 cloud image doesn't install the extra package.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo dnf install kernel-modules-extra-$(uname -r)
...
Installed:
  kernel-modules-extra-6.12.0-264.25.1.el10_3.x86_64_v2
...
tim@kube-1:~$ sudo modprobe -a overlay br_netfilter
tim@kube-1:~$ sysctl net.ipv4.ip_forward net.bridge.bridge-nf-call-iptables
net.ipv4.ip_forward = 1
net.bridge.bridge-nf-call-iptables = 1
```

> **Fix:** the exact running version, so modprobe finds the module without a reboot. `/etc/sysctl.d/99-k8s.conf` sets both values ([configs/node/etc-sysctl.d-99-k8s.conf](configs/node/etc-sysctl.d-99-k8s.conf)) and is read after 90-vm-base.conf. Same on all three.

> **Finding:** to watch at the next kernel update (round 6): dnf should pull the matching extra package for a new kernel since extra is installed. Check `/lib/modules/<new>/kernel/net/bridge/`.

### Part 2: firewall

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ rpm -q firewalld nftables
package firewalld is not installed
package nftables is not installed
tim@kube-1:~$ systemctl status firewalld
Unit firewalld.service could not be found.
```

> **Decision:** explicit ports, not the trusted-subnet shortcut.

Layout: zone `kube` with source 10.10.0.0/24 for node to node (API 6443, etcd 2379-2380, kubelet 10250, controller-manager 10257, scheduler 10259, ssh). `trusted` with sources 10.42.0.0/16 and 10.43.0.0/16 (pods, services). `public` (eth0, the LAN side via the route) only ssh and API 6443 for kubectl from ctl-0/1, cockpit and dhcpv6-client removed. CNI ports get added per round.

> **Finding:** firewalld picks the zone by source address first, then by interface. So etcd is open to the other nodes but not to the LAN, though it's the same eth0.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo dnf -y -q install firewalld
tim@kube-1:~$ rpm -q firewalld nftables iptables-nft ipset
firewalld-2.4.3-...
nftables-1.1.5-...
iptables-nft-1.8.11-...
ipset-7.22-...
tim@kube-1:~$ sudo systemctl enable --now firewalld
Created symlink ... → '/usr/lib/systemd/system/firewalld.service'.
...
tim@kube-1:~$ sudo firewall-cmd -q --permanent --new-zone=kube
tim@kube-1:~$ sudo firewall-cmd -q --permanent --zone=kube --add-source=10.10.0.0/24 --add-service=ssh ...
usage: 'firewall-cmd --help' for usage information or see firewall-cmd(1) man page
firewall-cmd: error: argument --add-service: not allowed with argument --add-source
```

> **Finding:** the install also pulled firewalld-filesystem, python3-nftables, python3-firewall, ipset libs, libnftnl and libcap-ng-python3.

> **Finding:** firewall-cmd won't take a zone's source and its services in one call, they're separate option groups. Left on each node: firewalld running with the default public zone (ssh, cockpit, dhcpv6-client), an empty permanent zone `kube`, nothing reloaded. ssh unaffected.

> **Finding:** iptables on the nodes is `iptables-nft` (comes with firewalld), so kube-proxy's iptables rules land in nftables. Different from the pve hosts (legacy).

> **Fix:** one call per kind (source, services, ports), and no second `--new-zone` (it would fail with NAME_CONFLICT). Saved as [configs/node/firewalld.sh](configs/node/firewalld.sh).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ f="sudo firewall-cmd -q --permanent"
tim@kube-1:~$ $f --zone=kube --add-source=10.10.0.0/24
tim@kube-1:~$ $f --zone=kube --add-service=ssh
tim@kube-1:~$ $f --zone=kube --add-port={6443,2379-2380,10250,10257,10259}/tcp
tim@kube-1:~$ $f --zone=trusted --add-source=10.42.0.0/16 --add-source=10.43.0.0/16
tim@kube-1:~$ $f --zone=public --add-port=6443/tcp
tim@kube-1:~$ $f --zone=public --remove-service=cockpit --remove-service=dhcpv6-client
tim@kube-1:~$ sudo firewall-cmd -q --reload
tim@kube-1:~$ sudo firewall-cmd --get-active-zones
kube
  sources: 10.10.0.0/24
public (default)
  interfaces: eth0
trusted
  sources: 10.42.0.0/16 10.43.0.0/16
tim@kube-1:~$ for z in kube public; do sudo firewall-cmd --zone=$z --list-all; done
kube (active)
  target: default
  ...
  interfaces:
  sources: 10.10.0.0/24
  services: ssh
  ports: 6443/tcp 2379-2380/tcp 10250/tcp 10257/tcp 10259/tcp
  protocols:
  forward: no
  masquerade: no
  ...
public (default, active)
  target: default
  ...
  interfaces: eth0
  sources:
  services: ssh
  ports: 6443/tcp
  protocols:
  forward: yes
  masquerade: no
  ...
```

> **Finding:** the active zones are the same on all three. See [outputs/02](outputs/02-firewalld-zones.txt).

> **Finding:** `kube` has `forward: no` (new zones default to it), `public` has `forward: yes`. That's intra-zone forwarding. If pod traffic between nodes gets dropped in a CNI round, this is a suspect.

### Part 3: decisions and versions

> **Decision:** containerd as upstream binaries (not Docker's containerd.io repo), Kubernetes latest stable.

Versions from the GitHub releases API on 2026-12-12: Kubernetes v1.37.4 (released 2026-12-09), containerd v2.4.3, runc v1.6.0, CNI plugins v1.10.0, cri-tools (crictl) v1.37.0.

> **Finding:** there's no newer minor than 1.37 yet, so the upgrade round (6) waits for 1.38 or does a patch upgrade. kubeadm upgrade is the same procedure either way.

> **Finding:** checksum formats differ per project. containerd and CNI ship `hash  file` (`sha256sum -c` reads it), runc has one file for all arches (grep our line), crictl only the bare hash (rebuild the line). This is handled in `containerd/install-binaries.sh`.

> **Finding:** the upstream tarballs are generic x86-64 Go binaries, so the v2-only CPU doesn't matter for them.

### Part 3a: binaries

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    scp -r containerd $h:/tmp/
    ssh $h 'sudo bash /tmp/containerd/install-binaries.sh'
end
...: OK
...: OK
...: OK
...: OK
/tmp/containerd/install-binaries.sh: line 46: containerd: command not found
...
```

> **Finding:** all four checksums `OK` on all three nodes. Only the version print at the end failed, the install went through. sudo on EL uses `secure_path` (`/sbin:/bin:/usr/sbin:/usr/bin`), `/usr/local/bin` isn't in it, so inside `sudo bash` the new binaries aren't on PATH. systemd units are fine (absolute ExecStart, and systemd's own PATH has /usr/local/*).

> **Fix:** full paths for the version print in the script. `sudo crictl` hits the same wall (open: full path, a sudoers secure_path drop-in, or symlinks into /usr/bin).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ /usr/local/bin/containerd --version
containerd github.com/containerd/containerd/v2 v2.4.3 4c315d1b6e22360ebab31214e9e4302f503988df
tim@kube-1:~$ /usr/local/sbin/runc --version | head -1
runc version 1.6.0
tim@kube-1:~$ /usr/local/bin/crictl --version
crictl version v1.37.0
tim@kube-1:~$ ls /opt/cni/bin | wc -l
20
```

> **Finding:** same on all three. See [outputs/03](outputs/03-runtime-versions.txt).

### Part 3b: SELinux for containerd

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ ls -Z /usr/local/bin/containerd /usr/local/sbin/runc
unconfined_u:object_r:bin_t:s0 /usr/local/bin/containerd
system_u:object_r:bin_t:s0 /usr/local/sbin/runc
tim@kube-1:~$ sudo dnf install container-selinux
...
tim@kube-1:~$ sudo restorecon -v /usr/local/bin/containerd* /usr/local/sbin/runc
Relabeled /usr/local/bin/containerd from unconfined_u:object_r:bin_t:s0 to unconfined_u:object_r:container_runtime_exec_t:s0
...
Relabeled /usr/local/sbin/runc from system_u:object_r:bin_t:s0 to system_u:object_r:container_runtime_exec_t:s0
tim@kube-1:~$ ls -Z /usr/local/bin/containerd /usr/local/sbin/runc
unconfined_u:object_r:container_runtime_exec_t:s0 /usr/local/bin/containerd
system_u:object_r:container_runtime_exec_t:s0 /usr/local/sbin/runc
```

> **Finding:** same on all three nodes. container-selinux already has file contexts for the /usr/local paths of containerd and runc, so no `semanage fcontext` is needed, only `restorecon` after the install. Without it containerd would run as an ordinary `bin_t` program and could not start containers as `container_t`. See [outputs/04](outputs/04-selinux-runtime-labels.txt).

> **Finding:** the SELinux user part stays `unconfined_u` (tar unpacked it under sudo). Harmless, only the type counts for the domain transition.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ containerd config default | sudo tee /etc/containerd/config.toml >/dev/null
tim@kube-1:~$ sudo sed -i -e 's/SystemdCgroup = false/SystemdCgroup = true/' \
    -e 's/enable_selinux = false/enable_selinux = true/' /etc/containerd/config.toml
tim@kube-1:~$ grep -n -e '^version' -e enable_selinux -e SystemdCgroup /etc/containerd/config.toml
1:version = 4
37:      enable_selinux = true
89:            SystemdCgroup = true
```

> **Finding:** containerd 2.4 writes config format version 4 (most guides still show 2 or 3). The two keys kept their names, so the old sed works. The full file is [configs/node/etc-containerd-config.toml](configs/node/etc-containerd-config.toml).

`/etc/crictl.yaml` points the runtime and image endpoint at the containerd socket ([configs/node/etc-crictl.yaml](configs/node/etc-crictl.yaml)).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo systemctl enable --now containerd
...
tim@kube-1:~$ systemctl is-active containerd
active
tim@kube-1:~$ ps -eZ | grep containerd
system_u:system_r:container_runtime_t:s0 3114 ?  00:00:00 containerd
tim@kube-1:~$ sudo /usr/local/bin/crictl info | grep -E 'SystemdCgroup|enableSelinux|"type"'
            "SystemdCgroup": true
    "enableSelinux": true,
        "type": "RuntimeReady"
        "type": "NetworkReady"
```

> **Finding:** same on all three. See [outputs/05](outputs/05-containerd-start.txt).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo /usr/local/bin/crictl info
...
        "status": true,
        "type": "RuntimeReady"
      },
      {
        "message": "Network plugin returns error: cni plugin not initialized",
        "reason": "NetworkPluginNotReady",
        "status": false,
        "type": "NetworkReady"
      },
...
```

> **Finding:** NetworkReady false is expected until Part 5. See [outputs/06](outputs/06-crictl-conditions.txt).

Part 3b done: containerd runs SELinux-confined with systemd cgroups and waits for a CNI.

### Part 3c: kubeadm, kubelet, kubectl

The repo file is pkgs.k8s.io core stable v1.37, gpgcheck on, with `exclude=` for the k8s packages so a plain `dnf upgrade` never bumps them. Upgrades are a kubeadm procedure (round 6). See [configs/node/etc-yum.repos.d-kubernetes.repo](configs/node/etc-yum.repos.d-kubernetes.repo).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo dnf install -y kubelet kubeadm kubectl --disableexcludes=kubernetes
...
Importing GPG key 0x9A296436:
 Userid     : "isv:kubernetes OBS Project <isv:kubernetes@build.opensuse.org>"
 Fingerprint: DE15 B144 86CD 377B 9E87 6E1A 2346 54DA 9A29 6436
 From       : https://pkgs.k8s.io/core:/stable:/v1.37/rpm/repodata/repomd.xml.key
...
Installed:
  kubeadm-1.37.4-150500.1.1.x86_64    kubectl-1.37.4-150500.1.1.x86_64
  kubelet-1.37.4-150500.1.1.x86_64    kubernetes-cni-1.9.1-150500.1.1.x86_64
...
tim@kube-1:~$ sudo systemctl enable kubelet
Created symlink '/etc/systemd/system/multi-user.target.wants/kubelet.service' → '/usr/lib/systemd/system/kubelet.service'.
tim@kube-1:~$ kubeadm version -o short
v1.37.4
tim@kube-1:~$ rpm -q cri-tools kubernetes-cni
package cri-tools is not installed
kubernetes-cni-1.9.1-150500.1.1.x86_64
```

> **Finding:** same on all three, kubelet enabled but not started. cri-tools is no longer pulled in, so the upstream crictl stays the only one. See [outputs/07](outputs/07-k8s-packages.txt).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ /opt/cni/bin/bridge --version
CNI bridge plugin v1.9.1
...
tim@kube-1:~$ rpm -V kubernetes-cni
tim@kube-1:~$ rpm -qf /opt/cni/bin/* | sort | uniq -c
     20 kubernetes-cni-1.9.1-150500.1.1.x86_64
```

> **Finding:** `rpm -V` is silent (every file matches the package). The rpm replaced all the upstream v1.10.0 plugins with its v1.9.1, without asking. The CNI tarball step was wasted work, and every kubernetes-cni update would undo it again.

> **Decision:** the rpm owns /opt/cni/bin (kubernetes-cni 1.9.1, updated by dnf together with kubeadm, verifiable with `rpm -V`). The CNI step is out of install-binaries.sh, the script now only does containerd, runc, crictl.

Part 3 done: runtime plus kubeadm, kubelet, kubectl 1.37.4 on all three.

### Preflight

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo kubeadm init phase preflight
[preflight] Running pre-flight checks
    [WARNING Firewalld]: firewalld is active, please ensure ports [6443 10250] are open or your cluster may not function correctly
[preflight] Pulling images required for setting up a Kubernetes cluster
[preflight] This might take a minute or two, depending on the speed of your internet connection
[preflight] You can also perform this action beforehand using 'kubeadm config images pull'
```

> **Finding:** no errors, only this warning, and the ports are open in zones kube and public. See [outputs/08](outputs/08-preflight-kube-1.txt). kubeadm only names 6443 and 10250, the etcd and scheduler/controller ports aren't checked. Opening only what the warning says would break the join of the other control plane nodes (etcd 2379-2380).

kube-2 and kube-3 show the same single warning. Then the pulled images and the RAM on all three ([outputs/09](outputs/09-images-round0b.txt)):

<sub>bash · kube-1, fish · ctl-0</sub>
```console
tim@kube-1:~$ sudo /usr/local/bin/crictl images
IMAGE                                     TAG                 IMAGE ID            SIZE
registry.k8s.io/coredns/coredns           v1.14.6             ...                 23.8MB
registry.k8s.io/etcd                      3.7.0-0             ...                 22.3MB
registry.k8s.io/kube-apiserver            v1.37.4             ...                 31.2MB
registry.k8s.io/kube-controller-manager   v1.37.4             ...                 27.3MB
registry.k8s.io/kube-proxy                v1.37.4             ...                 30.3MB
registry.k8s.io/kube-scheduler            v1.37.4             ...                 20.9MB
registry.k8s.io/pause                     3.10.2              ...                 321kB
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h 'echo "== $(hostname)"; free -m | awk "/^Mem/ {print \"used \" \$3 \" MB, available \" \$7 \" MB\"}"'
end
== kube-1
used 549 MB, available 3360 MB
== kube-2
used 549 MB, available 3360 MB
== kube-3
used 534 MB, available 3375 MB
```

> **Finding:** round 0b, the start line for round 1. About +150 MB over the bare OS (391/388/419): firewalld (a Python daemon), containerd idle and the VM config. Same images on all three.

| node | round 0 used MB | round 0b used MB |
|---|---|---|
| kube-1 | 391 | 549 |
| kube-2 | 388 | 549 |
| kube-3 | 419 | 534 |

Part 2 done on all three.

### Part 4: control plane prep

kube-vip latest is v1.3.2 (GitHub releases API). First a look at kubeadm's own defaults, then a cluster.yaml written as a diff against them.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ kubeadm config print init-defaults --component-configs KubeletConfiguration
apiVersion: kubeadm.k8s.io/v1beta4
bootstrapTokens:
- groups:
  - system:bootstrappers:kubeadm:default-node-token
  token: abcdef.0123456789abcdef
...
kind: InitConfiguration
...
nodeRegistration:
  criSocket: unix:///var/run/containerd/containerd.sock
...
  taints: null
...
caCertificateValidityPeriod: 87600h0m0s
certificateValidityPeriod: 8760h0m0s
...
encryptionAlgorithm: RSA-2048
...
kind: ClusterConfiguration
kubernetesVersion: 1.37.0
networking:
  dnsDomain: cluster.local
  serviceSubnet: 10.96.0.0/12
...
---
apiVersion: kubelet.config.k8s.io/v1beta1
...
cgroupDriver: systemd
clusterDNS:
- 10.96.0.10
...
```

> **Finding:** kubelet already defaults to `cgroupDriver: systemd`, so no kubelet config is needed. The criSocket matches ours (/var/run → /run). The bootstrap token is a placeholder and stays out of our file, so kubeadm makes a random one. Full output in [outputs/10](outputs/10-kubeadm-init-defaults.yaml).

> **Finding:** `taints: null` and `taints: []` mean different things. null = kubeadm's default control-plane NoSchedule taint, [] = no taint. That's how "no workers" is set at init, with no `kubectl taint` afterwards.

[configs/kube-1/cluster.yaml](configs/kube-1/cluster.yaml): advertiseAddress 10.10.0.11, taints [], v1.37.4, clusterName kubelab, controlPlaneEndpoint 10.10.0.10:6443, pods 10.42.0.0/16, services 10.43.0.0/16.

The kube-vip manifest is generated by kube-vip itself, then pointed at super-admin.conf for the first init.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo ctr image pull ghcr.io/kube-vip/kube-vip:v1.3.2
...
tim@kube-1:~$ sudo ctr run --rm --net-host ... \
    /kube-vip manifest pod --interface eth0 --address 10.10.0.10 --controlplane --arp \
    --leaderElection | sudo tee /etc/kubernetes/manifests/kube-vip.yaml >/dev/null
tim@kube-1:~$ sudo sed -i 's#/etc/kubernetes/admin.conf#/etc/kubernetes/super-admin.conf#' \
    /etc/kubernetes/manifests/kube-vip.yaml
tim@kube-1:~$ sudo grep -n -e vip_arp -e cp_enable -e 10.10.0.10 -e image: -e 'path: /etc' \
    /etc/kubernetes/manifests/kube-vip.yaml
11:    - name: vip_arp
27:    - name: cp_enable
42:      value: 10.10.0.10
45:    image: ghcr.io/kube-vip/kube-vip:v1.3.2
66:      path: /etc/kubernetes/super-admin.conf
```

> **Finding:** `ctr run` worked under SELinux enforcing without extra steps (ctr bypasses the CRI, so no per-container labels here).

> **Decision:** the init output carries the join token and the certificate key (it decrypts the uploaded control plane certs, valid 2 h). It goes to /tmp/init.log on kube-1 with umask 077, only a redacted copy is shown and saved. The joins read the values on the node.

### Part 4: init, try 1

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ umask 077; sudo kubeadm init --config /tmp/cluster.yaml --upload-certs > /tmp/init.log
error: error execution phase wait-control-plane: cannot obtain client without bootstrap: could not bootstrap the admin user in file admin.conf: unable to create ClusterRoleBinding: Post "https://10.10.0.11:6443/apis/rbac.authorization.k8s.io/v1/clusterrolebindings?timeout=10s": dial tcp 10.10.0.11:6443: connect: connection refused
tim@kube-1:~$ sudo cat /tmp/init.log
[init] Using Kubernetes version: v1.37.4
[preflight] Running pre-flight checks
...
[certs] apiserver serving cert is signed for DNS names [kube-1 kubernetes kubernetes.default kubernetes.default.svc kubernetes.default.svc.cluster.local] and IPs [10.43.0.1 10.10.0.11 10.10.0.10]
...
[kubeconfig] Writing "admin.conf" kubeconfig file
[kubeconfig] Writing "super-admin.conf" kubeconfig file
...
[etcd] Creating static Pod manifest for local etcd in "/etc/kubernetes/manifests"
[control-plane] Creating static Pod manifest for "kube-apiserver"
[control-plane] Creating static Pod manifest for "kube-controller-manager"
[control-plane] Creating static Pod manifest for "kube-scheduler"
...
[kubelet-start] Starting the kubelet
```

> **Finding:** 17:57:55 → 17:58:58, rc=1 ([outputs/11](outputs/11-init-try1-failed.txt)). Everything went fine up to the kubelet start. The VIP got into the apiserver cert by itself, from controlPlaneEndpoint. The API server never listened on kube-1 itself within about a minute. Not a VIP problem, the call went to the node IP.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo /usr/local/bin/crictl ps -a
CONTAINER   IMAGE   CREATED              STATE    NAME                      ATTEMPT   POD ID   POD
...         ...     About a minute ago   Exited   etcd                      4         ...      etcd-kube-1
...         ...     About a minute ago   Exited   kube-vip                  4         ...      kube-vip-kube-1
...         ...     About a minute ago   Exited   kube-controller-manager   4         ...      kube-controller-manager-kube-1
...         ...     About a minute ago   Exited   kube-apiserver            4         ...      kube-apiserver-kube-1
...         ...     About a minute ago   Exited   kube-scheduler            4         ...      kube-scheduler-kube-1
tim@kube-1:~$ sudo ausearch -m AVC -ts recent
^C
```

> **Finding:** all five static pods died together. `ausearch` hung and was stopped.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo /usr/local/bin/crictl logs --tail 3 <etcd container>
...
{"level":"fatal","ts":"2026-12-12T18:03:35.724495Z","caller":"etcdmain/etcd.go:201","msg":"failed to list data directory","dir":"/var/lib/etcd","error":"open /var/lib/etcd: permission denied",...
tim@kube-1:~$ sudo /usr/local/bin/crictl logs --tail 2 <kube-apiserver container>
I1212 18:03:47.664703       1 options.go:261] external host was not specified, using 10.10.0.11
E1212 18:03:47.665037       1 run.go:72] "command failed" err="failed to parse service-account-issuer-key-file: open /etc/kubernetes/pki/sa.key: permission denied"
tim@kube-1:~$ sudo journalctl -u kubelet
... "Error syncing pod, skipping" err="failed to \"StartContainer\" for \"kube-apiserver\" with CrashLoopBackOff: \"back-off 5m0s ...
... "Failed to ensure lease exists, will retry" err="Get \"https://10.10.0.11:6443/apis/coordination.k8s.io/v1/namespaces/kube-node-lease ...
... "Eviction manager: failed to get summary stats" err="failed to get node info: node \"kube-1\" not found"
```

> **Finding:** the kubelet errors all follow from the dead API. Since everything died together, a first guess was something common like the cgroup driver. Wrong: the common thing is the API server, and it dies on a file read. kube-vip, scheduler and controller-manager die because the API never comes up. See [outputs/12](outputs/12-init-try1-crashlogs.txt).

Labels and denials ([outputs/13](outputs/13-selinux-denials.txt)):

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo ls -dZ /etc/kubernetes /etc/kubernetes/pki /var/lib/etcd
system_u:object_r:kubernetes_file_t:s0 /etc/kubernetes
unconfined_u:object_r:kubernetes_file_t:s0 /etc/kubernetes/pki
unconfined_u:object_r:var_lib_t:s0 /var/lib/etcd
tim@kube-1:~$ matchpathcon /var/lib/etcd /etc/kubernetes/pki/sa.key
/var/lib/etcd    system_u:object_r:var_lib_t:s0
/etc/kubernetes/pki/sa.key    system_u:object_r:kubernetes_file_t:s0
tim@kube-1:~$ sudo grep denied /var/log/audit/audit.log
...
denied  { read } for  pid=5751 comm="kube-apiserver" name="sa.key" ... scontext=system_u:system_r:container_t:s0:c326,c550 tcontext=unconfined_u:object_r:kubernetes_file_t:s0 tclass=file permissive=0
denied  { read } for  pid=5820 comm="kube-controller" name="controller-manager.conf" ... scontext=system_u:system_r:container_t:s0:c139,c975 tcontext=unconfined_u:object_r:kubernetes_file_t:s0 tclass=file
denied  { read } for  pid=5920 comm="kube-scheduler" name="scheduler.conf" ... scontext=system_u:system_r:container_t:s0:c623,c726 tcontext=unconfined_u:object_r:kubernetes_file_t:s0 tclass=file permissive=0
```

> **Finding:** the labels match what `matchpathcon` wants, so `restorecon` would change nothing. Not a wrong label: the policy doesn't let a normal confined container (`container_t`) read the host's kubernetes files or etcd's dir. That's on purpose: an app pod with a hostPath must not read the cluster CA keys. Every pod gets its own MCS pair, so pods are also kept apart from each other. Unix permissions are fine (root).

The upstream kubeadm docs only say "set SELinux to permissive". The lab runs enforcing. Options:

1. the control plane static pods (etcd, apiserver, controller-manager, scheduler, kube-vip) run as `spc_t` (super privileged container) via `securityContext.seLinuxOptions.type`, set with kubeadm `--patches`. App pods stay `container_t`, the PKI stays closed to them
2. relabel /etc/kubernetes and /var/lib/etcd to `container_file_t`. Then every container may read them, CA keys included
3. `enable_selinux = false` in containerd. All pods unconfined

### Roadblock 1: kubeadm control plane vs SELinux enforcing

- **symptom:** `kubeadm init` fails at wait-control-plane, `connection refused` on :6443, all static pods in CrashLoopBackOff, `permission denied` on /var/lib/etcd and /etc/kubernetes/pki/sa.key although the processes are root
- **cause:** containerd labels every container `container_t` with its own MCS pair. The policy (container-selinux) keeps `container_t` away from `kubernetes_file_t` and `var_lib_t`, on purpose. The labels are correct, restorecon doesn't help
- **upstream:** kubeadm ships no SELinux policy, its install docs say to set SELinux permissive. kubeadm once set `spc_t` on its static pods itself and dropped it because some distros have no spc_t type ([kubeadm #107](https://www.github.com/kubernetes/kubeadm/issues/107), [kubeadm #269](https://github.com/kubernetes/kubeadm/issues/269), [RH bug 1546160](https://bugzilla.redhat.com/show_bug.cgi?id=1546160))
- **SELinux-native distros:** ship their own policy or labels for the control plane (RKE2 with rke2-selinux, OpenShift runs its control plane pods privileged), workload pods stay `container_t`
- **best practice for kubeadm on enforcing:** control plane static pods as `spc_t`, workloads stay `container_t`, host secrets never relabeled for containers, SELinux never permissive
- **cost:** none on the RAM side. Effort: a patches dir for kubeadm plus one line in the kube-vip manifest, on every control plane node. kubeadm re-renders the manifests at every upgrade, the patches keep it
- **the Red Hat way:** Red Hat doesn't support kubeadm. OpenShift (RHCOS + CRI-O) runs its control plane pods privileged, which means spc_t (RH solution 4712431). Workloads get `container_t` under SCC restricted-v2 with one MCS pair per namespace and no hostPath. The spc_t control plane here is that principle, the per-namespace MCS part is a later step

Sources:

- [Red Hat Developers: My advice on SELinux container labeling](https://developers.redhat.com/articles/2025/04/11/my-advice-selinux-container-labeling) (2025): spc_t = unconfined "super privileged container" type, privileged / label=disable give it
- [Red Hat solution 4712431](https://access.redhat.com/solutions/4712431): OpenShift (3.11) master processes run as spc_t
- [Red Hat blog: How to use the --privileged flag with container engines](https://www.redhat.com/en/blog/privileged-flag-container-engines): rootful engines apply spc_t to privileged containers
- [Red Hat blog: Generate SELinux policies for containers with Udica](https://www.redhat.com/en/blog/generate-selinux-policies-containers-with-udica) + [RHEL 8 Using SELinux: Creating SELinux policies for containers](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/8/epub/using_selinux/creating-and-using-an-selinux-policy-for-a-custom-container_creating-selinux-policies-for-containers): the stricter way, a generated policy per container instead of spc_t
- [RKE2 SELinux docs](https://docs.rke2.io/security/selinux) ([SUSE mirror](https://documentation.suse.com/cloudnative/rke2/latest/en/security/selinux.html)): RKE2 gives its control plane static pods own types (etcd `rke2_service_db_t`, apiserver/controller-manager/scheduler `rke2_service_t`, TLS dir `rke2_tls_t`) precisely to avoid over-privileging them as spc_t, workloads stay container_t

> **Finding:** there are two documented answers, not one. spc_t (Red Hat / OpenShift 3.11 style, simple, unconfined control plane) and own confined types (SUSE RKE2 style, stricter, needs a policy module).

> **Decision:** spc_t for the control plane now, own types RKE2-style later as a learning step.

The patches are pod-level `securityContext.seLinuxOptions.type: spc_t`, as strategic merge into kubeadm's manifests: [configs/node/kubeadm-patches/](configs/node/kubeadm-patches/). cluster.yaml now has `patches.directory: /etc/kubeadm/patches`, outside /etc/kubernetes so `kubeadm reset` doesn't wipe it. The kube-vip manifest gets pod-level spc_t too: [configs/kube-1/etc-kubernetes-manifests-kube-vip.yaml](configs/kube-1/etc-kubernetes-manifests-kube-vip.yaml) (super-admin.conf, first init) and [configs/node/etc-kubernetes-manifests-kube-vip.yaml](configs/node/etc-kubernetes-manifests-kube-vip.yaml) (admin.conf, kube-2/3 and kube-1 after init).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo kubeadm reset -f > /tmp/reset.log; echo $?
0
tim@kube-1:~$ ls /etc/kubeadm/patches
etcd+strategic.yaml  kube-apiserver+strategic.yaml  kube-controller-manager+strategic.yaml  kube-scheduler+strategic.yaml
tim@kube-1:~$ sudo ls /etc/kubernetes/manifests
kube-vip.yaml
tim@kube-1:~$ sudo ls -A /var/lib/etcd
```

> **Finding:** the kube-vip.yaml left in place is the spc_t one with super-admin.conf, /var/lib/etcd is empty, the new cluster.yaml is in /tmp.

### Part 4: init, try 2

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ umask 077; sudo kubeadm init --config /tmp/cluster.yaml --upload-certs > /tmp/init.log; echo $?
0
tim@kube-1:~$ sudo cat /tmp/init.log
...
Your Kubernetes control-plane has initialized successfully!
...
You can now join any number of control-plane nodes running the following command on each as root:

  kubeadm join 10.10.0.10:6443 --token <redacted> \
    --discovery-token-ca-cert-hash <redacted> \
    --control-plane --certificate-key <redacted>

Please note that the certificate-key gives access to cluster sensitive data, keep it secret!
As a safeguard, uploaded-certs will be deleted in two hours; If necessary, you can use
"kubeadm init phase upload-certs --upload-certs" to reload certs afterward.
...
```

> **Fix:** rc=0 in 9 s (18:17:13 → 18:17:22 node time, the nodes run UTC). Images were already pulled by the preflight. Redacted output in [outputs/14](outputs/14-init-try2-ok.txt). Roadblock 1 is solved with the spc_t patches: the control plane comes up under SELinux enforcing.

> **Finding:** the join command goes to the VIP `10.10.0.10:6443`, so kube-vip holds the VIP. The control plane joins have to happen within the 2 h (about 20:17 node time), else upload-certs again.

Round 1 setup timer: init done 18:17:22 UTC.

The kube-vip manifest is switched back to admin.conf (the kubelet restarts the pod) and admin.conf becomes `~/.kube/config` (0600).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo sed -i 's#/etc/kubernetes/super-admin.conf#/etc/kubernetes/admin.conf#' \
    /etc/kubernetes/manifests/kube-vip.yaml
tim@kube-1:~$ mkdir -p $HOME/.kube
tim@kube-1:~$ sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config
tim@kube-1:~$ sudo chown $(id -u):$(id -g) $HOME/.kube/config
tim@kube-1:~$ kubectl get nodes -o wide
NAME     STATUS     ROLES           AGE   VERSION   INTERNAL-IP   EXTERNAL-IP   OS-IMAGE                      KERNEL-VERSION                             CONTAINER-RUNTIME
kube-1   NotReady   control-plane   56s   v1.37.4   10.10.0.11    <none>        AlmaLinux 10.3 (Mauve Lion)   6.12.0-264.25.1.el10_3.x86_64_v2 (amd64)   containerd://2.4.3
tim@kube-1:~$ kubectl -n kube-system get pods -o wide
NAME                             READY   STATUS    RESTARTS   AGE   IP           NODE     NOMINATED NODE   READINESS GATES
coredns-559f6c778d-7d56j         0/1     Pending   0          46s   <none>       <none>   <none>           <none>
coredns-559f6c778d-xwlcq         0/1     Pending   0          46s   <none>       <none>   <none>           <none>
etcd-kube-1                      1/1     Running   0          53s   10.10.0.11   kube-1   <none>           <none>
kube-apiserver-kube-1            1/1     Running   0          54s   10.10.0.11   kube-1   <none>           <none>
kube-controller-manager-kube-1   1/1     Running   0          53s   10.10.0.11   kube-1   <none>           <none>
kube-proxy-bf2dk                 1/1     Running   0          46s   10.10.0.11   kube-1   <none>           <none>
kube-scheduler-kube-1            1/1     Running   0          53s   10.10.0.11   kube-1   <none>           <none>
kube-vip-kube-1                  1/1     Running   0          5s    10.10.0.11   kube-1   <none>           <none>
tim@kube-1:~$ ps -eo label,comm | grep -E 'kube-apiserver|etcd|kube-vip'
system_u:system_r:spc_t:s0:c101,c820 kube-apiserver
system_u:system_r:spc_t:s0:c399,c404 etcd
system_u:system_r:spc_t:s0:c536,c570 kube-vip
tim@kube-1:~$ ping -c1 10.10.0.10
...
rtt min/avg/max/mdev = 0.055/0.055/0.055/0.000 ms
```

> **Finding:** NotReady means no CNI yet, expected, and coredns stays `Pending` until there is a pod network. See [outputs/15](outputs/15-kube-1-after-init.txt).

> **Finding:** the spc_t pods still get an MCS pair. spc_t is unconfined, so the categories don't restrict anything there, but containerd hands them out anyway.

### Part 4: control plane joins

The patches and the kube-vip manifest (admin.conf) go onto each node first. Then a fresh join command is built on kube-1 and piped straight into the joining node, so the token and the certificate key never leave the nodes. Output goes to /tmp/join.log on the node, so the loop prints nothing.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-2 kube-3
    ssh kube-1 'echo "$(sudo kubeadm token create --print-join-command) --control-plane --certificate-key $(sudo kubeadm init phase upload-certs --upload-certs | tail -1) --patches /etc/kubeadm/patches"' \
        | ssh $h 'umask 077; cat > /tmp/join.sh; sudo bash /tmp/join.sh > /tmp/join.log 2>&1; rm -f /tmp/join.sh'
end
```

> **Finding:** kube-2 `join rc=0`, kube-3 `join rc=0`, one after the other (one etcd membership change at a time). kubeadm doesn't echo its command line, so no secrets in the logs.

> **Finding:** a fresh token and a fresh upload-certs key on kube-1 instead of the init output, so the 2 h window doesn't matter and the init log can be deleted.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ kubectl get nodes
NAME     STATUS     ROLES           AGE     VERSION
kube-1   NotReady   control-plane   2m47s   v1.37.4
kube-2   NotReady   control-plane   44s     v1.37.4
kube-3   NotReady   control-plane   32s     v1.37.4
tim@kube-1:~$ kubectl -n kube-system get pods --no-headers \
    -o custom-columns=NAME:.metadata.name,STATUS:.status.phase,RESTARTS:.status.containerStatuses[0].restartCount,NODE:.spec.nodeName \
    | grep -E 'etcd|apiserver|vip'
etcd-kube-1 Running 0 kube-1
etcd-kube-2 Running 0 kube-2
etcd-kube-3 Running 0 kube-3
kube-apiserver-kube-1 Running 0 kube-1
kube-apiserver-kube-2 Running 0 kube-2
kube-apiserver-kube-3 Running 0 kube-3
kube-vip-kube-1 Running 0 kube-1
kube-vip-kube-2 Running 0 kube-2
kube-vip-kube-3 Running 0 kube-3
tim@kube-1:~$ kubectl -n kube-system exec etcd-kube-1 -- etcdctl ... member list -w table
┌──────────────────┬─────────┬────────┬─────────────────────────┬─────────────────────────┬────────────┐
│        ID        │ STATUS  │  NAME  │       PEER ADDRS        │      CLIENT ADDRS       │ IS LEARNER │
├──────────────────┼─────────┼────────┼─────────────────────────┼─────────────────────────┼────────────┤
│ 39d0a324575fe561 │ started │ kube-2 │ https://10.10.0.12:2380 │ https://10.10.0.12:2379 │      false │
│ 462c96fafc802185 │ started │ kube-3 │ https://10.10.0.13:2380 │ https://10.10.0.13:2379 │      false │
│ 86041dd24c0806ff │ started │ kube-1 │ https://10.10.0.11:2380 │ https://10.10.0.11:2379 │      false │
└──────────────────┴─────────┴────────┴─────────────────────────┴─────────────────────────┴────────────┘
```

> **Finding:** NotReady until a CNI is in. See [outputs/16](outputs/16-control-plane-3-nodes.txt).

Part 4 done: HA control plane, quorum 2 of 3, VIP 10.10.0.10, SELinux enforcing with spc_t for the control plane.

### kubectl from ctl-0

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ sudo pacman -S --needed kubectl
...
error: failed retrieving file 'kubectl-1.37.2-...' from ... : The requested URL returned error: 404
...
```

> **Finding:** many mirrors returned 404 for the new package, one had it, and kubectl 1.37.2 got installed. Client 1.37.2 vs server 1.37.4 is fine, kubectl may differ by one minor either way.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ scp kube-1:.kube/config ~/.kube/kubelab.conf
scp: open local "/home/<user>/.kube/kubelab.conf": No such file or directory
```

> **Finding:** `~/.kube` didn't exist on ctl-0.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ mkdir -p ~/.kube
tim@ctl-0:~$ scp kube-1:.kube/config ~/.kube/kubelab.conf
...
tim@ctl-0:~$ chmod 600 ~/.kube/kubelab.conf
tim@ctl-0:~$ kubectl --kubeconfig ~/.kube/kubelab.conf get nodes
NAME     STATUS     ROLES           AGE   VERSION
kube-1   NotReady   control-plane   ...   v1.37.4
kube-2   NotReady   control-plane   ...   v1.37.4
kube-3   NotReady   control-plane   ...   v1.37.4
tim@ctl-0:~$ grep server: ~/.kube/kubelab.conf
    server: https://10.10.0.10:6443
```

> **Finding:** the whole path works: ctl-0 → client route → pve-3 → firewalld public zone 6443 → kube-vip VIP → apiserver.

## Round 1: kubeadm + containerd + flannel

### Part 5: install flannel

flannel v0.28.11, the upstream `kube-flannel.yml` from the release with one change: `"Network": "10.244.0.0/16"` becomes `"10.42.0.0/16"`. Saved as `configs/cluster/round1/kube-flannel.yml`. VXLAN needs 8472/udp in zone kube on all three nodes, added to `configs/node/firewalld.sh`.

What the manifest holds: namespace kube-flannel (PSA `enforce: privileged`), a DaemonSet with hostNetwork, the flannel container `privileged: false` (caps NET_ADMIN, NET_RAW). Init containers copy the `flannel` CNI binary into /opt/cni/bin and the CNI config into /etc/cni/net.d. hostPaths /run/flannel, /opt/cni/bin, /etc/cni/net.d, /run/xtables.lock. Backend vxlan, `EnableNFTables: false` (iptables mode).

> **Finding:** prediction before the apply: SELinux may block the init containers writing /opt/cni/bin and /etc/cni/net.d (they run as container_t).

Applied at 19:23:44 CET, state 45 s later ([outputs/17](outputs/17-flannel-apply-init-error.txt)):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f kube-flannel.yml
namespace/kube-flannel created
serviceaccount/flannel created
clusterrole.rbac.authorization.k8s.io/flannel created
clusterrolebinding.rbac.authorization.k8s.io/flannel created
configmap/kube-flannel-cfg created
daemonset.apps/kube-flannel-ds created
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS     ROLES           AGE     VERSION
kube-1   NotReady   control-plane   7m11s   v1.37.4
kube-2   NotReady   control-plane   5m8s    v1.37.4
kube-3   NotReady   control-plane   4m56s   v1.37.4
tim@ctl-0:~$ kubectl get pods -A -o wide | grep -E 'flannel|coredns'
kube-flannel   kube-flannel-ds-8mkmm            0/1     Init:Error   3 (29s ago)   45s     10.10.0.12   kube-2
kube-flannel   kube-flannel-ds-hp62v            0/1     Init:Error   3 (29s ago)   45s     10.10.0.13   kube-3
kube-flannel   kube-flannel-ds-xr69j            0/1     Init:Error   3 (28s ago)   45s     10.10.0.11   kube-1
kube-system    coredns-559f6c778d-7d56j         0/1     Pending      0             7m1s    <none>       <none>
kube-system    coredns-559f6c778d-xwlcq         0/1     Pending      0             7m1s    <none>       <none>
```

> **Finding:** all three flannel pods in `Init:Error` after 45 s, coredns still Pending.

Why the init container fails ([outputs/18](outputs/18-flannel-selinux-denied.txt)):

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl -n kube-flannel logs ds/kube-flannel-ds -c install-cni-plugin
Found 3 pods, using pod/kube-flannel-ds-8mkmm
cp: can't create '/opt/cni/bin/flannel': Permission denied
tim@kube-1:~$ sudo grep "avc:  denied" /var/log/audit/audit.log | tail -4
denied  { write } for  pid=8207 comm="cp" name="bin" dev="sda4" ino=109087409 scontext=system_u:system_r:container_t:s0:c930,c1009 tcontext=system_u:object_r:bin_t:s0 tclass=dir permissive=0
denied  { write } for  pid=8257 comm="cp" name="bin" ...
...
```

### Roadblock 2: the CNI's node agent vs SELinux

Symptom: flannel pods `Init:Error`, nodes stay NotReady.

> **Finding:** same family as roadblock 1. flannel's init container installs its CNI binary into the host's /opt/cni/bin (`bin_t`) and its config into /etc/cni/net.d. It runs as `container_t`, which may not write there. This hits every CNI: the node agent of a CNI is host plumbing (writes host dirs, programs the host's routes and iptables), not an app.

> **Finding:** Calico's and Cilium's agents run privileged or with `seLinuxOptions.type: spc_t` in their own manifests and charts. flannel's upstream manifest sets `privileged: false` and nothing for SELinux. So flannel on enforcing needs the same fix as the control plane.

> **Decision:** flannel DaemonSet as spc_t. Pod-level `securityContext.seLinuxOptions.type: spc_t` in the staged manifest. The diff vs upstream is only Network and this block.

State right after the rollout, 19:26:28 CET ([outputs/19](outputs/19-flannel-spc_t-rollout.txt)):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f kube-flannel.yml
...
daemonset.apps/kube-flannel-ds configured
tim@ctl-0:~$ kubectl -n kube-flannel rollout status ds/kube-flannel-ds
daemon set "kube-flannel-ds" successfully rolled out
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS     ROLES           AGE     VERSION
kube-1   NotReady   control-plane   9m10s   v1.37.4
kube-2   NotReady   control-plane   7m7s    v1.37.4
kube-3   NotReady   control-plane   6m55s   v1.37.4
tim@ctl-0:~$ kubectl get pods -A -o wide | grep -E 'flannel|coredns'
kube-flannel   kube-flannel-ds-ks2c9            1/1     Running   0          9s      10.10.0.13   kube-3
kube-flannel   kube-flannel-ds-nzs4f            1/1     Running   0          9s      10.10.0.12   kube-2
kube-flannel   kube-flannel-ds-qnb8t            1/1     Running   0          9s      10.10.0.11   kube-1
kube-system    coredns-559f6c778d-7d56j         0/1     Pending   0          9m      <none>       <none>
kube-system    coredns-559f6c778d-xwlcq         0/1     Pending   0          9m      <none>       <none>
```

> **Fix:** roadblock 2 solved, flannel pods `Running` with 0 restarts. The nodes were still `NotReady` because the pods were 9 s old: the kubelet only re-checks the CNI config every few seconds.

### Cluster Ready

([outputs/20](outputs/20-flannel-ready.txt))

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES           AGE     VERSION
kube-1   Ready    control-plane   10m     v1.37.4
kube-2   Ready    control-plane   8m2s    v1.37.4
kube-3   Ready    control-plane   7m50s   v1.37.4
tim@ctl-0:~$ kubectl get pods -A -o wide | grep coredns
kube-system    coredns-559f6c778d-7d56j         1/1     Running   0          9m55s   10.42.1.2    kube-2
kube-system    coredns-559f6c778d-xwlcq         1/1     Running   0          9m55s   10.42.1.3    kube-2
tim@ctl-0:~$ kubectl get nodes -o custom-columns=NODE:.metadata.name,PODCIDR:.spec.podCIDR
NODE     PODCIDR
kube-1   10.42.0.0/24
kube-2   10.42.1.0/24
kube-3   10.42.2.0/24
tim@kube-1:~$ ls /etc/cni/net.d
10-flannel.conflist
tim@kube-1:~$ ls /opt/cni/bin/flannel
/opt/cni/bin/flannel
```

> **Finding:** round 1 setup time: init 18:17:22 UTC to Ready about 18:27 UTC, roadblocks included.

> **Finding:** both coredns replicas landed on kube-2. It went Ready first, the scheduler had nothing else. One node down would mean DNS gone until they reschedule.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system rollout restart deploy/coredns
deployment.apps/coredns restarted
```

> **Fix:** new replicas on kube-3 (10.42.2.2) and kube-1 (10.42.0.2). The scheduler's default topology spread prefers different nodes once there's a choice.

### Pod to pod and DNS across nodes

Test pods t-kube-1 and t-kube-3, busybox 1.37, pinned with `nodeName`. They end as Completed after 600 s (`--restart=Never`). ([outputs/21](outputs/21-pod-to-pod-dns.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get pods -o wide
NAME       READY   STATUS    RESTARTS   AGE   IP          NODE
t-kube-1   1/1     Running   0          3s    10.42.0.3   kube-1
t-kube-3   1/1     Running   0          3s    10.42.2.3   kube-3
tim@ctl-0:~$ kubectl exec t-kube-1 -- ping -c 3 10.42.2.3
PING 10.42.2.3 (10.42.2.3): 56 data bytes
64 bytes from 10.42.2.3: seq=0 ttl=62 time=3.425 ms
64 bytes from 10.42.2.3: seq=1 ttl=62 time=0.518 ms
64 bytes from 10.42.2.3: seq=2 ttl=62 time=0.384 ms
...
3 packets transmitted, 3 packets received, 0% packet loss
round-trip min/avg/max = 0.384/1.442/3.425 ms
tim@ctl-0:~$ kubectl exec t-kube-1 -- nslookup kubernetes.default
Server:        10.43.0.10
Address:    10.43.0.10:53
...
Name:    kubernetes.default.svc.cluster.local
Address: 10.43.0.1
```

> **Finding:** the first ping takes 3.4 ms (ARP + VXLAN FDB learning), then 0.4-0.5 ms. **ttl=62** = two routing hops (cni0 on kube-1, cni0 on kube-3, the VXLAN tunnel counts as one link).

> **Finding:** Part 5 done for round 1. Pods reach each other across nodes, DNS and service IPs work (kube-proxy). App pods run as container_t, only the plumbing got spc_t.

### Part 6: kubelet serving certs

metrics-server scrapes each kubelet over HTTPS on :10250. kubeadm's kubelets serve a self-signed cert, and metrics-server refuses it.

> **Decision:** real kubelet serving certs (`serverTLSBootstrap: true`, CSRs approved by hand), not `--kubelet-insecure-tls`.

On a running cluster that's three places: the `kubelet-config` ConfigMap in kube-system (what future joins and `kubeadm upgrade` use), /var/lib/kubelet/config.yaml on every node (what the running kubelet reads), then approving the `kubernetes.io/kubelet-serving` CSRs. cluster.yaml got a KubeletConfiguration doc so a rebuild has it from the start.

> **Finding:** kube-controller-manager auto-approves the kubelet **client** CSRs (bootstrap), but never **serving** CSRs. A node could otherwise claim any hostname or IP in its cert.

The ConfigMap gets the line after `rotateCertificates: true`, each node's config file gets it appended ([outputs/22](outputs/22-kubelet-serving-csrs.txt)):

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system get cm kubelet-config -o yaml | sed '...' | kubectl replace -f -
configmap/kubelet-config replaced
tim@kube-1:~$ grep -q serverTLSBootstrap /var/lib/kubelet/config.yaml \
    || echo 'serverTLSBootstrap: true' | sudo tee -a /var/lib/kubelet/config.yaml
grep: /var/lib/kubelet/config.yaml: Permission denied
serverTLSBootstrap: true
```

> **Finding:** same on all three. The file is root-only and `grep -q` ran without sudo. Because grep failed, the `||` ran `sudo tee -a` anyway, so the line got appended once. Result right, guard broken: a second run would append it twice.

> **Fix:** `sudo grep`, then check the line count.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo grep -c serverTLSBootstrap /var/lib/kubelet/config.yaml
1
```

> **Finding:** 1 on each node, no duplicate.

CSRs 10 s after the kubelet restarts:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get csr
NAME        AGE   SIGNERNAME                                    REQUESTOR                 REQUESTEDDURATION   CONDITION
csr-65hs6   10s   kubernetes.io/kubelet-serving                 system:node:kube-2        <none>              Pending
csr-99jhq   11s   kubernetes.io/kubelet-serving                 system:node:kube-1        <none>              Pending
csr-tnfsm   15m   kubernetes.io/kube-apiserver-client-kubelet   system:bootstrap:<token-id>   <none>          Approved,Issued
csr-wk4sx   17m   kubernetes.io/kube-apiserver-client-kubelet   system:node:kube-1        <none>              Approved,Issued
csr-wwx6v   9s    kubernetes.io/kubelet-serving                 system:node:kube-3        <none>              Pending
csr-zfbw7   15m   kubernetes.io/kube-apiserver-client-kubelet   system:bootstrap:<token-id>   <none>          Approved,Issued
```

> **Finding:** 3 new serving CSRs, `Pending`. The `kube-apiserver-client-kubelet` ones are the kubelet **client** certs, auto-approved at init (kube-1) and join (requestor `system:bootstrap:<token-id>` = the bootstrap token, kube-2/3). Token ids redacted.

> **Finding:** `openssl req -ext subjectAltName` fails with `Extra (unknown) options`. `-ext` exists for `openssl x509`, not for `openssl req`.

> **Fix:** `openssl req -noout -text` and grep the Subject and SAN lines.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for c in csr-65hs6 csr-99jhq csr-wwx6v
                  kubectl get csr $c -o jsonpath='{.spec.request}' | base64 -d \
                      | openssl req -noout -text | grep -E 'Subject:|DNS:'
              end
        Subject: O=system:nodes, CN=system:node:kube-2
                    DNS:kube-2, IP Address:10.10.0.12
        Subject: O=system:nodes, CN=system:node:kube-1
                    DNS:kube-1, IP Address:10.10.0.11
        Subject: O=system:nodes, CN=system:node:kube-3
                    DNS:kube-3, IP Address:10.10.0.13
```

> **Finding:** each node asks only for its own name and IP, and the requestor matches the CN. OK to approve.

Where the serving cert comes from: until now the kubelet made its own at start, /var/lib/kubelet/pki/kubelet.crt + .key, signed by a throwaway CA of its own (`kubelet-ca@<timestamp>`), trusted by nobody. After approval, kube-controller-manager signs the CSR with the cluster CA (/etc/kubernetes/pki/ca.key, its `--cluster-signing-*` flags). The kubelet fetches it, stores it as /var/lib/kubelet/pki/kubelet-server-<date>.pem, symlinked from kubelet-server-current.pem, and renews it itself before expiry (new CSR, approve again).

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl certificate approve csr-65hs6 csr-99jhq csr-wwx6v
tim@ctl-0:~$ kubectl get csr | grep kubelet-serving
csr-65hs6   5m27s   kubernetes.io/kubelet-serving   system:node:kube-2   ...   Approved,Issued
csr-99jhq   5m28s   kubernetes.io/kubelet-serving   system:node:kube-1   ...   Approved,Issued
csr-wwx6v   5m26s   kubernetes.io/kubelet-serving   system:node:kube-3   ...   Approved,Issued
tim@kube-1:~$ openssl s_client -connect localhost:10250 </dev/null 2>/dev/null \
    | openssl x509 -noout -subject -issuer -dates
subject=O=system:nodes, CN=system:node:kube-1
issuer=CN=kubernetes
notBefore=Dec 12 18:35:02 2026 GMT
notAfter=Dec 12 18:35:02 2027 GMT
```

> **Finding:** kube-1:10250 now serves a cert from the cluster CA (`CN=kubernetes`), valid 1 year. Renewal = new CSR before expiry, approve again.

> **Finding:** watch item. A forgotten serving CSR at renewal means the kubelet keeps serving the old cert until it expires, then metrics-server breaks. Goes into the runbook, or an approver like kubelet-csr-approver later.

### Part 6: metrics-server

v0.9.1, upstream components.yaml **unchanged**, saved as `configs/cluster/part6/metrics-server.yaml`. Flags: `--kubelet-preferred-address-types=InternalIP,...` (so it dials 10.10.0.1N, which is in the cert SANs), `--kubelet-use-node-status-port`, `--metric-resolution=15s`. No hostPath, no host network: a normal app pod, container_t. Open question: does firewalld let a pod (10.42.x.x) reach the kubelets on 10250.

([outputs/23](outputs/23-metrics-server-top.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f metrics-server.yaml
serviceaccount/metrics-server created
clusterrole.rbac.authorization.k8s.io/system:aggregated-metrics-reader created
clusterrole.rbac.authorization.k8s.io/system:metrics-server created
rolebinding.rbac.authorization.k8s.io/metrics-server-auth-reader created
clusterrolebinding.rbac.authorization.k8s.io/metrics-server:system:auth-delegator created
clusterrolebinding.rbac.authorization.k8s.io/system:metrics-server created
service/metrics-server created
deployment.apps/metrics-server created
apiservice.apiregistration.k8s.io/v1beta1.metrics.k8s.io created
tim@ctl-0:~$ kubectl -n kube-system rollout status deploy/metrics-server
deployment "metrics-server" successfully rolled out
tim@ctl-0:~$ kubectl top nodes
NAME     CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
kube-1   158m         7%       878Mi           23%
kube-2   133m         6%       742Mi           19%
kube-3   124m         6%       765Mi           20%
```

> **Finding:** the **APIService** `v1beta1.metrics.k8s.io` is API aggregation: the apiserver forwards /apis/metrics.k8s.io to the metrics-server pod. It rolled out without a hitch, so TLS to the kubelets works and firewalld lets pod to kubelet:10250 through. kube-1 is highest: it runs one coredns + metrics-server and was the first node.

> **Finding:** `top` MEMORY is the node's **working set** from the kubelet (cgroup memory minus inactive file cache), not `free`'s `used`. results.csv uses `used` (free -m) for all rounds, so both get noted, never mixed.

### Part 6: local-path-provisioner

v0.0.38, upstream manifest unchanged (`configs/cluster/part6/local-path-storage.yaml`). StorageClass `local-path`, `WaitForFirstConsumer` (the PV is made on the node where the pod lands), `reclaimPolicy: Delete`, path /opt/local-path-provisioner on every node. Not the default StorageClass.

How it works: a PVC appears, the provisioner starts a short **helper pod** (busybox) on the chosen node, which runs `mkdir -m 0777 -p $VOL_DIR` through a hostPath, then makes a hostPath PV pointing there.

> **Finding:** prediction: the helper pod is container_t and /opt is `usr_t`, so the mkdir may be denied. Even if it works, the app pod gets another MCS pair than the helper that made the dir. Applied unchanged to see what really happens.

Test: `configs/cluster/part6/pvc-test.yaml`, a 100Mi PVC and a busybox pod writing /data/hello. State 40 s later ([outputs/24](outputs/24-local-path-pending.txt)):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f local-path-storage.yaml
namespace/local-path-storage created
serviceaccount/local-path-provisioner-service-account created
role.rbac.authorization.k8s.io/local-path-provisioner-role created
clusterrole.rbac.authorization.k8s.io/local-path-provisioner-role created
rolebinding.rbac.authorization.k8s.io/local-path-provisioner-bind created
clusterrolebinding.rbac.authorization.k8s.io/local-path-provisioner-bind created
deployment.apps/local-path-provisioner created
storageclass.storage.k8s.io/local-path created
configmap/local-path-config created
tim@ctl-0:~$ kubectl apply -f pvc-test.yaml
persistentvolumeclaim/t-pvc created
pod/t-pvc created
tim@ctl-0:~$ kubectl get pvc,pod -o wide
NAME                          STATUS    VOLUME   CAPACITY   ACCESS MODES   STORAGECLASS   AGE
persistentvolumeclaim/t-pvc   Pending                                      local-path     40s
NAME           READY   STATUS      RESTARTS   AGE   IP          NODE     NOMINATED NODE
pod/t-kube-1   0/1     Completed   0          15m   10.42.0.3   kube-1   <none>
pod/t-kube-3   0/1     Completed   0          15m   10.42.2.3   kube-3   <none>
pod/t-pvc      0/1     Pending     0          40s   <none>      <none>   kube-1
tim@ctl-0:~$ kubectl -n local-path-storage get pods
NAME                                     READY   STATUS    RESTARTS   AGE
local-path-provisioner-85c99f997-mzjbx   1/1     Running   0          40s
```

> **Finding:** the PVC stays `Pending`. The scheduler picked kube-1 (NOMINATED NODE) and waits for the volume, that's WaitForFirstConsumer. No helper pod visible.

Provisioner log, PVC events and AVC on kube-1 ([outputs/25](outputs/25-local-path-selinux-denied.txt)):

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl -n local-path-storage logs deploy/local-path-provisioner
...
time="2026-12-12T18:47:37Z" level=info msg="Creating volume pvc-e17e9e24-..._default_t-pvc at kube-1:/opt/local-path-provisioner/pvc-e17e9e24-..._default_t-pvc"
time="2026-12-12T18:47:37Z" level=info msg="create the helper pod helper-pod-create-pvc-e17e9e24-... into local-path-storage"
time="2026-12-12T18:47:39Z" level=info msg="mkdir: can't create directory '/opt/local-path-provisioner/pvc-e17e9e24-..._default_t-pvc': Permission denied"
E1212 18:47:39 ... failed to create volume ...: helper pod ... failed: container helper-pod exited with code 1 (Error)
...
tim@ctl-0:~$ kubectl get events --field-selector involvedObject.name=t-pvc
LAST SEEN   TYPE      REASON                 OBJECT                        MESSAGE
2m57s       Normal    WaitForFirstConsumer   persistentvolumeclaim/t-pvc   waiting for first consumer to be created before binding
60s         Normal    Provisioning           persistentvolumeclaim/t-pvc   External provisioner is provisioning volume for claim "default/t-pvc"
58s         Warning   ProvisioningFailed     persistentvolumeclaim/t-pvc   failed to create volume ...: helper pod ... exited with code 1 (Error)
tim@kube-1:~$ sudo grep "avc:  denied" /var/log/audit/audit.log | tail -3
denied  { write } for  pid=14609 comm="mkdir" name="local-path-provisioner" dev="sda4" ino=17580114 scontext=system_u:system_r:container_t:s0:c623,c843 tcontext=system_u:object_r:usr_t:s0 tclass=dir permissive=0
denied  { write } for  pid=14943 comm="mkdir" name="local-path-provisioner" ... scontext=...container_t:s0:c211,c403 tcontext=...usr_t:s0
denied  { write } for  pid=15484 comm="mkdir" name="local-path-provisioner" ... scontext=...container_t:s0:c98,c875 tcontext=...usr_t:s0
```

> **Finding:** the helper retries (failures=3, threshold=15). The base dir exists (the kubelet made it via the hostPath, labelled usr_t like all of /opt), only the subdir fails. Each retry got a new MCS pair (new pod each time).

### Roadblock 3: local-path volumes vs SELinux

Symptom: PVC `Pending`, `ProvisioningFailed`, the pod waits on kube-1.

> **Finding:** the prediction. Helper pod = container_t, /opt/local-path-provisioner = usr_t, container_t may not write there.

> **Finding:** second layer (reasoned, not tested yet): MCS. A dir made by the helper (s0:cA,cB) can't be used by the app pod (s0:cC,cD). And the teardown helper has to delete files the app made with its own pair. So the label of the base dir **and** the level of the new dirs both matter.

Options:

1. base dir labelled `container_file_t` (semanage fcontext + restorecon on each node) + helper pod as `spc_t` with level `s0`. New dirs become `container_file_t:s0`, which every container_t pod may use. Teardown works because spc_t isn't MCS-bound. App pods stay container_t
2. only the base dir label, helper stays container_t: mkdir works, but the dir gets the helper's MCS pair, so the app pod is probably denied
3. skip local-path, use other storage (later: longhorn, nfs-csi)

How others do it, checked upstream:

- container-selinux (main) already has `/opt/local-path-provisioner(/.*)?` and `/var/local-path-provisioner(/.*)?` as `container_file_t:s0` in its file contexts ([container.fc](https://github.com/containers/container-selinux/blob/main/container.fc), added after [RH bug 2192323](https://bugzilla.redhat.com/show_bug.cgi?id=2192323)). k3s-selinux does the same for /var/lib/rancher/k3s/storage
- k3s's own local-storage manifest keeps the helper pod **container_t** and only widens its MCS range: `securityContext.seLinuxOptions.level: s0-s0:c0.c1023` ([k3s local-storage.yaml](https://github.com/k3s-io/k3s/blob/master/manifests/local-storage.yaml)). That's the fix for [k3s #10130](https://github.com/k3s-io/k3s/issues/10130): the helper couldn't delete PV dirs because of an MCS mismatch, the same second layer as above
- so the upstream way is narrower than option 1: no spc_t, just the full category range. New dirs get the low level s0 (usable by every pod), and the high end c0.c1023 dominates any app pod's pair, so teardown can delete
- our dir got `usr_t` because the kubelet created it (new dirs inherit the parent's type, file contexts only apply on restorecon)

Revised option 1 = the k3s way: label the base dir container_file_t + helper pod `level: s0-s0:c0.c1023`, type stays container_t.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ matchpathcon /opt/local-path-provisioner
/opt/local-path-provisioner	...:container_file_t:s0
tim@kube-1:~$ ls -dZ /opt/local-path-provisioner
system_u:object_r:usr_t:s0 /opt/local-path-provisioner
tim@kube-1:~$ rpm -q --qf '%{NVR}\n' container-selinux
container-selinux-2.250.0-1.el10
```

> **Finding:** Alma 10's policy already has the rule, the dir only has the wrong label because the kubelet created it. `restorecon` is enough, no semanage.

> **Decision:** the k3s way. Base dir created + restorecon on all three nodes (before the kubelet makes it), helper pod `seLinuxOptions.level: s0-s0:c0.c1023` in the staged manifest (the only change vs upstream).

The provisioner gives up after 15 failures (about one try per minute), so the test PVC and pod get deleted and made again ([outputs/26](outputs/26-local-path-bound.txt)):

<sub>bash · kube-1, bash · kube-2, bash · kube-3, fish · ctl-0</sub>
```console
tim@kube-1:~$ sudo restorecon -v /opt/local-path-provisioner
Relabeled /opt/local-path-provisioner from system_u:object_r:usr_t:s0 to system_u:object_r:container_file_t:s0
tim@kube-2:~$ sudo mkdir -p /opt/local-path-provisioner
tim@kube-2:~$ sudo restorecon -v /opt/local-path-provisioner
Relabeled /opt/local-path-provisioner from unconfined_u:object_r:usr_t:s0 to unconfined_u:object_r:container_file_t:s0
tim@kube-3:~$ sudo mkdir -p /opt/local-path-provisioner
tim@kube-3:~$ sudo restorecon -v /opt/local-path-provisioner
Relabeled /opt/local-path-provisioner from unconfined_u:object_r:usr_t:s0 to unconfined_u:object_r:container_file_t:s0
tim@ctl-0:~$ kubectl apply -f local-path-storage.yaml
...
configmap/local-path-config configured
...
tim@ctl-0:~$ kubectl delete -f pvc-test.yaml
persistentvolumeclaim "t-pvc" deleted
pod "t-pvc" deleted
tim@ctl-0:~$ kubectl apply -f pvc-test.yaml
persistentvolumeclaim/t-pvc created
pod/t-pvc created
tim@ctl-0:~$ kubectl get pvc,pod -o wide
NAME                          STATUS   VOLUME                                     CAPACITY   ACCESS MODES   STORAGECLASS
persistentvolumeclaim/t-pvc   Bound    pvc-c55ea40c-9b00-4a17-a426-232b28c180e6   100Mi      RWO            local-path
NAME        READY   STATUS    RESTARTS   AGE   IP           NODE
pod/t-pvc   1/1     Running   0          31s   10.42.0.19   kube-1
tim@ctl-0:~$ kubectl logs t-pvc
hello
tim@kube-1:~$ ls -Z /opt/local-path-provisioner/
system_u:object_r:container_file_t:s0 pvc-c55ea40c-9b00-4a17-a426-232b28c180e6_default_t-pvc
```

> **Finding:** kube-1's user part `system_u` = made by the kubelet, kube-2/3 `unconfined_u` = made by sudo mkdir.

> **Fix:** PVC `Bound`, and the app pod (container_t with its own pair) could write.

> **Finding:** the MCS reasoning holds. The new volume dir is `container_file_t:s0`, no category pair, because the helper's low level is s0. Pod IP 10.42.0.19: every failed helper pod used an IP from kube-1's /24, they're freed again.

Teardown, 15 s after the delete:

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl delete -f pvc-test.yaml
persistentvolumeclaim "t-pvc" deleted from default namespace
pod "t-pvc" deleted from default namespace
tim@ctl-0:~$ kubectl get pv
No resources found
tim@ctl-0:~$ kubectl -n local-path-storage get pods
local-path-provisioner-85c99f997-mzjbx   1/1     Running   0          37m
tim@kube-1:~$ ls -Z /opt/local-path-provisioner/
```

> **Fix:** no PV left, no failed helper pod, the base dir is empty. The teardown helper (s0-s0:c0.c1023) removed a dir holding the app pod's file (written with the app's pair): the k3s #10130 case works. Roadblock 3 solved, local-path done.

### Part 6: Traefik address

> **Decision:** Traefik gets its own LoadBalancer IP via kube-vip services mode, not hostPort on the control plane VIP. API and apps on separate IPs, like production, and Service type LoadBalancer as a learning point. Needs `svc_enable: "true"` in the kube-vip manifest on all three nodes.

> **Decision:** LoadBalancer IPs by hand, annotation `kube-vip.io/loadbalancerIPs`, Traefik on **10.10.0.20**. Not kube-vip-cloud-provider: an extra component in the RAM numbers for one IP, DNS wants a fixed IP anyway. Revisit at 3+ LoadBalancers. Lab IP plan: .1 gw, .10 API VIP, .11-.13 nodes, .20 Traefik.

> **Finding:** trade-offs: collisions are on us, client routes cover the /24 (other LAN devices hit the hairpin), `externalTrafficPolicy: Cluster` hides client IPs, firewalld forwarding to pods on other nodes is untested (possible roadblock 4).

kube-vip with `svc_enable: "true"` rolled out one node at a time, 20 s apart. The kubelet restarts the static pod on file change.

> **Finding:** all three `Running`, ages 50/29/5 s. `get nodes` through the VIP kept working during the rollout.

### Part 6: Traefik

Versions: Helm v4.3.3 upstream, traefik chart **43.2.0** = Traefik **v3.8.1**. ctl-0 runs helm **4.3.0** from the distro repo, fine. Chart defaults checked in values.yaml: Deployment, `replicas: 1`, IngressClass `traefik` with `isDefaultClass: true`, Service `type: LoadBalancer`, entrypoints web 8000 (exposed 80), websecure 8443 (exposed 443), PDB off.

Our values (`configs/cluster/part6/traefik-values.yaml`): only `service.annotations: kube-vip.io/loadbalancerIPs: 10.10.0.20`.

> **Finding:** open question: traffic to 10.10.0.20:80 comes in on eth0 (zone public, only ssh + 6443 open), kube-proxy DNATs it to the pod in PREROUTING, then it's forwarded. Does firewalld let that through?

([outputs/27](outputs/27-traefik-install.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ helm repo add traefik https://traefik.github.io/charts
"traefik" has been added to your repositories
tim@ctl-0:~$ helm install traefik traefik/traefik --version 43.2.0 -n traefik --create-namespace \
    -f traefik-values.yaml
I1212 20:33:29 warnings.go:107] "Warning: x-kubernetes-list-type: set for items of type \"object\" is not supported by server-side apply or CEL validation rules"
NAME: traefik
LAST DEPLOYED: Sat Dec 12 20:33:31 2026
NAMESPACE: traefik
STATUS: deployed
REVISION: 1
DESCRIPTION: Install complete
NOTES:
traefik with docker.io/traefik:v3.8.1 has been deployed successfully on traefik namespace!
tim@ctl-0:~$ kubectl -n traefik get pod,svc -o wide
NAME                           READY   STATUS    RESTARTS   AGE   IP           NODE
pod/traefik-55974d678c-bl52w   1/1     Running   0          30s   10.42.0.21   kube-1
NAME              TYPE           CLUSTER-IP      EXTERNAL-IP   PORT(S)                      AGE
service/traefik   LoadBalancer   10.43.180.101   10.10.0.20    80:31618/TCP,443:31244/TCP   30s
tim@ctl-0:~$ curl -s -m5 -o /dev/null -w "%{http_code}\n" http://10.10.0.20/
404
```

> **Finding:** the CRD warning is cosmetic: the chart's CRD schema vs the apiserver's validation, nothing to do.

> **Finding:** kube-vip picked up the annotation, EXTERNAL-IP is 10.10.0.20. NodePorts come for free with type LoadBalancer. **404** = Traefik answers, no routes yet. Path: ctl-0, route, pve-3, .20 (ARP from the kube-vip leader), kube-proxy DNAT, pod.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ ip -br -4 addr show eth0
eth0             ...   10.10.0.11/24 10.10.0.10/32 10.10.0.20/32
```

> **Finding:** kube-2 + kube-3 have only their own address. kube-vip adds the VIPs as /32 on the leader and answers ARP for them. With `vip_leaderelection` + services mode, one leader holds the API VIP **and** the service IPs. So the 404 never crossed nodes, the forwarding question is still open.

Old test pods cleaned up:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl delete pod t-kube-1 t-kube-3
```

### Move Traefik off kube-1: the join taint

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl cordon kube-1
node/kube-1 cordoned
tim@ctl-0:~$ kubectl -n traefik rollout restart deploy/traefik
deployment.apps/traefik restarted
tim@ctl-0:~$ kubectl -n traefik rollout status deploy/traefik
... 1 old replicas are pending termination...
^C
tim@ctl-0:~$ kubectl uncordon kube-1
node/kube-1 uncordoned
```

> **Finding:** the rollout hung for over 2 min. `get pods` showed the new pod `traefik-7f74b959f7-btpfg` as `ContainerCreating` for 2m28s **on kube-1**, although kube-1 was cordoned. The old pod stayed `Running` (maxUnavailable 0 keeps it until the new one is Ready, so no outage).

Events and the new pod's tolerations ([outputs/28](outputs/28-traefik-rollout-taints.txt)):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n traefik get events --sort-by=.lastTimestamp
LAST SEEN   TYPE     REASON            OBJECT                         MESSAGE
...
3m9s   Warning  FailedScheduling  pod/traefik-7f74b959f7-btpfg   0/3 nodes are available: 1 node(s) were unschedulable, 2 node(s) had untolerated taint(s). preemption: 0/3 nodes are available: 3 Preemption is not helpful for scheduling.
3m9s   Normal   SuccessfulCreate  replicaset/traefik-7f74b959f7  Created pod: traefik-7f74b959f7-btpfg
3m9s   Normal   ScalingReplicaSet deployment/traefik             Scaled up replica set traefik-7f74b959f7 from 0 to 1
41s    Warning  FailedScheduling  pod/traefik-7f74b959f7-btpfg   0/3 nodes are available: 3 node(s) had untolerated taint(s). ...
41s    Normal   Scheduled         pod/traefik-7f74b959f7-btpfg   Successfully assigned traefik/traefik-7f74b959f7-btpfg to kube-1
40s    Normal   Pulled            pod/traefik-7f74b959f7-btpfg   Container image "docker.io/traefik:v3.8.1" already present on machine
40s    Normal   Started           pod/traefik-7f74b959f7-btpfg   Container started
30s    Normal   Killing           pod/traefik-55974d678c-bl52w   Stopping container traefik
30s    Normal   ScalingReplicaSet deployment/traefik             Scaled down replica set traefik-55974d678c from 1 to 0
tim@ctl-0:~$ kubectl -n traefik get pod traefik-7f74b959f7-btpfg -o jsonpath='{.spec.tolerations}'
[{"effect":"NoExecute","key":"node.kubernetes.io/not-ready","operator":"Exists","tolerationSeconds":300},{"effect":"NoExecute","key":"node.kubernetes.io/unreachable","operator":"Exists","tolerationSeconds":300}]
```

> **Finding:** the new pod sat **Pending** the whole time, not on kube-1. After the uncordon kube-1 still had the cordon taint for a moment, then the pod got scheduled there. The `ContainerCreating` was a snapshot right after scheduling. Tolerations: only the default not-ready/unreachable (300 s) ones every pod gets.

([outputs/29](outputs/29-taints-removed.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get nodes -o custom-columns=NODE:.metadata.name,TAINTS:.spec.taints
NODE     TAINTS
kube-1   <none>
kube-2   [map[effect:NoSchedule key:node-role.kubernetes.io/control-plane]]
kube-3   [map[effect:NoSchedule key:node-role.kubernetes.io/control-plane]]
```

> **Finding:** cause: kube-2 and kube-3 still carry the **control-plane taint**. cluster.yaml's `taints: []` sits in the **InitConfiguration**, which only applies to kube-1. The joins ran with flags only, no JoinConfiguration, so kubeadm gave kube-2/3 its default taint. Every app pod in the lab ran on kube-1 so far (local-path test, Traefik). The t-kube-N test pods only worked because `nodeName` skips the scheduler. coredns, flannel and kube-proxy tolerate the taint, so they were spread.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl taint nodes kube-2 kube-3 node-role.kubernetes.io/control-plane:NoSchedule-
node/kube-2 untainted
node/kube-3 untainted
tim@ctl-0:~$ kubectl get nodes -o custom-columns=NODE:.metadata.name,TAINTS:.spec.taints
NODE     TAINTS
kube-1   <none>
kube-2   <none>
kube-3   <none>
```

> **Fix:** the trailing `-` removes the taint. All three nodes take app pods now, the "no workers, every node runs apps" decision is true for the whole cluster.

> **Fix:** for a rebuild: `configs/node/join.yaml` drafted, a JoinConfiguration with `nodeRegistration.taints: []`, the VIP endpoint, the patches dir and placeholders for token, CA hash and certificate key (filled in on the node, never stored). Untested so far.

> **Finding:** kubeadm's InitConfiguration and JoinConfiguration are separate. Settings in one don't reach nodes that use the other. Check every node's state (like the taints column above), not just the one the config was tested on.

Same rollout again, now with somewhere to go ([outputs/30](outputs/30-traefik-cross-node.txt)):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl cordon kube-1
node/kube-1 cordoned
tim@ctl-0:~$ kubectl -n traefik rollout restart deploy/traefik
deployment.apps/traefik restarted
tim@ctl-0:~$ kubectl -n traefik rollout status deploy/traefik
deployment "traefik" successfully rolled out
tim@ctl-0:~$ kubectl uncordon kube-1
node/kube-1 uncordoned
tim@ctl-0:~$ kubectl -n traefik get pods -o wide
NAME                       READY   STATUS        RESTARTS   AGE     IP           NODE
traefik-58f47cd4c5-trzrk   1/1     Running       0          19s     10.42.1.4    kube-2
traefik-7f74b959f7-btpfg   1/1     Terminating   0          5m40s   10.42.0.22   kube-1
tim@ctl-0:~$ curl -s -m5 -o /dev/null -w "%{http_code}\n" http://10.10.0.20/
404
```

> **Finding:** rollout done in about 20 s plus the old pod's graceful shutdown. The path across nodes works with firewalld as it is: ctl-0, kube-1 (holds .20), kube-proxy DNAT to 10.42.1.4, flannel VXLAN, kube-2, pod. No roadblock 4. Why firewalld allows it is worth a look (kube-proxy's iptables rules vs firewalld's nftables table, the `trusted` zone with the pod + service ranges).

> **Finding:** Part 6 done for round 1: kubelet serving certs, metrics-server (`top` works), local-path (bind + cleanup under SELinux), kube-vip services mode, Traefik on 10.10.0.20 reachable from the LAN across nodes.

### Part 7: test 1, whoami

> **Decision:** test app `traefik/whoami` in every round. Same app, so differences come only from CRI/CNI. It answers with pod name + IP, so balancing and failover are visible. Rejected: nginx (all replicas look alike), podinfo (more RAM noise), the real workload per round (noise, 6x the effort, secrets + a second DNS in the lab). The real workload runs once on the winner (Part 9). No extra Postgres per round.

`configs/cluster/part7/whoami.yaml`: namespace demo, Deployment 3 replicas whoami v1.12.0, topologySpreadConstraints maxSkew 1 per hostname with `ScheduleAnyway` (one per node, but still runs when a node is down), readinessProbe on /health, requests 10m/16Mi, limit 32Mi, Service ClusterIP :80, Ingress class traefik, no host, path /.

([outputs/31](outputs/31-whoami-first.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f whoami.yaml
namespace/demo created
deployment.apps/whoami created
service/whoami created
ingress.networking.k8s.io/whoami created
tim@ctl-0:~$ kubectl -n demo rollout status deploy/whoami
deployment "whoami" successfully rolled out
tim@ctl-0:~$ kubectl -n demo get pod,svc,ingress -o wide
NAME                          READY   STATUS    RESTARTS   AGE   IP           NODE
pod/whoami-7744cf56d4-4qrhw   1/1     Running   0          4s    10.42.2.4    kube-3
pod/whoami-7744cf56d4-8h2ht   1/1     Running   0          4s    10.42.0.23   kube-1
pod/whoami-7744cf56d4-vhcq2   1/1     Running   0          4s    10.42.1.5    kube-2
...
service/whoami   ClusterIP   10.43.111.116   <none>        80/TCP    4s    app=whoami
...
ingress.networking.k8s.io/whoami   traefik   *       10.10.0.20   80      4s
tim@ctl-0:~$ for i in (seq 6); curl -s http://10.10.0.20/ | grep -E '^(Hostname|IP): .*(whoami|10\.42)'; end
Hostname: whoami-7744cf56d4-8h2ht
IP: 10.42.0.23
Hostname: whoami-7744cf56d4-vhcq2
IP: 10.42.1.5
...
```

> **Finding:** 6 requests alternate strictly between the kube-1 and kube-2 pods, the kube-3 pod (10.42.2.4) never answered.

A little later:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for i in (seq 9); curl -s http://10.10.0.20/ | grep Hostname; end
Hostname: whoami-7744cf56d4-vhcq2
Hostname: whoami-7744cf56d4-4qrhw
Hostname: whoami-7744cf56d4-8h2ht
Hostname: whoami-7744cf56d4-4qrhw
Hostname: whoami-7744cf56d4-8h2ht
Hostname: whoami-7744cf56d4-vhcq2
Hostname: whoami-7744cf56d4-8h2ht
Hostname: whoami-7744cf56d4-vhcq2
Hostname: whoami-7744cf56d4-4qrhw
```

> **Finding:** each pod 3x. It was timing: the kube-3 pod got Ready last and joined Traefik's list a moment after the rollout. The order isn't strict a-b-c: Traefik's default balancer is weighted round robin and the order shifts, the share is even.

### Test 2: NetworkPolicy

`configs/cluster/part7/netpol.yaml`: `deny-all` (podSelector {} + policyTypes Ingress, no rules = nothing in) and `allow-traefik` (from pods `app.kubernetes.io/name: traefik` in the namespace labelled `kubernetes.io/metadata.name: traefik`, port 80).

> **Finding:** expectation for round 1: flannel doesn't enforce NetworkPolicies. The API accepts the objects (they're just data), but nothing programs them into the node.

([outputs/32](outputs/32-netpol-flannel.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl run t-client --image=busybox ...
pod/t-client created
tim@ctl-0:~$ kubectl wait --for=condition=Ready pod/t-client
pod/t-client condition met
tim@ctl-0:~$ kubectl apply -f netpol.yaml
networkpolicy.networking.k8s.io/deny-all created
networkpolicy.networking.k8s.io/allow-traefik created
tim@ctl-0:~$ kubectl exec t-client -- wget -qO- -T 3 http://whoami.demo.svc.cluster.local/ | grep Hostname
Hostname: whoami-7744cf56d4-vhcq2
tim@ctl-0:~$ curl -s -m5 http://10.10.0.20/ | grep Hostname
Hostname: whoami-7744cf56d4-vhcq2
```

> **Finding:** round 1 result: `netpol_ok = no`. The pod in namespace default got through, it should have been blocked. flannel has no policy engine. The dangerous part: no error, no warning, `kubectl get netpol` looks fine. A cluster on flannel looks protected and isn't. The policies stay in place: same YAML for rounds 2 and 3, where they should start to bite.

Traefik here is the same reverse proxy as on the docker hosts, but it reads Ingress objects from the API instead of docker labels or files (ingress controller): one way in for all apps, TLS later with cert-manager, middlewares.

> **Decision:** Traefik **3 replicas**, one per node (Deployment + topologySpreadConstraints maxSkew 1 ScheduleAnyway, like whoami). 2 already survives one node loss (3 nodes only survive one anyway). 3 adds a local Traefik on the VIP node (no overlay hop) and makes `externalTrafficPolicy: Local` possible (real client IPs). `externalTrafficPolicy` stays `Cluster` for now.

([outputs/27](outputs/27-traefik-install.txt))

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ helm upgrade traefik traefik/traefik --version 43.2.0 -n traefik -f traefik-values.yaml
Release "traefik" has been upgraded. Happy Helming!
...
LAST DEPLOYED: Sat Dec 12 20:49:11 2026
...
STATUS: deployed
REVISION: 2
tim@ctl-0:~$ kubectl -n traefik rollout status deploy/traefik
deployment "traefik" successfully rolled out
tim@ctl-0:~$ kubectl -n traefik get pods -o wide
...
traefik-57cf4d658-dnzx7    1/1     Running       0          35s     10.42.0.24   kube-1
traefik-57cf4d658-js4jg    1/1     Running       0          12s     10.42.1.6    kube-2
traefik-57cf4d658-p48sr    1/1     Running       0          23s     10.42.2.7    kube-3
traefik-58f47cd4c5-trzrk   1/1     Terminating   0          8m44s   10.42.1.4    kube-2
tim@ctl-0:~$ curl -s -m5 http://10.10.0.20/ | grep Hostname
Hostname: whoami-7744cf56d4-8h2ht
```

> **Finding:** rolling update one pod at a time (maxSurge 1, maxUnavailable 0), whoami still answers. `helm rollback traefik 1` would undo it.

### Test 3: node failure, run 1 (kube-3)

What happens by default when a node dies: the kubelet stops renewing its node Lease. The node lifecycle controller marks the node NotReady after `node-monitor-grace-period` and taints it `node.kubernetes.io/unreachable:NoExecute`. Its pods turn Ready=false (out of the Service endpoints) but stay bound to the dead node until their toleration for that taint runs out (default 300 s, the two tolerations every pod gets, seen in outputs/28). Then they get evicted and the Deployment makes new ones elsewhere. So roughly grace period + 5 min.

`tools/failover-watch.sh` runs on ctl-0 and writes one line per second: time, curl through Traefik (pod name or FAIL), node states, whoami pods with node + status.

Plan: stop kube-3 hard (power cut, no clean shutdown). kube-3 holds a whoami pod and a Traefik pod but not the VIPs, so this measures pod failover alone.

> **Fix:** fish: `The 'and' command can not be used immediately after a backgrounded job`. fish doesn't chain after `&`. Start the script as a background job, then `tail` as its own statement with `;`.

<sub>fish · ctl-0, bash · pve-3</sub>
```console
tim@ctl-0:~$ tools/failover-watch.sh > ~/failover-r1.log &; tail -f ~/failover-r1.log
root@pve-3:~# qm stop 183
```

Excerpt from the full log, [outputs/33](outputs/33-failover-r1-kube-3.log) (334 lines):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat ~/failover-r1.log
...
20:51:01 web=whoami-7744cf56d4-8h2ht | kube-1=Ready kube-2=Ready kube-3=Ready  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:02 web=FAIL | kube-1=Ready kube-2=Ready kube-3=Ready  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:05 web=FAIL | kube-1=Ready kube-2=Ready kube-3=Ready  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:08 web=whoami-7744cf56d4-vhcq2 | kube-1=Ready kube-2=Ready kube-3=Ready  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:09 web=FAIL | kube-1=Ready kube-2=Ready kube-3=Ready  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
...
20:51:43 web=FAIL | kube-1=Ready kube-2=Ready kube-3=Ready  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:47 web=FAIL | kube-1=Ready kube-2=Ready kube-3=NotReady  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:50 web=FAIL | kube-1=Ready kube-2=Ready kube-3=NotReady  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:51:53 web=whoami-7744cf56d4-8h2ht | kube-1=Ready kube-2=Ready kube-3=NotReady  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
...
20:56:48 web=whoami-7744cf56d4-vhcq2 | kube-1=Ready kube-2=Ready kube-3=NotReady  | 4qrhw@kube-3:Running 8h2ht@kube-1:Running vhcq2@kube-2:Running
20:56:49 web=whoami-7744cf56d4-vhcq2 | kube-1=Ready kube-2=Ready kube-3=NotReady  | 4qrhw@kube-3:Terminating 8h2ht@kube-1:Running p6zd6@kube-2:ContainerCreating vhcq2@kube-2:Running
20:56:50 web=whoami-7744cf56d4-8h2ht | kube-1=Ready kube-2=Ready kube-3=NotReady  | 4qrhw@kube-3:Terminating 8h2ht@kube-1:Running p6zd6@kube-2:Running vhcq2@kube-2:Running
...
```

Ctrl+C only ended the `tail`, the script kept logging in the background. FAIL lines are about 3 s apart (curl's 2 s timeout + the kubectl calls), so sampling is coarser while it fails. Timeline relative to the stop at 20:51:01:

| time | +s | what |
|---|---|---|
| 20:51:02 | +1 | first failed request |
| 20:51:02-20:51:50 | | 14 of 20 samples FAIL (70 %, the two-coin-flips estimate was ~56 %) |
| 20:51:47 | **+46** | kube-3 `NotReady` |
| 20:51:53 | +52 | requests all fine again, the dead pods are out of the endpoints. No FAIL after that |
| 20:56:49 | **+348** | eviction (NotReady + 302 s = the 300 s toleration): old pod `Terminating`, new pod p6zd6 on **kube-2** `ContainerCreating` |
| 20:56:50 | **+349** | new pod `Running` |

> **Finding:** more than a third of the requests fail before NotReady. Two independent coin flips: kube-proxy on kube-1 sends 1/3 of the .20 traffic to the dead **Traefik** pod on kube-3, and the living Traefiks send 1/3 to the dead **whoami** pod. Nothing notices a dead pod until the node is NotReady (~46 s, the node-monitor grace period), because readiness probes are run by the dead node's own kubelet.

> **Finding:** round 1 numbers: user-visible disruption **~50 s** (partial, ~70 % of requests failing), back to 3 replicas after **349 s** (failover_s for results.csv). The disruption ends at NotReady, not at the eviction: for a stateless app with replicas the 5 min only cost capacity, not availability.

> **Finding:** the new pod landed on kube-2, which now runs two whoami pods (ScheduleAnyway allowed it). The old pod stays `Terminating` until kube-3's kubelet comes back and confirms it's dead. Kubernetes never assumes a pod on an unreachable node is gone (it could still be running and writing). For StatefulSets that's why a dead node blocks the replacement entirely. Kubernetes does not move pods back when kube-3 returns, the spread only applies at scheduling.

<sub>bash · pve-3, fish · ctl-0</sub>
```console
root@pve-3:~# qm start 183
generating cloud-init ISO
tim@ctl-0:~$ tail -2 ~/failover-r1.log
20:59:44 web=whoami-7744cf56d4-8h2ht | kube-1=Ready kube-2=Ready kube-3=Ready  | 8h2ht@kube-1:Running p6zd6@kube-2:Running vhcq2@kube-2:Running
20:59:46 web=whoami-7744cf56d4-p6zd6 | kube-1=Ready kube-2=Ready kube-3=Ready  | 8h2ht@kube-1:Running p6zd6@kube-2:Running vhcq2@kube-2:Running
```

> **Finding:** pve regenerates the cloud-init ISO on every start. 60 s later kube-3 is `Ready` and the Terminating pod 4qrhw is gone (kube-3's kubelet came back and confirmed it). Placement stays kube-1 1, kube-2 2, kube-3 0, requests fine throughout.

Where the eviction dial lives and what it costs:

- **per pod**: the tolerations `node.kubernetes.io/not-ready` + `node.kubernetes.io/unreachable` with `tolerationSeconds` in the pod template. Every pod without its own gets 300 s added by the `DefaultTolerationSeconds` admission plugin (what outputs/28 showed)
- **cluster default**: kube-apiserver `--default-not-ready-toleration-seconds` / `--default-unreachable-toleration-seconds` (kubeadm: ClusterConfiguration `apiServer.extraArgs`), changes the 300 for every pod that doesn't set its own
- **the NotReady part (the 46 s)**: kube-controller-manager `--node-monitor-grace-period`, cluster wide only
- cost of a short dial: a reboot (kernel update ~1-2 min) or a network blip already evicts everything on the node, pods churn, and the other two nodes have to take a whole node's pods at once. Pods with a local-path volume can't move anyway (the PV is pinned to its node). The gain for stateless apps with replicas is small: availability came back at NotReady, the dial only speeds up getting capacity back. It pays for singletons (1 replica), where the outage lasts until the eviction

What this means for the planned workload (to verify in Part 9):

- the user-visible part is the ~46 s until NotReady, not the 300 s. During it, kube-proxy and Traefik keep sending a share of the traffic to the dead node's pods
- cluster DNS with 2 replicas: like whoami, but DNS is less forgiving. About half the queries time out for ~50 s if a DNS pod dies with its node. Candidate for a shorter `node-monitor-grace-period` or a node-local answer path. Biggest real impact
- stateless apps with replicas (Traefik x3, an SSO server x2): ~50 s partial errors, then fine. The 300 s only cost capacity
- CNPG Postgres: CNPG fails over by itself (promotes a replica) once the primary pod is seen as not ready, it doesn't wait for the eviction. The dead primary's local-path PV is pinned to the dead node, it rejoins as a replica when the node is back. That's why local-path + CNPG works
- singletons with a local-path volume (1 replica + PVC): no failover at all, the pod can't run elsewhere because its volume is on the dead node, no toleration helps. Rule for the deploy: state into CNPG/S3, or Longhorn later, or accept the outage
- flannel in **k3s** is not the same as this round: k3s embeds kube-router's NetworkPolicy controller, so k3s + flannel does enforce policies. Round 5 will show it

> **Decision:** keep 300 s as the default, set short tolerations only on stateless singletons without volumes, design stateful apps around CNPG instead of node-bound volumes. No second run with a tuned toleration for now.

### Test 4: drain + uncordon

Drain = cordon + evict every pod (except DaemonSet pods) through the eviction API, which honours PodDisruptionBudgets and lets each pod shut down gracefully (unlike the crash in test 3). The planned way to take a node out for updates.

Target kube-2: it holds 2 whoami pods (after test 3) and Traefik. The watch script keeps running, so any failed request shows up. Expectation: no failed requests (pods leave the endpoints before they stop). No PodDisruptionBudgets exist yet, so drain may evict both whoami pods on kube-2 at once.

Started at 21:05:57, done at 21:06:04 ([outputs/34](outputs/34-drain-kube-2.txt)):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl drain kube-2 --ignore-daemonsets
node/kube-2 cordoned
Warning: ignoring DaemonSet-managed Pods: kube-flannel/kube-flannel-ds-nzs4f, kube-system/kube-proxy-v5dv9
evicting pod traefik/traefik-57cf4d658-zrntk
evicting pod demo/whoami-7744cf56d4-p6zd6
evicting pod demo/whoami-7744cf56d4-vhcq2
evicting pod traefik/traefik-57cf4d658-js4jg
evicting pod kube-system/coredns-fc6b7c4f-5mgsh
pod/whoami-7744cf56d4-vhcq2 evicted
pod/whoami-7744cf56d4-p6zd6 evicted
pod/coredns-fc6b7c4f-5mgsh evicted
pod/traefik-57cf4d658-zrntk evicted
pod/traefik-57cf4d658-js4jg evicted
node/kube-2 drained
tim@ctl-0:~$ kubectl get pods -A -o wide | grep -E 'whoami|traefik-'
demo      whoami-7744cf56d4-8h2ht    1/1  Running  0  21m  10.42.0.23  kube-1
demo      whoami-7744cf56d4-dqpv4    1/1  Running  0  7s   10.42.2.9   kube-3
demo      whoami-7744cf56d4-smv82    1/1  Running  0  7s   10.42.2.8   kube-3
traefik   traefik-57cf4d658-dnzx7    1/1  Running  0  16m  10.42.0.24  kube-1
traefik   traefik-57cf4d658-rx2t8    0/1  Running  0  7s   10.42.2.10  kube-3
traefik   traefik-57cf4d658-wq965    0/1  Running  0  7s   10.42.2.11  kube-3
tim@ctl-0:~$ grep -c "web=FAIL" ~/failover-r1.log
15
```

> **Finding:** **7 s**. kube-2 had 2 Traefik pods (it picked up kube-3's Traefik in test 3). Everything went to **kube-3**, the only node with room by the spread rule. The two new Traefiks were still `0/1`: for a few seconds only one Traefik carried everything.

> **Finding:** FAIL count 14 after test 3, now 15: **one failed request during the drain**, expected zero.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ grep -A3 '^21:05:56' ~/failover-r1.log
21:05:56 web=whoami-7744cf56d4-8h2ht | kube-1=Ready kube-2=Ready kube-3=Ready  | 8h2ht@kube-1:Running p6zd6@kube-2:Running vhcq2@kube-2:Running
21:05:57 web=FAIL | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | 8h2ht@kube-1:Running dqpv4@kube-3:Running smv82@kube-3:Running
21:06:01 web=whoami-7744cf56d4-8h2ht | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | 8h2ht@kube-1:Running dqpv4@kube-3:Running smv82@kube-3:Running
...
```

> **Finding:** the FAIL is at 21:05:57, the second the drain started. The next sample is 4 s later, so curl ran into its 2 s timeout (no answer at all, not a quick error). At that sample both old whoami pods are already gone from the list (whoami exits at once on SIGTERM). From 21:06:01 on everything answers.

> **Finding:** likely the termination race. A pod gets SIGTERM while the endpoint removal travels to kube-proxy and Traefik, so a request that still picked it fails. The data can't tell whether the lost request went to a stopping whoami pod or, via kube-proxy, to a stopping Traefik pod (2 of 3 Traefiks were evicted in the same second). A timeout rather than a 502 points to a packet sent to a pod IP that no longer answers. Same cure for both: a short `preStop` sleep + PDBs.

> **Finding:** without PodDisruptionBudgets, drain evicts every replica on the node at once (here 2 of 3 whoami, 2 of 3 Traefik). A PDB (`maxUnavailable: 1`) makes drain wait for each replacement to be ready first.

> **Fix:** `tools/failover-watch.sh` now records the HTTP code and the time per request (`000` after 2 s = no answer, a fast `502`/`503` = Traefik had no live backend), so later rounds can tell the two apart.

Round 1 drain result: **7 s, 1 lost request**, without PDBs or preStop hooks.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl uncordon kube-2
node/kube-2 uncordoned
```

> **Finding:** kube-2 `Ready` without SchedulingDisabled, but empty: whoami kube-1 + 2x kube-3, Traefik the same. Nothing moves back by itself. Rebalancing after maintenance is a deliberate step: `rollout restart` per Deployment, or the descheduler for whole clusters.

### Rebalance and the hard spread rule

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n demo rollout restart deploy/whoami
deployment.apps/whoami restarted
tim@ctl-0:~$ kubectl -n traefik rollout restart deploy/traefik
deployment.apps/traefik restarted
tim@ctl-0:~$ kubectl -n kube-system rollout restart deploy/coredns
deployment.apps/coredns restarted
```

> **Finding:** not balanced. whoami kube-2 x2 + kube-3, Traefik kube-2 x2 + kube-3, coredns kube-2 + kube-3. kube-1 got nothing.

> **Finding:** two effects (reasoned). 1) The spread's `labelSelector` (`app: whoami`) also counts the **old** pods of the rollout. While new pods get placed, old ones still sit on kube-1 and kube-3, so kube-2 looks emptiest again and again. The upstream fix is `matchLabelKeys: [pod-template-hash]`: count only pods of the same revision. 2) `ScheduleAnyway` makes the spread only one score among others. NodeResourcesBalancedAllocation / LeastAllocated prefer less loaded nodes, and kube-1 is the busiest (VIP holder, init node, highest RAM in `top`). A soft rule loses against that.

Options: (a) `matchLabelKeys: [pod-template-hash]` and keep ScheduleAnyway (fixes the rollout counting, still soft), (b) additionally `whenUnsatisfiable: DoNotSchedule` + `nodeTaintsPolicy: Honor` (hard one per node, a dead or tainted node doesn't count as an empty domain, so pods still reschedule when a node dies).

> **Decision:** (b) for whoami and Traefik: `whenUnsatisfiable: DoNotSchedule`, `nodeTaintsPolicy: Honor`, `matchLabelKeys: [pod-template-hash]`. Updated `configs/cluster/part7/whoami.yaml` and `configs/cluster/part6/traefik-values.yaml`.

Why Honor keeps failover working: a dead node gets `node.kubernetes.io/unreachable` as **NoSchedule** (TaintNodesByCondition) and as NoExecute. The default tolerations only cover NoExecute, so with Honor the dead node drops out of the spread calculation and the replacement may go to a node that already has one. Without Honor the dead node would count as an empty domain and the replacement would stay Pending.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f whoami.yaml
...
deployment.apps/whoami configured
...
tim@ctl-0:~$ helm upgrade traefik traefik/traefik --version 43.2.0 -n traefik -f traefik-values.yaml
Release "traefik" has been upgraded. Happy Helming!
...
LAST DEPLOYED: Sat Dec 12 21:11:44 2026
...
STATUS: deployed
REVISION: 3
```

> **Fix:** both rolled out: whoami and Traefik exactly one each on kube-1/2/3. The hard rule works on a rollout restart, where the soft one left kube-1 empty.

### Test 5: etcd snapshot + restore

Plan: `etcdctl snapshot save` inside etcd-kube-1, written to /var/lib/etcd/lab-snapshot.db (the only host dir the pod mounts, next to `member/`, not inside it). `etcdutl snapshot status`, `etcdutl snapshot restore` into a scratch dir /var/lib/etcd/lab-restore, look at what came out, delete both. etcdctl talks to the running etcd over TLS (the etcd CA certs, shown as `...` below), etcdutl works on the file offline.

> **Finding:** the snapshot holds every Secret in the cluster (base64, not encrypted: no encryption at rest configured, kubeadm's default). It never leaves kube-1 and gets deleted after the test. For prod: encryption at rest (`--encryption-provider-config`), or the snapshot files are as sensitive as the password vault.

([outputs/35](outputs/35-etcd-snapshot-restore.txt))

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system exec etcd-kube-1 -- etcdctl ... snapshot save /var/lib/etcd/lab-snapshot.db
{"msg":"fetched snapshot","endpoint":"https://127.0.0.1:2379","size":"14 MB","took":"256.086444ms","etcd-version":"3.7.0"}
Snapshot saved at /var/lib/etcd/lab-snapshot.db
Server version 3.7.0
tim@ctl-0:~$ kubectl -n kube-system exec etcd-kube-1 -- etcdutl snapshot status /var/lib/etcd/lab-snapshot.db -w table
┌──────────┬──────────┬────────────┬────────────┬─────────┐
│   HASH   │ REVISION │ TOTAL KEYS │ TOTAL SIZE │ VERSION │
├──────────┼──────────┼────────────┼────────────┼─────────┤
│ ecbf3e41 │    22798 │        826 │      14 MB │   3.7.0 │
└──────────┴──────────┴────────────┴────────────┴─────────┘
tim@ctl-0:~$ kubectl -n kube-system exec etcd-kube-1 -- etcdutl snapshot restore /var/lib/etcd/lab-snapshot.db \
    --data-dir /var/lib/etcd/lab-restore
restoring snapshot {"wal-dir": "/var/lib/etcd/lab-restore/member/wal", "data-dir": "/var/lib/etcd/lab-restore", "snap-dir": "/var/lib/etcd/lab-restore/member/snap"}
Trimming membership information from the backend...
added member {"cluster-id": "cdf818194e3a8c32", "local-member-id": "0", "added-peer-id": "8e9e05c52164694d", "added-peer-peer-urls": ["http://localhost:2380"], "added-peer-is-learner": false}
restored snapshot
tim@kube-1:~$ sudo ls -la /var/lib/etcd/
...
drwx------.  3 root root       20 Dec 12 20:14 lab-restore
-rw-------.  1 root root 13688864 Dec 12 20:14 lab-snapshot.db
drwx------.  4 root root       29 Dec 12 18:17 member
tim@kube-1:~$ sudo ls /var/lib/etcd/lab-restore/member
snap  wal
tim@kube-1:~$ sudo du -sh /var/lib/etcd/member /var/lib/etcd/lab-restore
136M    /var/lib/etcd/member
75M    /var/lib/etcd/lab-restore
```

> **Finding:** `snapshot save` took **256 ms** for **14 MB**, 826 keys. The restore takes 75 MB on disk (14 MB db + preallocated WAL segments), the live member dir is 136 MB (more WAL). The restore **trims the membership** and makes a fresh one-member cluster with a new cluster-id and peer `http://localhost:2380` (defaults, since no `--name`/`--initial-cluster` given). A real disaster restore passes those per member (or restores one member and joins the others fresh), and every etcd must start from the same snapshot.

A real restore on kubeadm: stop the static pods (move the manifests out of /etc/kubernetes/manifests), restore into a new data dir on each member with its own `--name`/`--initial-advertise-peer-urls` and the shared `--initial-cluster`, point etcd.yaml's hostPath at it, manifests back. Not done here, the lab cluster stays. A CKA exercise for later.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo rm -rf /var/lib/etcd/lab-snapshot.db /var/lib/etcd/lab-restore
tim@kube-1:~$ sudo ls /var/lib/etcd
member
```

### Test 6 prep: RAM measurement

`tools/measure.sh` is the RAM measurement for every round and defines the results.csv columns: used_mb from `free -m`, kubepods_mb from kubepods.slice `memory.current`, cp_mb = etcd + apiserver + controller-manager + scheduler working set from `kubectl top`.

First run at 21:15:19, too early (3.5 min after the last install, not 15). Preliminary, not the round value:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ tools/measure.sh
kube-1 used_mb=1503 avail_mb=2406 kubepods_mb=775 cp_mb=592
kube-2 used_mb=1288 avail_mb=2621 kubepods_mb=578 cp_mb=431
kube-3 used_mb=1174 avail_mb=2734 kubepods_mb=1255 cp_mb=669
```

> **Finding:** kube-3's kubepods_mb (1255) is bigger than the whole VM's `used` (1174). `memory.current` of the cgroup includes page cache, `free`'s used doesn't. kube-3 had just pulled images and started pods, so lots of file cache.

> **Fix:** measure.sh now takes the working set (`memory.current` minus `inactive_file` from memory.stat), the same thing the kubelet and `kubectl top` report.

### Certs and leaders

While waiting, read-only checks on kube-1 ([outputs/36](outputs/36-certs-leaders.txt)):

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo kubeadm certs check-expiration
...
CERTIFICATE                EXPIRES                  RESIDUAL TIME   CERTIFICATE AUTHORITY   EXTERNALLY MANAGED
admin.conf                 Dec 12, 2027 18:17 UTC   364d            ca                      no
apiserver                  Dec 12, 2027 18:17 UTC   364d            ca                      no
apiserver-etcd-client      Dec 12, 2027 18:17 UTC   364d            etcd-ca                 no
apiserver-kubelet-client   Dec 12, 2027 18:17 UTC   364d            ca                      no
controller-manager.conf    Dec 12, 2027 18:17 UTC   364d            ca                      no
etcd-healthcheck-client    Dec 12, 2027 18:17 UTC   364d            etcd-ca                 no
etcd-peer                  Dec 12, 2027 18:17 UTC   364d            etcd-ca                 no
etcd-server                Dec 12, 2027 18:17 UTC   364d            etcd-ca                 no
front-proxy-client         Dec 12, 2027 18:17 UTC   364d            front-proxy-ca          no
scheduler.conf             Dec 12, 2027 18:17 UTC   364d            ca                      no
super-admin.conf           Dec 12, 2027 18:17 UTC   364d            ca                      no

CERTIFICATE AUTHORITY   EXPIRES                  RESIDUAL TIME   EXTERNALLY MANAGED
ca                      Dec 09, 2036 18:17 UTC   9y              no
etcd-ca                 Dec 09, 2036 18:17 UTC   9y              no
front-proxy-ca          Dec 09, 2036 18:17 UTC   9y              no
```

> **Finding:** the CAs run until 2036-12-09, not -12: kubeadm's CA lifetime is 87600 h = 3650 days, and 2028, 2032, 2036 bring 3 leap days. The kubelet's own certs aren't in this list (the kubelet rotates them itself, its serving cert via the CSRs from Part 6).

> **Finding:** admin.conf runs out with the rest, so ctl-0's kubelab.conf (a copy) stops working in a year. `kubeadm upgrade` renews all leaf certs on the way, or `kubeadm certs renew all` + restart the static pods. A cluster that never upgrades in a year locks itself out.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system get lease kube-controller-manager kube-scheduler plndr-cp-lock plndr-svcs-lock
NAME                      HOLDER                                          AGE
kube-controller-manager   kube-1_3aeae552-ad59-4d75-aacc-c6ab098a82bd     119m
kube-scheduler            kube-1_76c30476-94d2-44a0-90b9-459608a5818e     119m
plndr-cp-lock             kube-1                                          119m
plndr-svcs-lock           kube-1                                          47m
tim@ctl-0:~$ kubectl -n kube-system exec etcd-kube-1 -- etcdctl ... endpoint status --cluster -w table
...
ENDPOINT                  ID                VERSION  DB SIZE  IN USE  NOT IN USE  QUOTA   IS LEADER  RAFT TERM  RAFT INDEX
https://10.10.0.11:2379   86041dd24c0806ff  3.7.0    14 MB    8.7 MB  37%         2.1 GB  true       2          31974
https://10.10.0.12:2379   39d0a324575fe561  3.7.0    13 MB    8.8 MB  35%         2.1 GB  false      2          31974
https://10.10.0.13:2379   462c96fafc802185  3.7.0    13 MB    8.7 MB  35%         2.1 GB  false      2          31974
...
```

> **Finding:** every leader sits on kube-1, the init node: controller-manager, scheduler, the kube-vip API VIP lease, the kube-vip services lease (appeared with svc_enable) and the etcd Raft leader. It was alone first, won every election, and nothing ever moved them. Test 3 hit kube-3, a pure follower, so no election happened (raft term still 2). Stopping kube-1 is the worst case: etcd, controller-manager, scheduler and both kube-vip leases re-elect at once, plus both VIPs move.

### Proxmox memory view and the balloon device

> **Finding:** Proxmox shows kube-1's memory at ~100 % the whole time. The VMs run with `--balloon 0`, which removes the balloon **device**, and that device is what reports the guest's real usage to Proxmox. Without it Proxmox only sees the host's view of the QEMU process, and Linux in the guest touches all its RAM sooner or later (page cache), so it reads as full. The PVE docs (qm, Memory) say exactly this: keep the balloon device even with fixed memory, `balloon: 0` only for debugging.

Fix for later: `--balloon 4096` (= memory: device present, min = max, so it never takes memory away, only reports). Needs a VM stop/start, so not now: it would disturb round 1's measurement.

### Test 6: RAM, round 1

Measured at 21:27:03 CET, 15 min after the last install (Traefik rev 3 at 21:11:44). Installed: control plane x3 (spc_t), kube-vip (cp + services), flannel, metrics-server, local-path, Traefik x3, whoami x3, netpols, test pods gone ([outputs/37](outputs/37-ram-round1.txt), results.csv rows for round 1):

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ tools/measure.sh
kube-1 used_mb=1526 avail_mb=2383 kubepods_mb=722 cp_mb=581
kube-2 used_mb=1303 avail_mb=2606 kubepods_mb=555 cp_mb=444
kube-3 used_mb=1197 avail_mb=2712 kubepods_mb=1220 cp_mb=666
```

> **Finding:** vs round 0b (containerd + images, no k8s, ~540 MB), kubeadm + flannel + the Part 6/7 stack adds **~650-1000 MB per node**. kube-1 the most: every leader, both VIPs.

> **Finding:** kube-3's kubepods (1220) is still bigger than its `used` (1197), even as working set. The working set keeps **active** page cache, `free`'s used has no cache at all. kube-3 rebooted at 20:58 (test 3), so its etcd and apiserver re-read everything recently. Same reason for cp_mb kube-3 666 > kube-1 581 although kube-1 leads. measure.sh now also prints `kubepods_anon_mb` (anon memory only, no file cache), the number that adds up with `used`, from round 2 on.

> **Finding:** round 1 values: setup_min 10 (init 18:17:22 UTC to all Ready about 18:27 UTC, roadblock 2 included), failover_s 349 (pod back), user-visible ~50 s, netpol_ok no.

### Test 3, run 2: kube-1 (every leader + both VIPs)

Expectation: etcd elects a new leader within ~1-2 s (election timeout). kube-vip's leases (15 s duration, 10 s renew deadline, 2 s retry) move the API VIP .10 and Traefik's .20 to kube-2 or kube-3 after ~15 s, controller-manager and scheduler leases (15 s) the same. Until then the API through the VIP and all of .20 are down, not partial like run 1. After the VIP move: partial failures like run 1 until kube-1 is NotReady (~46 s), then fine. After 300 s the replacements, and the hard spread with `nodeTaintsPolicy: Honor` gets its first real test (the replacement must go to a node that already has one). The new watch script logs pod name, HTTP code and seconds per request.

> **Finding:** feasibility so far: the difficulty seems reasonable. In round 1 the effort went into SELinux (roadblocks 1-3, each solved with an upstream-documented pattern), the join taint miss and small tooling slips (fish, openssl flags). Nothing needed a workaround outside what Red Hat, k3s or upstream document.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm stop 181
```

Excerpt from [outputs/38](outputs/38-failover-r1-kube-1.log) (284 lines):

```
...
21:30:39 web=whoami-c68bf7fb4-tp45s 200 0.002382 | kube-1=Ready kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
21:30:41 web=whoami-c68bf7fb4-c7jt7 200 0.003153 | API-FAIL |
21:30:46 web=whoami-c68bf7fb4-c7jt7 000 2.005092 | API-FAIL |
21:30:53 web=whoami-c68bf7fb4-c7jt7 000 2.005730 | API-FAIL | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
21:31:00 web=whoami-c68bf7fb4-c7jt7 000 2.005612 | kube-1=Ready kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
21:31:03 web=whoami-c68bf7fb4-tp45s 200 0.002570 | kube-1=Ready kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
...
21:31:42 web=whoami-c68bf7fb4-v8xgq 000 2.005509 | kube-1=Ready kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
21:31:46 web=whoami-c68bf7fb4-v8xgq 000 2.005321 | kube-1=NotReady kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
21:31:49 web=whoami-c68bf7fb4-v8xgq 000 2.005208 | kube-1=NotReady kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
21:31:53 web=whoami-c68bf7fb4-tp45s 200 0.003040 | kube-1=NotReady kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Running tp45s@kube-3:Running v8xgq@kube-2:Running
...
21:36:48 web=whoami-c68bf7fb4-tp45s 200 0.002472 | kube-1=NotReady kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Terminating czq4s@kube-2:ContainerCreating tp45s@kube-3:Running v8xgq@kube-2:Running
21:36:49 web=whoami-c68bf7fb4-v8xgq 200 0.001873 | kube-1=NotReady kube-2=Ready kube-3=Ready  | c7jt7@kube-1:Terminating czq4s@kube-2:Running tp45s@kube-3:Running v8xgq@kube-2:Running
...
```

Timeline, stop at about **21:30:40** (last line with the API answering):

| time | +s | what |
|---|---|---|
| 21:30:41 | +1 | API through the VIP fails (`API-FAIL`), the curl at that second still got a 200 |
| 21:30:46-21:31:00 | +6..+20 | **full outage**: every request `000` after 2 s, API down. VIPs still "on" dead kube-1 until kube-vip's lease expires |
| 21:31:00 | **+20** | **API back** through the VIP (kube-vip moved .10, new etcd leader, apiserver on kube-2/3 answers) |
| 21:31:03 | **+23** | first 200 again on .20 (moved with the same leader) |
| 21:31:03-21:31:46 | | partial: 7 of 13 samples `000`, like run 1 (dead Traefik + dead whoami still in the endpoints) |
| 21:31:46 | **+66** | kube-1 `NotReady`, 20 s later than run 1 (46 s): the controller-manager leader died too, the new one first has to win the lease (~15 s) and then sees the node's lease expire on its own clock |
| 21:31:53 | **+73** | all fine, no failures after that |
| 21:36:48 | +368 | eviction: c7jt7 `Terminating`, czq4s on **kube-2** `ContainerCreating` |
| 21:36:49 | **+369** | replacement `Running` |

> **Finding:** round 1 worst case: full outage **~20 s** (API + ingress), user-visible disruption **~73 s**, pod back after **369 s**. The API outage is the kube-vip lease (15 s duration) plus etcd/apiserver settling.

> **Finding:** `nodeTaintsPolicy: Honor` works. The replacement went to kube-2, which already had one (kube-2 2, kube-3 1). Without Honor, dead kube-1 would have counted as an empty domain under `DoNotSchedule` and the pod would sit Pending.

> **Fix:** on `000` lines the pod name is stale: curl writes no body on a timeout, so the file still held the last answer. Fixed with `rm -f` before each curl. The HTTP code column was right, the analysis uses it.

> **Decision:** balloon device back on, set while kube-1 was off (= memory, so it only reports, never shrinks). kube-2/3 at their next restart.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm set 181 --balloon 4096
root@pve-3:~# qm start 181
generating cloud-init ISO
```

> **Finding:** 60 s later all three `Ready`. Leaders now: controller-manager + scheduler on **kube-3**, kube-vip API VIP + services on **kube-2**, kube-1 holds nothing. Leaders spread over two nodes after one failure, nobody moves them back.

### Round 1 summary

| | round 1: kubeadm 1.37.4 + containerd 2.4.3 + flannel 0.28.11 |
|---|---|
| setup | ~10 min init → all Ready (roadblock 2 included) |
| RAM used | 1526 / 1303 / 1197 MB (kube-1/2/3) |
| failover | pod back 349 s. User-visible ~50 s (follower node), ~73 s incl. ~20 s full outage (leader node) |
| drain | 7 s, 1 lost request (no PDB, no preStop) |
| NetworkPolicy | not enforced |
| etcd backup | 14 MB, 256 ms, offline restore works |

How widely each CNI is used: no reliable market-share numbers exist (surveys don't split by CNI). Defaults: Cilium in GKE Dataplane V2, AKS (Azure CNI powered by Cilium), Canonical Kubernetes, CNCF graduated. Calico is the long-time standard in self-run and enterprise clusters. flannel is the k3s default, used in small setups. OVN-Kubernetes is OpenShift's default (not in the plan).

> **Decision:** keep the Calico and Cilium rounds, to show the conclusion comes from real data, not from feeling. Still open: the CRI-O round.

## Round 2: Calico

### Tear down round 1

Between rounds every node gets `kubeadm reset`, then the leftovers reset doesn't touch: the CNI config, the cni0 and flannel.1 links and kube-proxy's iptables rules. A reboot clears links and iptables, they are not persistent.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo kubeadm reset -f > /tmp/reset-r1.log 2>&1; echo rc=$?
rc=0
tim@kube-1:~$ sudo rm /etc/cni/net.d/*
tim@kube-1:~$ sudo reboot
```

Same on kube-2 and kube-3. After the reboot:

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ ls /etc/cni/net.d | wc -l
0
tim@kube-1:~$ ip -br link | grep -cE 'cni0|flannel'
0
tim@kube-1:~$ sudo ls -A /var/lib/etcd /etc/kubernetes/manifests
/etc/kubernetes/manifests:

/var/lib/etcd:
```

> **Finding:** the same on all three nodes. Kept: OS, containerd, the kubeadm packages, the firewalld zones, /etc/kubeadm/patches and the CNI binaries (rpm owned).

> **Decision:** no fresh linked clones per round. Cleanest, but Parts 1-3 were done by hand and would have to be redone each round.

### Apply the pending balloon setting

A reboot from inside the guest doesn't apply pending Proxmox config. kube-2 and kube-3 still had `balloon 0`. `qm reboot` applies pending changes.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm set 182 --balloon 4096
root@pve-3:~# qm reboot 182
root@pve-3:~# qm set 183 --balloon 4096
root@pve-3:~# qm reboot 183
root@pve-3:~# qm config 183 | grep balloon
balloon: 4096
```

All three VMs now show `balloon: 4096`.

### Pick the Calico install and dataplane

Calico v3.33.1 ships three manifests: `operator-crds.yaml` (32 CRDs, 3.5 MB, separate since 3.30), `tigera-operator.yaml` (operator v1.44.1) and a `custom-resources.yaml` sample. The sample has an Installation with a `VXLANCrossSubnet` pool and `natOutgoing`, plus APIServer, Goldmane (flow aggregator) and Whisker (flow UI, Calico's answer to Hubble).

Options read from the v3.33.1 CRDs:

- `linuxDataplane: Iptables | BPF | VPP | Nftables` (default Iptables)
- `bpfNetworkBootstrap: Enabled`: the operator finds the API server through the kubernetes Service endpoints, no hand-written ConfigMap
- `kubeProxyManagement: Enabled`: the operator disables kube-proxy itself when the dataplane is BPF
- `clusterRoutingMode`: for vxlanMode CrossSubnet/Always Felix always programs the routes, so no BGP is needed

The trade-offs (install method, encapsulation, dataplane, what eBPF costs, enterprise view) are in [decisions.md](decisions.md).

> **Finding:** Calico's requirements page asks to disable firewalld ("may interfere with rules added by Calico"). A possible roadblock.

> **Finding:** the enterprise picture: the installed base is iptables plus BGP (often peered with DC routers), the direction is eBPF. In Kubernetes shops node firewalling is the CNI's job, not firewalld's. Enterprises do adopt eBPF, but mostly through Cilium. Calico's eBPF mode is less visible, most Calico installs stay classic.

> **Decision:** Calico via the Tigera operator. Encapsulation `VXLANCrossSubnet` (BGP gets a look with Cilium). Dataplane `nftables`, eBPF comes with Cilium in the next round.

> **Decision:** joins this round go through `configs/node/join.yaml` (declarative, `taints: []`) instead of round 1's flags plus taint removal.

### Stage the round 2 configs and prep the nodes

- `configs/round2/cluster.yaml`: round 1's plus `KubeProxyConfiguration mode: nftables`
- `configs/cluster/round2/calico-installation.yaml`: `linuxDataplane: Nftables`, `bgp: Disabled` (Felix programs the CrossSubnet routes itself, per the CRD docs), pool 10.42.0.0/16, blockSize 26, VXLANCrossSubnet, natOutgoing, APIServer, Goldmane and Whisker (upstream defaults)
- `configs/node/etc-NetworkManager-conf.d-calico.conf`: cali\*, tunl\*, vxlan.calico and wireguard.cali unmanaged (Calico troubleshooting docs)
- firewalld zone kube: 8472/udp (flannel) out, 5473/tcp (Typha) in

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo restorecon /etc/NetworkManager/conf.d/calico.conf
tim@kube-1:~$ sudo nmcli general reload conf
tim@kube-1:~$ sudo firewall-cmd --zone=kube --list-ports
2379-2380/tcp 5473/tcp 6443/tcp 10250/tcp 10257/tcp 10259/tcp
```

Same on all three nodes, 8472/udp is gone.

### Init kube-1

kube-vip (on super-admin.conf) goes into the manifests first, the 4 patch files are in place. No `--upload-certs`: the joins make a fresh key. The init log is written with umask 077 on the node.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ date +%T; (umask 077; sudo kubeadm init --config /tmp/cluster.yaml > /tmp/init-r2.log 2>&1); echo rc=$?; date +%T
21:08:27
rc=0
21:08:35
```

> **Finding:** 8 s, no roadblock (round 1 try 2: 9 s).

Then kube-vip goes back to admin.conf and ctl-0 gets a new kubeconfig (the old one is invalid, new CA).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS     ROLES           AGE   VERSION
kube-1   NotReady   control-plane   ...   ...
tim@ctl-0:~$ kubectl -n kube-system get cm kube-proxy -o yaml | grep 'mode:'
    mode: nftables
```

> **Finding:** CoreDNS stays `Pending`, expected without a CNI. kube-proxy runs in nftables mode from cluster.yaml's KubeProxyConfiguration.

### Control plane pods show RESTARTS 2

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system get pods
NAME                             READY   STATUS    RESTARTS   AGE
coredns-...                      0/1     Pending   0          ...
coredns-...                      0/1     Pending   0          ...
etcd-kube-1                      1/1     Running   2          ...
kube-apiserver-kube-1            1/1     Running   2          ...
kube-controller-manager-kube-1   1/1     Running   2          ...
kube-proxy-...                   1/1     Running   0          ...
kube-scheduler-kube-1            1/1     Running   2          ...
kube-vip-kube-1                  1/1     Running   0          ...
```

> **Finding:** RESTARTS 2 at about 85 s on the four control plane pods. Round 1 ([outputs/15](outputs/15-kube-1-after-init.txt)) had 0.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo crictl ps -a
sudo: crictl: command not found
tim@kube-1:~$ sudo /usr/local/bin/crictl ps -a
CONTAINER           IMAGE               CREATED             STATE               NAME                      ATTEMPT             POD ID              POD                              NAMESPACE
0fb5363cc8d52       270fbeb697171       2 minutes ago       Running             etcd                      2                   ced5f2bc6ba29       etcd-kube-1                      kube-system
c788b1d28e3b5       be22c86e76f23       2 minutes ago       Running             kube-scheduler            2                   64f237f23dec3       kube-scheduler-kube-1            kube-system
814ce5a01aff1       131d89117f3fd       2 minutes ago       Running             kube-apiserver            2                   396d6c5c8d7cc       kube-apiserver-kube-1            kube-system
cf1bedd21b9d5       b01d696f56bbd       2 minutes ago       Running             kube-controller-manager   2                   4ecc3ab5ff966       kube-controller-manager-kube-1   kube-system
...
```

> **Finding:** crictl lives in /usr/local/bin, which isn't in sudo's secure_path. The full path works. Options: a sudoers secure_path drop-in, a symlink, or full paths.

> **Finding:** no exited containers. The running ones start at ATTEMPT 2, nothing crashed.

The kubelet takes the attempt number from the log files in `/var/log/pods/<ns>_<pod>_<uid>/<container>/N.log`. `/var/log/pods` is root-only, so the glob has to expand in a root shell:

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo sh -c 'ls -l --time-style=+%F_%T /var/log/pods | grep -E "etcd|apiserver"'
drwxr-xr-x. 3 root root 18 2026-12-12_18:17:16 kube-system_etcd-kube-1_2da4e60416720902caf04568d719ff91
drwxr-xr-x. 3 root root 28 2026-12-12_18:17:16 kube-system_kube-apiserver-kube-1_1aa70b90afc1dd35202d0c3b5993a19f
tim@kube-1:~$ sudo sh -c 'ls -l --time-style=+%F_%T /var/log/pods/kube-system_etcd-kube-1_*/etcd'
total 3596
-rw-r-----. 1 root root 3595971 2026-12-12_20:27:18 0.log
-rw-r-----. 1 root root   64916 2026-12-12_20:51:44 1.log
-rw-r-----. 1 root root   16458 2026-12-12_21:08:35 2.log
```

> **Finding:** kubeadm reset doesn't clean /var/log/pods. The static pod manifests are the same as in round 1, so same UID, same dir (created 18:17). 0.log is round 1 until kube-1 was powered off, 1.log runs until the reset, 2.log is this round ([outputs/39](outputs/39-r2-restarts.txt)).

> **Fix:** add the pod logs to the procedure between rounds. Cosmetic for this round, but restart counts are a failover signal, so later rounds start clean:

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo sh -c 'rm -rf /var/log/pods/* /var/log/containers/*'
```

### Install the Tigera operator

ctl-0 runs on local time (CET), the nodes on UTC, so ctl-0 times are +1 h (init 21:08 node time = 22:08 ctl-0). Setup times below are ctl-0 times.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl create -f operator-crds.yaml
...
customresourcedefinition.apiextensions.k8s.io/clusternetworkpolicies.policy.networking.k8s.io created
...
tim@ctl-0:~$ kubectl create -f tigera-operator.yaml
namespace/tigera-operator created
...
deployment.apps/tigera-operator created
tim@ctl-0:~$ kubectl -n tigera-operator rollout status deploy/tigera-operator
deployment "tigera-operator" successfully rolled out
```

`create`, not `apply`: the CRD file is 3.5 MB, and apply's last-applied annotation caps at 256 KB.

> **Finding:** started 22:12:07, rolled out 22:12:16 (9 s). New CRDs also include `tiers` and `stagednetworkpolicies`. `clusternetworkpolicies` is the upstream admin network policy API.

### Create the Installation

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl create -f calico-installation.yaml
installation.operator.tigera.io/... created
apiserver.operator.tigera.io/... created
goldmane.operator.tigera.io/... created
whisker.operator.tigera.io/... created
tim@ctl-0:~$ kubectl wait --for=condition=Available tigerastatus --all
error: no matching resources found
```

> **Finding:** the operator hadn't created any tigerastatus objects yet. `wait` only finds objects that already exist, give an operator a few seconds first.

Progress check at 22:15:35:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
NAME          READY   STATUS    RESTARTS   AGE   IP              NODE     ...
coredns-...   1/1     Running   0          ...   10.42.126.71    kube-1   ...
coredns-...   1/1     Running   0          ...   10.42.126.72    kube-1   ...
tim@ctl-0:~$ kubectl get tigerastatus
NAME        AVAILABLE   PROGRESSING   DEGRADED   SINCE   MESSAGE
apiserver   True        ...
calico      ...         ...           True       ...     error reading network MTU: open /var/lib/calico/mtu: permission denied
goldmane    True        ...
ippools     True        ...
tiers       True        ...
whisker     True        ...
```

> **Finding:** all Calico pods are Running on kube-1 (calico-node, typha, kube-controllers, 2 calico-apiserver, csi-node-driver, goldmane, whisker). CoreDNS has pod IPs, so pod networking works. Only tigerastatus calico is degraded.

> **Finding:** the events show early readiness probe failures on calico-apiserver (connection refused on :5443) and goldmane (503) while starting, gone after.

### Roadblock 4: the operator can't read the MTU file

tigera-operator.yaml mounts hostPath /var/lib/calico read-only into the operator, to read the MTU that calico-node wrote. The operator pod is hostNetwork but not privileged, so it runs as container_t. calico-node is privileged and runs as spc_t.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ ls -laZ /var/lib/calico
total 12
drwxr-xr-x.  2 root root system_u:object_r:container_var_lib_t:s0   33 Dec 12 21:13 .
drwxr-xr-x. 32 root root system_u:object_r:var_lib_t:s0           4096 Dec 12 21:12 ..
-rw-r--r--.  1 root root system_u:object_r:container_var_lib_t:s0    4 Dec 12 21:13 mtu
-rw-r--r--.  1 root root system_u:object_r:container_var_lib_t:s0    6 Dec 12 21:13 nodename
tim@kube-1:~$ ps -eZ | grep operator
system_u:system_r:container_t:s0:c158,c759 3378 ? 00:00:52 operator
tim@kube-1:~$ ps -o user= -p 3378
10001
```

> **Finding:** DAC is fine (644 / 755), so SELinux is the only suspect.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo ausearch -m AVC -ts today | grep -E 'calico|mtu'
tim@kube-1:~$ sudo semodule -DB
```

> **Finding:** ausearch finds nothing. The denial is a dontaudit rule: blocked but not logged. The rebuild without dontaudit takes about 1.5 min on 4 GB. ausearch 40 s later: still nothing, the operator only re-reads on reconcile.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n tigera-operator rollout restart deploy/tigera-operator
deployment.apps/tigera-operator restarted
```

> **Finding:** the second ausearch try hung for more than 8 min. With dontaudit off a Kubernetes node floods audit.log with normally hidden AVCs, `ausearch` over it crawls, and `semodule -B` sat behind it, so dontaudit stayed off the whole time.

After Ctrl+C:

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo tail -n 50000 /var/log/audit/audit.log | grep 'comm="operator"'
type=AVC msg=audit(1797110003.708:1062): avc:  denied  { read } for  pid=3378 comm="operator" name="mtu" dev="sda4" ino=16928626 scontext=system_u:system_r:container_t:s0:c158,c759 tcontext=system_u:object_r:container_var_lib_t:s0 tclass=file permissive=0
...
tim@kube-1:~$ sudo semodule -B && echo restored rc=$?
restored rc=0
```

> **Finding:** with dontaudit off, never run ausearch. Grep the tail of audit.log and put `semodule -B` first in line, not behind a slow read. `/var/log/audit` is root-only. Proof in [outputs/40](outputs/40-r2-roadblock4.txt).

> **Finding:** roadblock 4 is SELinux, not firewalld. The unprivileged operator (container_t) can't read calico-node's MTU file (container_var_lib_t) through its read-only hostPath mount. Networking itself works, only tigerastatus calico stays Degraded.

> **Finding:** no search hit for the exact error. Tigera ships a `calico-selinux` RPM for Calico Enterprise on RHEL 8/9 ("SELinux contexts for Calico's host data locations"), open source and EL10 support unclear. The RKE2 docs say Calico on SELinux needs extra policy.

> **Decision:** relabel /var/lib/calico to container_file_t, persistent via `semanage fcontext` (the k3s way, like roadblock 3). Rejected: spc_t on the operator (drops SELinux for more than needed) and the calico-selinux RPM (Enterprise, EL10 unsure).

### Fix roadblock 4 with a relabel

`configs/node/calico-selinux.sh` runs on all three nodes. It installs policycoreutils-python-utils (semanage wasn't there). On kube-2 and kube-3 it runs before their join and creates the dir, so the label is there before calico-node writes.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ matchpathcon /var/lib/calico
/var/lib/calico	system_u:object_r:var_lib_t:s0
tim@kube-1:~$ sudo sh calico-selinux.sh
...
tim@kube-1:~$ matchpathcon /var/lib/calico
/var/lib/calico	system_u:object_r:container_file_t:s0
tim@kube-1:~$ ls -Z /var/lib/calico
system_u:object_r:container_file_t:s0 mtu
system_u:object_r:container_file_t:s0 nodename
```

> **Finding:** the policy said var_lib_t for /var/lib/calico, yet the files were container_var_lib_t: a type transition when calico-node (spc_t) creates files under var_lib_t. Now the dir is container_file_t and new files inherit that. On kube-2/3 the dir is created empty with the label.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n tigera-operator rollout restart deploy/tigera-operator
deployment.apps/tigera-operator restarted
tim@ctl-0:~$ kubectl get tigerastatus
NAME        AVAILABLE   PROGRESSING   DEGRADED   SINCE   MESSAGE
apiserver   True        False         False      23m     All objects available
calico      True        False         False      18s     All objects available
goldmane    True        False         False      23m     All objects available
ippools     True        False         False      24m     All objects available
tiers       True        False         False      23m     All objects available
whisker     True        False         False      23m     All objects available
```

> **Finding:** calico Available at 22:37. Roadblock 4 solved. Calico time: operator applied 22:12:07, pod network up before 22:15:35, all green 22:37:14, including about 22 min of roadblock 4 debugging.

### Join kube-2 and kube-3

`configs/node/join-node.sh` reads the join line and certificate key from kube-1 on stdin, fills join.yaml (token, CA hash, key, node IP from eth0) into a 0600 file, refuses if a placeholder is left, puts kube-vip (admin.conf) in place, runs `kubeadm join --config` and deletes the filled file. Token and key go from kube-1 straight to the node.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-2 kube-3
      ssh kube-1 'sudo kubeadm token create --print-join-command; sudo kubeadm init phase upload-certs --upload-certs | tail -n 1' \
          | ssh $h 'sudo sh join-node.sh'
  end
ip=10.10.0.12 join rc=0
ip=10.10.0.13 join rc=0
```

> **Finding:** kube-2 joined at 21:38:53, kube-3 at 21:39:18 (node time), whole loop 49 s. First test of join.yaml, it works. Right after, kube-2/3 are NotReady while calico-node starts.

30 s later:

<sub>fish · ctl-0, bash · kube-2</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES           AGE   VERSION
kube-1   Ready    control-plane   ...   ...
kube-2   Ready    control-plane   ...   ...
kube-3   Ready    control-plane   ...   ...
tim@ctl-0:~$ kubectl get nodes -o custom-columns=NAME:.metadata.name,TAINTS:.spec.taints
NAME     TAINTS
kube-1   <none>
kube-2   <none>
kube-3   <none>
tim@kube-2:~$ ls -Z /var/lib/calico
system_u:object_r:container_file_t:s0 mtu
system_u:object_r:container_file_t:s0 nodename
```

> **Finding:** `taints: []` works, no hand fix like round 1. The dir label wins over the type transition, so the roadblock 4 fix holds for new files.

> **Finding:** Typha now runs 2 replicas (kube-1, kube-2): the operator scales it with the node count. csi-node-driver gets pod IPs from per-node /26 blocks (kube-1 10.42.126.x, kube-2 10.42.79.128, kube-3 10.42.89.193), not one /24 per node like flannel.

| step | time |
|---|---|
| init | 8 s |
| joins | 49 s |
| Calico operator → pod network | ~3 min |
| all green, incl. roadblock 4 | 22:37 |

### Approve the kubelet serving certs

At 22:41:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get csr
NAME   AGE     SIGNERNAME                                    REQUESTOR                    REQUESTEDDURATION   CONDITION
...    32m     kubernetes.io/kubelet-serving                 system:node:kube-1           ...                 Pending
...    32m     kubernetes.io/kubelet-serving                 system:node:kube-1           ...                 Pending
...    17m     kubernetes.io/kubelet-serving                 system:node:kube-1           ...                 Pending
...    2m45s   kubernetes.io/kubelet-serving                 system:node:kube-1           ...                 Pending
...    ...     kubernetes.io/kubelet-serving                 system:node:kube-2           ...                 Pending
...    ...     kubernetes.io/kubelet-serving                 system:node:kube-3           ...                 Pending
...    ...     kubernetes.io/kube-apiserver-client-kubelet   system:bootstrap:<token-id>  ...                 Approved,Issued
...    ...     kubernetes.io/kube-apiserver-client-kubelet   system:bootstrap:<token-id>  ...                 Approved,Issued
tim@ctl-0:~$ kubectl get csr --field-selector spec.signerName=kubernetes.io/kubelet-serving -o name \
    | xargs kubectl certificate approve
certificatesigningrequest.certificates.k8s.io/... approved
...
```

> **Finding:** the kubelet retries roughly every 15 min while unapproved, hence 4 on kube-1. The kube-2/3 client certs were issued automatically through the join's bootstrap token. Each serving CSR only has its own name and IP as SANs (kube-N, 10.10.0.1N). 6 approved.

### Roadblock 5: host to remote pod is blocked

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.1/components.yaml
...
deployment.apps/metrics-server created
...
tim@ctl-0:~$ kubectl -n kube-system get pods -l k8s-app=metrics-server -o wide
NAME                 READY   STATUS    RESTARTS   AGE   IP             NODE     ...
metrics-server-...   1/1     Running   0          ...   10.42.89.194   kube-3   ...
tim@ctl-0:~$ kubectl top nodes
error: Metrics API not available
tim@ctl-0:~$ kubectl get apiservice v1beta1.metrics.k8s.io
NAME                     SERVICE                      AVAILABLE   AGE
v1beta1.metrics.k8s.io   kube-system/metrics-server   True        ...
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
      echo $h (ssh $h "curl -sk -m 2 -o /dev/null -w '%{http_code}' https://10.42.89.194:10250/livez || echo ' FAIL'")
  end
kube-1 000 FAIL
kube-2 000 FAIL
kube-3 200
```

> **Finding:** `kubectl top` fails after 30 s and 60 s too. At least one API server reaches metrics-server, and its logs show no scrape errors. Host to a pod on another node is broken, only kube-3 (local) gets through.

The suspect: with VXLANCrossSubnet, node to remote pod traffic is routed unwrapped with the node's eth0 IP as source (10.10.0.11). On the receiving node it lands in zone kube (source 10.10.0.0/24) and has to be forwarded to a cali\* interface, which is in no zone, so the default zone. firewalld rejects forwarding between zones by default. Calico's accept sits in its own nft table and can't override a reject in firewalld's table: in nftables every base chain on the hook has to accept. flannel worked because host to remote pod went through flannel.1 with its 10.42.x.0 address as source, which is in the trusted zone.

<sub>bash · kube-3, bash · kube-1</sub>
```console
tim@kube-3:~$ sudo firewall-cmd --set-log-denied=unicast
success
tim@kube-1:~$ curl -sk -m 2 https://10.42.89.194:10250/livez
tim@kube-3:~$ sudo journalctl -k | grep REJECT
Dec 12 21:44:51 kube-3 kernel: filter_FWD_kube_REJECT: IN=eth0 OUT=calidf4a1c15336 MAC=... SRC=10.10.0.11 DST=10.42.89.194 LEN=60 TOS=0x00 PREC=0x00 TTL=63 ID=1552 DF PROTO=TCP SPT=18205 DPT=10250 WINDOW=64240 RES=0x00 SYN URGP=0 MARK=0x10000
...
tim@kube-3:~$ sudo firewall-cmd --set-log-denied=off
success
```

> **Finding:** ingress zone kube (by source), forward out a cali\* interface, rejected by zone kube's forward chain. TTL 63 means routed once, no tunnel. Roadblock 5 is firewalld, confirmed in [outputs/41](outputs/41-r2-roadblock5.txt). Pod to pod across nodes is still untested (source 10.42.x = trusted zone).

Fix options:

- (a) a firewalld policy: ingress zone kube, egress ANY, rich rule accept only destination 10.42.0.0/16 (narrow, explicit)
- (b) put cali+ into zone kube, so it's intra-zone forwarding (2 lines, subtle)
- (c) VXLAN Always: host traffic then leaves via vxlan.calico with a 10.42 source like flannel, reverts the CrossSubnet decision
- (d) firewalld off on the nodes, node firewalling through Calico host endpoint policies (what the Calico and k3s docs recommend, big change)

> **Decision:** (a) the firewalld policy for now, revisit once the stack is picked.

### Fix roadblock 5 with a node-to-pod policy

`configs/node/firewalld-node-to-pod.sh`: policy `node-to-pod`, ingress zone kube, egress ANY, rich rule accept destination 10.42.0.0/16, priority -1 (default, runs before the zone rules).

<sub>bash · kube-1, fish · ctl-0</sub>
```console
tim@kube-1:~$ sudo firewall-cmd --info-policy=node-to-pod
node-to-pod (active)
  priority: -1
  ...
  ingress-zones: kube
  egress-zones: ANY
  ...
  rich rules:
	rule family="ipv4" destination address="10.42.0.0/16" accept
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
      echo $h (ssh $h "curl -sk -m 2 -o /dev/null -w '%{http_code}' https://10.42.89.194:10250/livez || echo ' FAIL'")
  end
kube-1 200
kube-2 200
kube-3 200
tim@ctl-0:~$ kubectl top nodes
NAME     CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
kube-1   562m         ...      2037Mi          ...
kube-2   448m         ...      1477Mi          ...
kube-3   308m         ...      1569Mi          ...
```

> **Finding:** same policy on all three. Roadblock 5 solved. The top values are right after setup, not the idle measurement.

### Part 5 test: pod to pod and DNS

Both CoreDNS replicas sat on kube-1 (started before the joins), the same as in round 1. A rollout restart spreads them once all nodes are Ready.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system rollout restart deploy/coredns
deployment.apps/coredns restarted
tim@ctl-0:~$ kubectl get pods -o wide
NAME       READY   STATUS    RESTARTS   AGE   IP             NODE     NOMINATED NODE   READINESS GATES
t-kube-1   1/1     Running   0          15s   10.42.126.73   kube-1   <none>           <none>
t-kube-3   1/1     Running   0          15s   10.42.89.196   kube-3   <none>           <none>
tim@ctl-0:~$ kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
NAME                       READY   STATUS    RESTARTS   AGE   IP             NODE     NOMINATED NODE   READINESS GATES
coredns-5c9f7db678-7l8fv   1/1     Running   0          16s   10.42.79.130   kube-2   <none>           <none>
coredns-5c9f7db678-d6swn   1/1     Running   0          15s   10.42.89.195   kube-3   <none>           <none>
tim@ctl-0:~$ kubectl exec t-kube-1 -- ping -c 3 10.42.89.196
PING 10.42.89.196 (10.42.89.196): 56 data bytes
64 bytes from 10.42.89.196: seq=0 ttl=62 time=0.536 ms
64 bytes from 10.42.89.196: seq=1 ttl=62 time=0.554 ms
64 bytes from 10.42.89.196: seq=2 ttl=62 time=0.522 ms

--- 10.42.89.196 ping statistics ---
3 packets transmitted, 3 packets received, 0% packet loss
round-trip min/avg/max = 0.522/0.537/0.554 ms
tim@ctl-0:~$ kubectl exec t-kube-1 -- nslookup kubernetes.default
Server:		10.43.0.10
Address:	10.43.0.10:53

Name:	kubernetes.default.svc.cluster.local
Address: 10.43.0.1
```

> **Finding:** no slow first packet (round 1 flannel: 3.4 ms first for ARP and the VXLAN FDB, then 0.4-0.5 ms). Pod to pod across nodes works without the new policy, the 10.42.x source is in the trusted zone ([outputs/42](outputs/42-r2-pod-to-pod.txt)).

### Storage: local-path

local-path v0.0.38 with round 1's manifest, then the PVC test.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl logs t-pvc
hello
```

> **Finding:** PVC `Bound` after 25 s, t-pvc ran on kube-3. No roadblock: /opt/local-path-provisioner kept its label through the reset, kubeadm reset doesn't touch /opt.

### Ingress: Traefik and whoami

Traefik chart 43.2.0 with round 1's values.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ helm install traefik traefik/traefik --version 43.2.0 -n traefik --create-namespace \
    -f traefik-values.yaml
... x-kubernetes-list-type: set for items of type "object" is not supported by server-side apply or CEL
NAME: traefik
...
STATUS: deployed
...
tim@ctl-0:~$ kubectl -n traefik get svc traefik
NAME      TYPE           CLUSTER-IP   EXTERNAL-IP   PORT(S)   AGE
traefik   LoadBalancer   ...          10.10.0.20    ...       ...
```

> **Finding:** 3 Traefik pods and 3 whoami pods, one per node. The Helm warning comes from a chart CRD, harmless.

> **Finding:** the first 9 curls to .20 right after the rollout got nothing. whoami was 2 s old and Traefik hadn't picked up the Ingress yet. A retry with firewalld log-denied on all nodes: 200 ×6, no REJECT. Timing, not a block.

> **Finding:** likely, not verified: ctl-0 to .20 isn't hit by roadblock 5 because ctl-0's source is in zone public. The cali\* interfaces are in no zone, so they count as the default zone public, and public to public is intra-zone forwarding, which public allows.

### Part 7 test 2: NetworkPolicy

Same deny-all plus allow-traefik objects in namespace demo that flannel silently ignored in round 1.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl run t-client --image=busybox -- sleep infinity
pod/t-client created
tim@ctl-0:~$ kubectl wait --for=condition=Ready pod/t-client
pod/t-client condition met
tim@ctl-0:~$ kubectl -n demo apply -f netpol.yaml
networkpolicy.networking.k8s.io/deny-all created
networkpolicy.networking.k8s.io/allow-traefik created
tim@ctl-0:~$ kubectl exec t-client -- wget -qO- -T 5 http://whoami.demo
wget: download timed out
command terminated with exit code 1
tim@ctl-0:~$ curl -s -H 'Host: ...' http://10.10.0.20/ | grep Hostname
Hostname: whoami-66698d6646-fxf5t
```

> **Finding:** `netpol_ok = yes` ([outputs/44](outputs/44-r2-netpol.txt)). Direct is blocked, through Traefik is allowed. Calico enforces within about 5 s of apply.

> **Decision:** repeat RAM idle, failover kube-3 and drain. Not the etcd backup (CNI-independent) and not failover kube-1 (control plane).

### RAM at idle

Cleanup at 22:53:31: t-kube-1, t-kube-3, t-client, t-pvc and the PVC deleted. The NetworkPolicies stay, so Calico enforces them during the measurement. Measured at 23:10:00 after 16.5 min idle ([outputs/45](outputs/45-ram-round2.txt)), values in MB:

| node | used | avail | kubepods ws | kubepods anon | cp | round 1 used |
|---|---|---|---|---|---|---|
| kube-1 | 2257 | 1652 | 1601 | 1322 | 809 | 1526 (+731) |
| kube-2 | 1522 | 2387 | 1331 | 717 | 623 | 1303 (+219) |
| kube-3 | 1519 | 2390 | 1301 | 712 | 707 | 1197 (+322) |
| sum | 5298 | | | | | 4026 (**+1272, +32 %**) |

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n calico-system top pods
NAME                                       CPU(cores)   MEMORY(bytes)
calico-apiserver-598fc4c6b4-fjmrn          2m           67Mi
calico-apiserver-598fc4c6b4-vfsn5          3m           75Mi
calico-kube-controllers-5fdd7bf858-9t9gr   2m           82Mi
calico-node-7xzd2                          26m          77Mi
calico-node-djjf5                          28m          77Mi
calico-node-jrcmg                          20m          81Mi
calico-typha-58d6d45886-24hwl              2m           42Mi
calico-typha-58d6d45886-nz5wk              2m           38Mi
csi-node-driver-8ckcw                      1m           32Mi
csi-node-driver-m5pxl                      1m           33Mi
csi-node-driver-vgvvq                      1m           35Mi
goldmane-6dd7b4476c-n65mc                  21m          30Mi
whisker-7c6cbd84bc-tdpxg                   1m           26Mi
tim@ctl-0:~$ kubectl -n tigera-operator top pods
NAME                               CPU(cores)   MEMORY(bytes)
tigera-operator-6d5b8db94b-2g8cn   3m           126Mi
```

> **Finding:** Calico's own pods use 821 MB cluster-wide. About 110 MB per node (calico-node plus csi-node-driver) and about 490 MB once per cluster. Most of the singletons sit on kube-1: it was the only node when the operator rolled them out, and nothing moves them.

> **Finding:** cp_mb is up too (kube-1 809 vs 581). The API server caches more objects (32 Calico CRDs and their resources). The leaders differ from round 1 as well.

> **Finding:** optional parts, not tested: calico-apiserver (only for `kubectl` on projectcalico.org/v3 objects), Goldmane and Whisker (flow logs/UI), csi-node-driver (workload identity for Istio-style setups), about 300 MB together. Measured as installed by upstream's sample, so the number is "Calico as shipped".

### Failover: stop kube-3

Before the run: leaders and both VIPs on kube-1 (controller-manager, scheduler, plndr-cp-lock, plndr-svcs-lock, .10 and .20 on kube-1's eth0). kube-3 is a pure follower with one whoami and one Traefik pod. Same setup as round 1 run 1. failover-watch.sh on ctl-0 curls .20 and logs node and pod states.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm stop 183
```

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ./failover-watch.sh
...
23:12:19 web=whoami-66698d6646-fxdll 200 0.002286 | kube-1=Ready kube-2=Ready kube-3=Ready  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Running
23:12:20 web= 000 2.005839 | kube-1=Ready kube-2=Ready kube-3=Ready  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Running
23:12:23 web=whoami-66698d6646-fxdll 200 0.002254 | kube-1=Ready kube-2=Ready kube-3=Ready  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Running
...
23:13:08 web= 000 2.005546 | kube-1=Ready kube-2=Ready kube-3=Ready  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Running
23:13:11 web= 000 2.005319 | kube-1=Ready kube-2=Ready kube-3=NotReady  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Running
23:13:14 web=whoami-66698d6646-fxdll 200 0.002102 | kube-1=Ready kube-2=Ready kube-3=NotReady  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Running
...
23:18:11 web=whoami-66698d6646-fxf5t 200 0.002974 | kube-1=Ready kube-2=Ready kube-3=NotReady  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Terminating pfgbw@kube-2:ContainerCreating
23:18:13 web=whoami-66698d6646-fxdll 200 0.009482 | kube-1=Ready kube-2=Ready kube-3=NotReady  | fxdll@kube-2:Running fxf5t@kube-1:Running l6269@kube-3:Terminating pfgbw@kube-2:Running
...
```

| time (ctl-0) | +s | what |
|---|---|---|
| 23:12:19 | 0 | last clean line, stop |
| 23:12:20 | +1 | first `000` (2 s timeout = dead backend) |
| 23:13:11 | +52 | kube-3 `NotReady`, last `000` (endpoints removed with NotReady) |
| 23:18:11 | +352 | replacement pfgbw on kube-2 `ContainerCreating`, l6269 `Terminating` |
| 23:18:13 | +354 | pfgbw `Running`, 3 replicas again |

> **Finding:** 13 of 21 samples failed in the window (62 %, round 1: 70 %), then 261 × 200. Same as round 1 within noise ([outputs/46](outputs/46-failover-r2-kube-3.log)). The numbers come from Kubernetes timers (node-monitor-grace-period ~40-50 s, toleration 300 s), not from the CNI. Calico removed nothing faster, the endpoints go with NotReady in both rounds. results.csv round 2 failover_s = 353.

> **Finding:** l6269 stays `Terminating` while kube-3 is off, the dead node can't confirm.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm start 183
```

60 s later:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES           AGE   VERSION
kube-1   Ready    control-plane   ...   ...
kube-2   Ready    control-plane   ...   ...
kube-3   Ready    control-plane   ...   ...
```

> **Finding:** l6269 is gone (kube-3's kubelet confirmed it). whoami kube-1 1, kube-2 2, kube-3 0, the same placement as round 1 after the test. calico-node and csi-node-driver on kube-3 restarted once and run. No roadblock after a reboot: the semanage label and the firewalld policy are permanent.

### Drain kube-2

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl drain kube-2 --ignore-daemonsets --delete-emptydir-data
node/kube-2 cordoned
Warning: ignoring DaemonSet-managed Pods: ...
evicting pod demo/whoami-66698d6646-fxdll
evicting pod demo/whoami-66698d6646-pfgbw
evicting pod calico-system/calico-typha-...
...
pod/whoami-66698d6646-fxdll evicted
pod/whoami-66698d6646-pfgbw evicted
...
node/kube-2 drained
```

The watcher on ctl-0 during the drain:

```console
23:21:50 web=whoami-66698d6646-pfgbw 200 0.002525 | kube-1=Ready kube-2=Ready kube-3=Ready  | fxdll@kube-2:Running fxf5t@kube-1:Running pfgbw@kube-2:Running
23:21:51 web= 502 0.005782 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | 4nw7j@kube-3:ContainerCreating fxdll@kube-2:Terminating fxf5t@kube-1:Running pfgbw@kube-2:Terminating zpqz4@kube-3:ContainerCreating
23:21:53 web= 000 2.005864 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | 4nw7j@kube-3:Running fxf5t@kube-1:Running zpqz4@kube-3:Running
23:21:56 web=whoami-66698d6646-fxf5t 200 0.012688 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | 4nw7j@kube-3:Running fxf5t@kube-1:Running zpqz4@kube-3:Running
...
```

> **Finding:** 23:21:50 → 23:22:00, 10 s (round 1: 7 s) ([outputs/47](outputs/47-drain-r2.log)). Evicted: 2 whoami, 2 Traefik, metrics-server (moved there during the failover), coredns, local-path-provisioner and calico-typha (a Deployment; calico-node and csi-node-driver are DaemonSets and stay). Replacements on kube-3 Running within about 2 s.

> **Finding:** kube-2 had picked up kube-3's Traefik in the failover. kube-3 was NotReady-tainted, so `nodeTaintsPolicy: Honor` let it double up, same as round 1.

> **Finding:** 2 lost requests: the `502` in 6 ms is the termination race (Traefik still had the endpoint, the pod was already gone), the `000` after 2 s is a dead backend still listed. Round 1 lost 1. Same cause, same remedy: PDB and a preStop sleep on the real apps.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl uncordon kube-2
node/kube-2 uncordoned
```

> **Finding:** placement after: whoami kube-1 1, kube-3 2, kube-2 0. Nothing moves back, that is descheduler territory.

### Round 2 summary

| | round 1 flannel | round 2 Calico (operator, nftables, VXLANCrossSubnet) |
|---|---|---|
| setup | ~10 min (roadblock 2) | ~32 min init → all Ready (roadblock 4 ~22 min) + roadblock 5 |
| roadblocks | 1 new (CNI agent vs SELinux) | 2 new: operator vs SELinux (dontaudit), routed CNI vs firewalld |
| RAM used sum | 4026 MB | 5298 MB (+1272, +32 %), Calico's pods ~820 MB |
| NetworkPolicy | not enforced | **enforced** |
| pod → pod | 0.4-0.5 ms (3.4 ms first) | 0.52-0.55 ms, no slow first packet |
| failover (follower) | NotReady +46 s, ~70 % failing ~50 s, pod +349 s | NotReady +52 s, 62 % failing ~52 s, pod +354 s |
| drain | 7 s, 1 lost | 10 s, 2 lost |
| extras | none | Whisker/Goldmane flow UI, tiers, staged policies, calico-apiserver |

> **Decision:** no trimmed-Calico measurement, on to Cilium.

## Round 3: Cilium

### Cilium decisions

Versions from the GitHub API: Cilium v1.20.5, cilium CLI v0.20.3.

Chart facts from the v1.20.5 values.yaml: the agent is not privileged but gets `seLinuxOptions.type: spc_t` and capabilities by default. kubeProxyReplacement false, routingMode tunnel, ipam cluster-pool 10.0.0.0/8, l2announcements, bgpControlPlane and hostFirewall off.

[decisions.md](decisions.md) covers install, kube-proxy replacement, routing, LB IPs and BGP, IPAM, Hubble and the firewalld cleanup.

> **Decision:** all 7 suggestions: Helm plus CLI, full kube-proxy replacement, native routing, L2 announcements for .20 with kube-vip only for the API VIP, cluster-pool 10.42.0.0/16, Hubble on, firewalld with the Calico port out, the Cilium ports in and the node-to-pod policy removed for the round. The study shows the direction, dialling in comes after. Test only what can change the verdict (policies, SELinux/firewalld fit, RAM, failover). BGP can't change it (no BGP-capable home router), so it stays an optional extra.

### Tear down round 2

The round procedure: reset, CNI config, /var/log/pods, reboot.

> **Finding:** reset rc=0 ×3, 0 CNI files, 0 cali links, etcd empty, 0 calico nft tables. But /var/log/pods was not empty:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
      echo $h (ssh $h "sudo sh -c 'ls /var/log/pods | wc -l'")
  end
kube-1 18
kube-2 9
kube-3 15
```

> **Finding:** `sudo rm -rf /var/log/pods/*` was expanded by the user's shell, which can't read /var/log/pods, so rm got the literal `*` and did nothing. The same glob trap as in round 2.

<sub>bash · kube-1, fish · ctl-0</sub>
```console
tim@kube-1:~$ sudo sh -c "rm -rf /var/log/pods/* /var/log/containers/*"
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
      echo $h (ssh $h "sudo sh -c 'ls /var/log/pods | wc -l'")
  end
kube-1 0
kube-2 0
kube-3 0
```

firewalld zone kube: 5473/tcp out, 4240/tcp (cilium health) and 4244/tcp (hubble relay → agents) in, policy `node-to-pod` deleted to test roadblock 5 again.

> **Finding:** `firewall-cmd --get-policies` also lists `gateway-*` policies. These are firewalld's shipped policy definitions, not active without their zones.

### Stage the round 3 configs

- `configs/round3/cluster.yaml`: round 1's plus `skipPhases: [addon/kube-proxy]` in the InitConfiguration (the declarative form of `--skip-phases`)
- `configs/round3/kube-vip-{kube-1,node}.yaml`: `svc_enable: "false"`. kube-vip only holds the API VIP .10, else kube-vip and Cilium would both answer ARP for .20
- `configs/cluster/round3/cilium-values.yaml`: kubeProxyReplacement true, k8sServiceHost 10.10.0.10:6443 (without kube-proxy the agent can't use the kubernetes Service IP to find the API), routingMode native with ipv4NativeRoutingCIDR 10.42.0.0/16 and autoDirectNodeRoutes, ipam cluster-pool 10.42.0.0/16 with /24 per node, l2announcements on, hubble relay and ui
- `configs/cluster/round3/cilium-lb.yaml`: CiliumLoadBalancerIPPool (cilium.io/v2) .20-.29, CiliumL2AnnouncementPolicy (cilium.io/v2alpha1, checked in the v1.20.5 source tree) on eth0 for LB IPs
- `configs/cluster/round3/traefik-values.yaml`: annotation `lbipam.cilium.io/ips: 10.10.0.20` instead of kube-vip's

> **Finding:** the L2 announcement docs suggest raising `k8sClientRateLimit` for many services (one lease renewal per service). Left at the default for one service.

### Init kube-1 without kube-proxy

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ date +%T; (umask 077; sudo kubeadm init --config /tmp/cluster.yaml > /tmp/init-r3.log 2>&1); echo rc=$?; date +%T
22:29:02
rc=0
22:29:11
tim@kube-1:~$ grep -c kube-proxy /tmp/init-r3.log
0
```

> **Finding:** 9 s, and no `kube-proxy` line in the init log: skipPhases worked.

kube-vip back on admin.conf (services mode off), kubeconfig on ctl-0 refreshed.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system get ds
No resources found in kube-system namespace.
tim@ctl-0:~$ kubectl -n kube-system get pods
NAME                             READY   STATUS    RESTARTS   AGE
coredns-...                      0/1     Pending   0          ...
coredns-...                      0/1     Pending   0          ...
etcd-kube-1                      1/1     Running   0          ...
kube-apiserver-kube-1            1/1     Running   0          ...
kube-controller-manager-kube-1   1/1     Running   0          ...
kube-scheduler-kube-1            1/1     Running   0          ...
kube-vip-kube-1                  1/1     Running   0          ...
```

> **Finding:** no kube-proxy, no DaemonSet at all. Control plane RESTARTS 0: the clean /var/log/pods fixed round 2's counter. CoreDNS waits for a CNI.

### Install Cilium with Helm

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ helm repo add cilium https://helm.cilium.io
"cilium" has been added to your repositories
tim@ctl-0:~$ helm install cilium cilium/cilium --version 1.20.5 -n kube-system \
    -f cilium-values.yaml
NAME: cilium
...
NAMESPACE: kube-system
STATUS: deployed
REVISION: 1
...
tim@ctl-0:~$ kubectl -n kube-system rollout status ds/cilium
...
daemon set "cilium" successfully rolled out
tim@ctl-0:~$ kubectl -n kube-system get pods
NAME                    READY   STATUS              RESTARTS   AGE
cilium-...              1/1     Running             0          44s
cilium-envoy-...        0/1     Running             0          44s
cilium-operator-...     1/1     Running             0          44s
cilium-operator-...     0/1     Pending             0          44s
coredns-...             0/1     ContainerCreating   0          ...
coredns-...             0/1     ContainerCreating   0          ...
...
hubble-relay-...        0/1     ContainerCreating   0          44s
hubble-ui-...           0/2     ContainerCreating   0          44s
...
```

> **Finding:** installed 23:30:13 (ctl-0), ds/cilium rolled out at 23:30:57 (44 s), kube-1 Ready. cilium-envoy is a separate Envoy DaemonSet for L7 policies and ingress, default since 1.16. The operator runs 2 replicas with anti-affinity, so one stays Pending on a single node.

> **Finding:** at +93 s envoy, CoreDNS (10.42.0.49 / .193), hubble-relay and hubble-ui are all Running. Only startup and readiness probe warnings while starting (connection refused on 9234/9879/9878/8181), gone after. No roadblock so far: the agent ships spc_t, no SELinux denial. Pod IPs on kube-1 come from 10.42.0.0/24, the first cluster-pool /24.

### Join kube-2 and kube-3

join.yaml with the round 3 kube-vip variant, same loop as round 2.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-2 kube-3
      ssh kube-1 'sudo kubeadm token create --print-join-command; sudo kubeadm init phase upload-certs --upload-certs | tail -n 1' \
          | ssh $h 'sudo sh join-node.sh'
  end
ip=10.10.0.12 join rc=0
ip=10.10.0.13 join rc=0
```

45 s later:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES           AGE   VERSION
kube-1   Ready    control-plane   ...   ...
kube-2   Ready    control-plane   ...   ...
kube-3   Ready    control-plane   ...   ...
```

> **Finding:** kube-2 joined at 22:32:36, kube-3 at 22:32:57 (node time). No taints, cilium agent and envoy on each node, operator 2/2 (kube-1, kube-2). Pod network on all nodes about 3.5 min after the Helm install.

### cilium CLI

The distro repos have cilium CLI 0.19.6, upstream is 0.20.3.

> **Decision:** cilium CLI from pacman (0.19.6, updated with the system), not the GitHub binary.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ pacman -Ql cilium-cli | grep /bin/
cilium-cli /usr/bin/cilium-cli
tim@ctl-0:~$ env KUBECONFIG=~/.kube/kubelab.conf cilium-cli status --wait
    /¯¯\
 /¯¯\__/¯¯\    Cilium:             6 errors
 \__/¯¯\__/    Operator:           OK
 /¯¯\__/¯¯\    Envoy DaemonSet:    OK
 \__/¯¯\__/    Hubble Relay:       OK
    \__/       ClusterMesh:        disabled

DaemonSet              cilium                   Desired: 3, Ready: 3/3, Available: 3/3
DaemonSet              cilium-envoy             Desired: 3, Ready: 3/3, Available: 3/3
Deployment             cilium-operator          Desired: 2, Ready: 2/2, Available: 2/2
Deployment             hubble-relay             Desired: 1, Ready: 1/1, Available: 1/1
Deployment             hubble-ui                Desired: 1, Ready: 1/1, Available: 1/1
...
Cluster Pods:          4/4 managed by Cilium
Helm chart version:    1.20.5
...
Errors:                cilium             cilium-8r2sc    unable to retrieve cilium status: command failed (pod=kube-system/cilium-8r2sc, container=cilium-agent): unable to upgrade connection: error dialing backend: remote error: tls: internal error
                       cilium             cilium-8r2sc    unable to retrieve cilium endpoint information: command failed (pod=kube-system/cilium-8r2sc, container=cilium-agent): unable to upgrade connection: error dialing backend: remote error: tls: internal error
...
^C
```

> **Finding:** on Arch the binary is `cilium-cli`, not `cilium`. It has no `--kubeconfig` flag, hence `env KUBECONFIG=...`.

> **Finding:** the CLI execs into the agents, exec goes through the kubelet, and the kubelets have no serving cert yet (CSRs pending). `--wait` loops forever on it ([outputs/48](outputs/48-r3-cilium-status.txt)).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get csr --field-selector spec.signerName=kubernetes.io/kubelet-serving -o name \
    | xargs kubectl certificate approve
certificatesigningrequest.certificates.k8s.io/... approved
...
tim@ctl-0:~$ env KUBECONFIG=~/.kube/kubelab.conf cilium-cli status
...
 /¯¯\__/¯¯\    Cilium:             OK
...
```

> **Finding:** 4 CSRs (kube-1 ×2, kube-2, kube-3), SANs checked. `cilium-cli status --verbose` printed nothing for KubeProxyReplacement, 0.19.6 has no such detail there.

### Check the datapath

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status
...
KubeProxyReplacement: True [eth0 10.10.0.11 10.10.0.10 (Direct Routing)]
Host firewall: Disabled
...
Routing: Network: Native Host: Legacy
...
Masquerading: IPTables
...
```

> **Finding:** a gap in [decisions.md](decisions.md). Without `bpf.masquerade: true` Cilium keeps legacy host routing: traffic to and from the host goes through the normal kernel stack, netfilter included, so firewalld still sees it. Full eBPF host routing (`Host: BPF`, packets redirected in eBPF before netfilter's forward hook) needs BPF masquerading on. Upstream's tuning guide recommends it, it isn't the chart default.

### Roadblock 5 again

<sub>fish · ctl-0, bash · kube-3</sub>
```console
tim@ctl-0:~$ kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.9.1/components.yaml
...
deployment.apps/metrics-server created
...
tim@ctl-0:~$ kubectl -n kube-system get pods -l k8s-app=metrics-server -o wide
NAME                 READY   STATUS    RESTARTS   AGE   IP            NODE     ...
metrics-server-...   1/1     Running   0          ...   10.42.2.250   kube-3   ...
tim@ctl-0:~$ kubectl top nodes
error: Metrics API not available
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
      echo $h (ssh $h "curl -sk -m 2 -o /dev/null -w '%{http_code}' https://10.42.2.250:10250/livez || echo ' FAIL'")
  end
kube-1 000 FAIL
kube-2 000 FAIL
kube-3 200
tim@kube-3:~$ sudo journalctl -k | grep REJECT
Dec 12 22:38:37 kube-3 kernel: filter_FWD_kube_REJECT: IN=eth0 OUT=cilium_host MAC=... SRC=10.10.0.11 DST=10.42.2.250 LEN=60 TOS=0x00 PREC=0x00 TTL=63 ID=59957 DF PROTO=TCP SPT=50030 DPT=10250 WINDOW=64240 RES=0x00 SYN URGP=0
...
```

> **Finding:** same wall as round 2 ([outputs/49](outputs/49-r3-roadblock5.txt)). With native routing, pod traffic leaves through cilium_host, Calico's went to cali\*.

Options: (a) `bpf.masquerade: true` for eBPF host routing, which should skip firewalld's forward chain (the eBPF setup this round was meant to test), or (b) put the node-to-pod policy back as in round 2.

> **Decision:** (a) `bpf.masquerade: true`, added to `configs/cluster/round3/cilium-values.yaml`. Fallback: the node-to-pod policy.

### Fix roadblock 5 with eBPF host routing

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ helm upgrade cilium cilium/cilium --version 1.20.5 -n kube-system \
    -f cilium-values.yaml
...
STATUS: deployed
REVISION: 2
...
tim@ctl-0:~$ kubectl -n kube-system rollout restart ds/cilium
daemonset.apps/cilium restarted
tim@ctl-0:~$ kubectl -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status
...
Routing: Network: Native Host: BPF
...
Masquerading: BPF [eth0] 10.42.0.0/16
...
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
      echo $h (ssh $h "curl -sk -m 2 -o /dev/null -w '%{http_code}' https://10.42.2.250:10250/livez || echo ' FAIL'")
  end
kube-1 200
kube-2 200
kube-3 200
```

> **Finding:** the agents restart one node at a time. `kubectl top nodes` works (CPU 37-63 % right after the agent restarts). Roadblock 5 solved without any firewalld rule: eBPF host routing hands the packet to the pod before netfilter's forward hook, so firewalld never sees it.

> **Finding:** the flip side, for the production revisit: with eBPF host routing firewalld no longer filters traffic into pods at all. Protecting pods on the node would be Cilium's job (CiliumNetworkPolicy, host firewall).

### Part 5 test: pod to pod and DNS

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system rollout restart deploy/coredns
deployment.apps/coredns restarted
tim@ctl-0:~$ kubectl get pods -o wide
NAME       READY   STATUS    RESTARTS   AGE   IP            NODE     NOMINATED NODE   READINESS GATES
t-kube-1   1/1     Running   0          15s   10.42.0.152   kube-1   <none>           <none>
t-kube-3   1/1     Running   0          15s   10.42.2.43    kube-3   <none>           <none>
tim@ctl-0:~$ kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
NAME                       READY   STATUS    RESTARTS   AGE   IP            NODE     NOMINATED NODE   READINESS GATES
coredns-5d5749595d-ldr5g   1/1     Running   0          16s   10.42.2.241   kube-3   <none>           <none>
coredns-5d5749595d-txlql   1/1     Running   0          16s   10.42.1.102   kube-2   <none>           <none>
tim@ctl-0:~$ kubectl exec t-kube-1 -- ping -c 3 10.42.2.43
PING 10.42.2.43 (10.42.2.43): 56 data bytes
64 bytes from 10.42.2.43: seq=0 ttl=62 time=0.640 ms
64 bytes from 10.42.2.43: seq=1 ttl=62 time=0.392 ms
64 bytes from 10.42.2.43: seq=2 ttl=62 time=0.412 ms

--- 10.42.2.43 ping statistics ---
3 packets transmitted, 3 packets received, 0% packet loss
round-trip min/avg/max = 0.392/0.481/0.640 ms
tim@ctl-0:~$ kubectl exec t-kube-1 -- nslookup kubernetes.default
Server:		10.43.0.10
Address:	10.43.0.10:53

Name:	kubernetes.default.svc.cluster.local
Address: 10.43.0.1
```

> **Finding:** ttl 63 was expected, but the eBPF redirect still decrements the TTL like a router hop on each node ([outputs/50](outputs/50-r3-pod-to-pod.txt)). Pod CIDRs per node: kube-1 10.42.0.0/24, kube-2 10.42.1.0/24, kube-3 10.42.2.0/24.

### Storage and LB pool

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl logs t-pvc
hello
tim@ctl-0:~$ kubectl apply -f cilium-lb.yaml
ciliumloadbalancerippool.cilium.io/lab created
ciliuml2announcementpolicy.cilium.io/lab created
tim@ctl-0:~$ kubectl get ciliumloadbalancerippools
NAME   DISABLED   CONFLICTING   IPS AVAILABLE   AGE
lab    false      False         10              ...
```

> **Finding:** local-path PVC Bound, t-pvc on kube-3, no roadblock.

### Ingress: Traefik on a Cilium LB IP

Traefik 43.2.0 with the annotation `lbipam.cilium.io/ips: 10.10.0.20`, whoami 3 pods.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ helm install traefik traefik/traefik --version 43.2.0 -n traefik --create-namespace \
    -f traefik-values.yaml
...
STATUS: deployed
...
tim@ctl-0:~$ kubectl -n traefik get svc traefik
NAME      TYPE           CLUSTER-IP   EXTERNAL-IP   PORT(S)   AGE
traefik   LoadBalancer   ...          10.10.0.20    ...       ...
tim@ctl-0:~$ kubectl -n kube-system get lease cilium-l2announce-traefik.traefik
NAME                                HOLDER   AGE
cilium-l2announce-traefik.traefik   kube-2   ...
```

> **Finding:** .20 comes from the Cilium pool and is announced by kube-2. The API VIP .10 stays with kube-vip on kube-1, so API and app traffic now land on different nodes. ctl-0 → .20: 200 ×6. L2 announcements replace kube-vip's services mode with no extra component.

### Part 7 test 2: NetworkPolicy

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl run t-client --image=busybox -- sleep infinity
pod/t-client created
tim@ctl-0:~$ kubectl wait --for=condition=Ready pod/t-client
pod/t-client condition met
tim@ctl-0:~$ kubectl -n demo apply -f netpol.yaml
networkpolicy.networking.k8s.io/deny-all created
networkpolicy.networking.k8s.io/allow-traefik created
tim@ctl-0:~$ kubectl exec t-client -- wget -qO- -T 5 http://whoami.demo
wget: download timed out
command terminated with exit code 1
tim@ctl-0:~$ curl -s -H 'Host: ...' http://10.10.0.20/ | grep -E 'Hostname|X-Forwarded-For|X-Real-Ip'
Hostname: whoami-66698d6646-8c6jx
X-Forwarded-For: .2
X-Real-Ip: .2
```

> **Finding:** `netpol_ok = yes` ([outputs/51](outputs/51-r3-netpol.txt)). Direct is blocked, through Traefik is allowed.

### Client IP check

The one sample above shows ctl-0's own address (.2). With `externalTrafficPolicy: Cluster` Cilium's default LB mode SNATs when the backend is on another node, so that request may simply have hit the Traefik on kube-2, the L2 holder. More samples, 6 rounds of 12 requests:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for i in (seq 6)
      for j in (seq 12)
          curl -s -H 'Host: ...' http://10.10.0.20/ | grep X-Real-Ip
      end | sort | uniq -c
  end
      8 X-Real-Ip: 10.10.0.12
      4 X-Real-Ip: .2
     11 X-Real-Ip: 10.10.0.12
      1 X-Real-Ip: .2
      9 X-Real-Ip: 10.10.0.12
      3 X-Real-Ip: .2
      7 X-Real-Ip: 10.10.0.12
      5 X-Real-Ip: .2
      6 X-Real-Ip: 10.10.0.12
      6 X-Real-Ip: .2
      8 X-Real-Ip: 10.10.0.12
      4 X-Real-Ip: .2
```

> **Finding:** 23 × .2 (ctl-0), 49 × 10.10.0.12 (kube-2), so 32 %, about 1 in 3. Traefik sees the real client only when kube-2 (the .20 holder) sends the request to its own local Traefik pod. The other two Traefik pods get it SNATed to kube-2's IP. Cilium as configured does not keep client IPs with `externalTrafficPolicy: Cluster`, same as kube-proxy. The "client IP kept" claim in [decisions.md](decisions.md) was too broad.

> **Finding:** known fixes, not tested (dialling in comes after the study): `loadBalancer.mode: dsr` (direct server return, needs native routing, which this setup has: the backend node answers the client directly with the original source kept), or `externalTrafficPolicy: Local` on Traefik's Service (only nodes with a local Traefik pod handle .20, and the L2 announcement then only picks such nodes). Local works with kube-vip/kube-proxy too, DSR is Cilium-only.

### RAM at idle

Cleanup at 23:46:48 (ctl-0), measured at 00:02:51 after 16 min idle ([outputs/52](outputs/52-ram-round3.txt)), values in MB:

| node | used | avail | kubepods ws | anon | cp | round 1 | round 2 |
|---|---|---|---|---|---|---|---|
| kube-1 | 1778 | 2131 | 1147 | 859 | 660 | 1526 | 2257 |
| kube-2 | 1564 | 2345 | 927 | 670 | 491 | 1303 | 1522 |
| kube-3 | 1546 | 2363 | 931 | 649 | 470 | 1197 | 1519 |
| sum | **4888** | | | | | 4026 | 5298 |

vs flannel **+862 (+21 %)**, vs Calico **−410 (−8 %)**.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl -n kube-system top pods
NAME                               CPU(cores)   MEMORY(bytes)
cilium-4rfzl                       17m          120Mi
cilium-9jv7t                       21m          127Mi
cilium-envoy-9w2zr                 2m           17Mi
cilium-envoy-rt24v                 2m           17Mi
cilium-envoy-s6j9h                 2m           17Mi
cilium-nndqc                       21m          117Mi
cilium-operator-54c7c644c4-5px9q   1m           40Mi
cilium-operator-54c7c644c4-q8thn   4m           56Mi
...
hubble-relay-66867f6cb8-77q9m      1m           29Mi
hubble-ui-5449bc75db-jc9dn         1m           24Mi
...
```

> **Finding:** Cilium's own pods use about 564 MB. kube-proxy is gone (it was ~20-30 MB per node in rounds 1-2). Calico's were about 820 MB. Cilium spreads more evenly: agents per node, few singletons, where Calico had ~490 MB of singletons, mostly on kube-1.

> **Finding:** setup from init 23:29:02 to all three Ready 23:33:42 (ctl-0), about 5 min, then roadblock 5 (~8 min incl. the decision).

### What the rounds show so far

> **Finding:** the decisive differences are NetworkPolicy (flannel has none, a knock-out), the fit with SELinux and firewalld (Calico 2 roadblocks, Cilium 1 plus firewalld blind to pod traffic) and RAM (+300-400 MB per 4 GB node). Failover, drain and latency are CNI-independent, which is also an insight. The CNI question is down to Calico vs Cilium, or flannel with a policy controller, which is what k3s ships (kube-router). So k3s is the most important remaining round.

> **Finding:** a CRI-O round would test RAM (likely noise), SELinux (likely the same), the update path (containerd here comes from GitHub binaries with no dnf updates, CRI-O comes as an RPM via dnf, or containerd.io as an RPM from Docker's repo), version coupling (CRI-O minor = Kubernetes minor), short image names, and CV (the OpenShift runtime).

> **Decision:** CRI-O is decided on paper and only tested if the result is kubeadm. If k3s wins, the question goes away (k3s ships and updates its own containerd). Next after round 3: k3s.

### Failover: stop kube-3

Before the run: leases controller-manager, scheduler, plndr-cp-lock (.10) and cilium-operator-resource-lock on kube-1, cilium-l2announce-traefik.traefik (.20) on kube-2. kube-3 has one whoami and one Traefik, no lease. Same setup as rounds 1-2.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm stop 183
```

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ./failover-watch.sh
...
00:04:18 web=whoami-66698d6646-vt6m8 200 0.002728 | kube-1=Ready kube-2=Ready kube-3=Ready  | 8c6jx@kube-3:Running p85m6@kube-2:Running vt6m8@kube-1:Running
00:04:20 web= 000 2.005813 | kube-1=Ready kube-2=Ready kube-3=Ready  | 8c6jx@kube-3:Running p85m6@kube-2:Running vt6m8@kube-1:Running
00:04:23 web=whoami-66698d6646-vt6m8 200 0.002771 | kube-1=Ready kube-2=Ready kube-3=Ready  | 8c6jx@kube-3:Running p85m6@kube-2:Running vt6m8@kube-1:Running
...
00:05:01 web= 000 2.006061 | kube-1=Ready kube-2=Ready kube-3=NotReady  | 8c6jx@kube-3:Running p85m6@kube-2:Running vt6m8@kube-1:Running
00:05:04 web=whoami-66698d6646-p85m6 200 0.002046 | kube-1=Ready kube-2=Ready kube-3=NotReady  | 8c6jx@kube-3:Running p85m6@kube-2:Running vt6m8@kube-1:Running
...
00:10:03 web=whoami-66698d6646-vt6m8 200 0.008988 | kube-1=Ready kube-2=Ready kube-3=NotReady  | 8c6jx@kube-3:Terminating m7m2p@kube-2:ContainerCreating p85m6@kube-2:Running vt6m8@kube-1:Running
00:10:04 web=whoami-66698d6646-p85m6 200 0.005685 | kube-1=Ready kube-2=Ready kube-3=NotReady  | 8c6jx@kube-3:Terminating m7m2p@kube-2:Running p85m6@kube-2:Running vt6m8@kube-1:Running
...
```

| time (ctl-0) | +s | what |
|---|---|---|
| 00:04:18 | 0 | last clean line, stop |
| 00:04:20 | +2 | first `000` |
| 00:05:01 | +43 | kube-3 `NotReady`, last `000` |
| 00:10:03 | +345 | replacement m7m2p on kube-2 `ContainerCreating`, 8c6jx `Terminating` |
| 00:10:04 | +346 | m7m2p `Running` |

> **Finding:** 12 of 17 samples failed in the window (71 %), then 313 × 200 ([outputs/53](outputs/53-failover-r3-kube-3.log)). Same as rounds 1 and 2, even though Cilium replaces kube-proxy: Cilium's eBPF service map drops the dead backends at the same moment kube-proxy would, when the endpoints go NotReady. The node timers decide it, not the service implementation. results.csv round 3 failover_s = 345.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm start 183
```

60 s later:

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES           AGE   VERSION
kube-1   Ready    control-plane   ...   ...
kube-2   Ready    control-plane   ...   ...
kube-3   Ready    control-plane   ...   ...
```

> **Finding:** 8c6jx is gone. whoami kube-1 1, kube-2 2.

### Drain kube-2

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl drain kube-2 --ignore-daemonsets --delete-emptydir-data
node/kube-2 cordoned
Warning: ignoring DaemonSet-managed Pods: ...
evicting pod demo/whoami-66698d6646-m7m2p
evicting pod demo/whoami-66698d6646-p85m6
evicting pod kube-system/cilium-operator-...
...
pod/whoami-66698d6646-m7m2p evicted
pod/whoami-66698d6646-p85m6 evicted
...
node/kube-2 drained
```

The watcher on ctl-0 during the drain:

```console
00:13:10 web=whoami-66698d6646-vt6m8 200 0.002900 | kube-1=Ready kube-2=Ready kube-3=Ready  | m7m2p@kube-2:Running p85m6@kube-2:Running vt6m8@kube-1:Running
00:13:11 web= 502 0.033742 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | hwf9n@kube-3:Pending m7m2p@kube-2:Terminating p85m6@kube-2:Terminating sxm85@kube-3:ContainerCreating vt6m8@kube-1:Running
00:13:12 web=whoami-66698d6646-vt6m8 200 0.004044 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | hwf9n@kube-3:ContainerCreating sxm85@kube-3:ContainerCreating vt6m8@kube-1:Running
00:13:14 web=whoami-66698d6646-vt6m8 200 0.003174 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | hwf9n@kube-3:Running sxm85@kube-3:Running vt6m8@kube-1:Running
...
```

> **Finding:** 00:13:11 → 00:13:20, 9 s ([outputs/54](outputs/54-drain-r3.log)). Evicted 2 whoami, 2 Traefik (doubled up after the failover, as in rounds 1-2), coredns, cilium-operator (a Deployment), local-path-provisioner and metrics-server. DaemonSets stay (cilium agent, envoy). 1 lost request: the `502` in 34 ms, the termination race.

> **Finding:** the .20 L2 lease stayed on kube-2 (its agent still runs), so .20 traffic kept entering through the cordoned node and got forwarded, no blip.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl uncordon kube-2
node/kube-2 uncordoned
```

### Round 3 summary

| | round 1 flannel | round 2 Calico | round 3 Cilium |
|---|---|---|---|
| setup init → all Ready | ~10 min | ~32 min (roadblock 4) | **~5 min** |
| new roadblocks | 1 (SELinux) | 2 (SELinux dontaudit, firewalld) | 1 (firewalld, same as Calico's, gone with eBPF host routing) |
| RAM used sum | 4026 | 5298 (+32 %) | **4888 (+21 %)** |
| CNI pods | ~20 MB/node | ~820 MB (490 singletons) | ~564 MB (mostly per node) |
| NetworkPolicy | no | yes | yes |
| pod → pod | 0.4-0.5 ms | 0.52-0.55 ms | 0.39-0.64 ms |
| failover (follower) | +46 / ~50 s / +349 | +52 / ~52 s / +354 | +43 / ~43 s / +346 |
| drain | 7 s, 1 lost | 10 s, 2 lost | 9 s, 1 lost |
| LB IPs | kube-vip | kube-vip | Cilium L2 (no extra component) |
| client IP | lost | lost | lost by default (1 in 3), DSR/Local would fix |
| firewalld | works | needs node-to-pod policy | bypassed for pod traffic (eBPF) |
| extras | none | Whisker/Goldmane, tiers | Hubble, L7 policies (Envoy), kube-proxy gone |

## Round 5: k3s

### Pick the k3s versions

k3s stable is v1.37.3+k3s1. v1.37.4 exists only as rc3, so k3s is one patch behind kubeadm's 1.37.4. The option matrix for this round is in [decisions.md](decisions.md).

> **Finding:** k3s-selinux for EL10 exists only in the testing channel (k3s-selinux 1.7-5.el10, release `v1.7.testing.5`, 2026-10-28). The stable channel (`v1.6.stable.1`, 2024) has el7/8/9 only. So the EL10 policy is testing only.

> **Decision:** take all five suggestions. Testing el10 k3s-selinux. Install script pinned plus a config.yaml. Keep flannel, NetworkPolicies, local-path, metrics-server and CoreDNS. Our own Traefik and kube-vip instead of the bundled Traefik and servicelb. System containerd and kubelet stopped. Embedded etcd, kube-vip as a static pod, tls-san. firewalld 8472/udp back.

### Prepare the nodes for k3s

`configs/round5/node-prep.sh` runs as root. It resets kubeadm, removes the CNI config and /var/log/pods, disables the system kubelet and containerd, adjusts firewalld (4240/4244 out, 8472/udp in) and installs k3s-selinux el10 from the GitHub release with Rancher's key imported and `rpm -K` printed before `dnf install`. Then it reboots.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h sudo bash /tmp/node-prep.sh
end
kube-1 reset rc=0
/tmp/k3s-selinux.rpm: digests SIGNATURES NOT OK
...
kube-2 reset rc=0
/tmp/k3s-selinux.rpm: digests SIGNATURES NOT OK
...
kube-3 reset rc=0
/tmp/k3s-selinux.rpm: digests SIGNATURES NOT OK
...
tim@ctl-0:~$ ssh kube-1 systemctl is-active kubelet containerd
inactive
inactive
tim@ctl-0:~$ ssh kube-1 sudo firewall-cmd --zone=kube --list-ports
2379-2380/tcp 6443/tcp 10250/tcp 10257/tcp 10259/tcp 8472/udp
```

> **Finding:** after the reboot all three have 0 pods and 0 cilium links. But the script went on and installed k3s-selinux-1.7-5.el10 after the failed check. It only printed the check, it didn't stop. And dnf installs local package files without a gpg check by default (`localpkg_gpgcheck=0`). So an unverified SELinux policy module was loaded on all three nodes. No k3s yet.

### Find the missing key

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ rpm -Kv /tmp/k3s-selinux.rpm
/tmp/k3s-selinux.rpm:
    Header V4 RSA/SHA256 Signature, key ID c850f11b: NOKEY
...
tim@kube-1:~$ sudo rpm --import https://rpm-testing.rancher.io/public.key
tim@kube-1:~$ rpm -K /tmp/k3s-selinux.rpm
/tmp/k3s-selinux.rpm: digests signatures OK
```

> **Finding:** the testing channel is signed with Rancher's testing key (c850f11b), not the stable key (e257814a) that was imported. Both are "Rancher (CI)". The package was genuine, the key was missing. RPM 4.19 prints a missing key as `SIGNATURES NOT OK` in the short form, `-Kv` shows `NOKEY`.

> **Fix:** node-prep.sh now imports the testing key and exits before dnf if the check fails.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-2 kube-3
    ssh $h 'sudo rpm --import https://rpm-testing.rancher.io/public.key; rpm -K /tmp/k3s-selinux.rpm'
end
/tmp/k3s-selinux.rpm: digests signatures OK
/tmp/k3s-selinux.rpm: digests signatures OK
```

### Stage the k3s config

`configs/round5/config-kube-1.yaml`: cluster-init, node-ip, tls-san 10.10.0.10, `selinux: true`, Traefik and servicelb disabled, k3s's default CIDRs. `configs/round5/kube-vip.yaml` is the round 1 manifest with `svc_enable: true` and the kubeconfig hostPath pointed at /etc/rancher/k3s/k3s.yaml.

> **Finding:** the hostPath needs `type: File`. A hostPath without a type that doesn't exist yet gets created as a directory by the runtime, which would block k3s from writing its kubeconfig.

### Roadblock 6: the k3s binary has the wrong SELinux label

Install on kube-1 with the pinned version and the installer's RPM step skipped (the policy is already in).

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ curl -sfL https://get.k3s.io -o /tmp/k3s-install.sh
tim@kube-1:~$ sudo INSTALL_K3S_VERSION=v1.37.3+k3s1 INSTALL_K3S_SKIP_SELINUX_RPM=true \
    sh /tmp/k3s-install.sh
...
Job for k3s.service failed ...
tim@kube-1:~$ sudo k3s kubectl get nodes
sudo: k3s: command not found
tim@kube-1:~$ sudo journalctl -u k3s
...
Dec 12 23:22:24 kube-1 (k3s)[1516]: k3s.service: Unable to locate executable '/usr/local/bin/k3s': Permission denied
Dec 12 23:22:24 kube-1 (k3s)[1516]: k3s.service: Failed at step EXEC spawning /usr/local/bin/k3s: Permission denied
Dec 12 23:22:24 kube-1 systemd[1]: k3s.service: Failed with result 'exit-code'.
Dec 12 23:22:24 kube-1 systemd[1]: Failed to start k3s.service - Lightweight Kubernetes.
tim@kube-1:~$ ls -Z /usr/local/bin/k3s
unconfined_u:object_r:user_tmp_t:s0 /usr/local/bin/k3s
tim@kube-1:~$ matchpathcon /usr/local/bin/k3s
/usr/local/bin/k3s	system_u:object_r:container_runtime_exec_t:s0
```

> **Finding:** the install ran 23:21:48 to 23:21:53 (node time) with rc=1. The installer downloads into a temp dir and moves the binary. mv keeps the `user_tmp_t` label, and systemd (init_t) may not execute user_tmp_t. The policy from k3s-selinux wants `container_runtime_exec_t`. With `INSTALL_K3S_SKIP_SELINUX_RPM=true` the installer skips its relabel step as well. `sudo k3s` fails because secure_path has no /usr/local/bin. `ausearch` hung again and was dropped.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo restorecon -v /usr/local/bin/k3s
Relabeled /usr/local/bin/k3s from unconfined_u:object_r:user_tmp_t:s0 to unconfined_u:object_r:container_runtime_exec_t:s0
tim@kube-1:~$ sudo systemctl restart k3s
tim@kube-1:~$ systemctl is-active k3s
active
```

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES                AGE   VERSION
kube-1   Ready    control-plane,etcd   30s   v1.37.3+k3s1
tim@ctl-0:~$ kubectl get pods -A -o wide
NAMESPACE     NAME                                      READY   STATUS      RESTARTS   AGE   IP           NODE   ...
kube-system   coredns-b665f9f77-9n47q                   1/1     Running     0          24s   10.42.0.31   kube-1 ...
kube-system   helm-install-gateway-api-crd-jzhw2        0/1     Completed   0          24s   10.42.0.28   kube-1 ...
kube-system   kube-vip-kube-1                           1/1     Running     0          30s   10.10.0.11   kube-1 ...
kube-system   local-path-provisioner-56c6584955-mfgwg   1/1     Running     0          24s   10.42.0.30   kube-1 ...
kube-system   metrics-server-7ff696777f-n8tpk           0/1     Running     0          24s   10.42.0.29   kube-1 ...
```

> **Finding:** k3s 1.37 installs the Gateway API CRDs through its Helm controller. No Traefik, no svclb (both disabled). Full capture: [outputs/55](outputs/55-r5-k3s-start.txt).

### Join kube-2 and kube-3

`configs/round5/config-join.yaml` points at the VIP and carries the same disable list (servers with different settings refuse to join). `configs/round5/k3s-join.sh` reads the token from kube-1 on stdin into the 0600 config only, places kube-vip, runs the installer (copied from kube-1) with `INSTALL_K3S_SKIP_START=true`, relabels the binary, then starts k3s. The kubeconfig on ctl-0 is kube-1's k3s.yaml with the server changed from 127.0.0.1 to the VIP.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh kube-1 sudo cat /etc/rancher/k3s/k3s.yaml | sed 's/127.0.0.1/10.10.0.10/' > ~/.kube/config
tim@ctl-0:~$ for h in kube-2 kube-3
    ssh kube-1 sudo cat /var/lib/rancher/k3s/server/token | ssh $h sudo bash /tmp/k3s-join.sh
end
kube-2 ip=10.10.0.12 k3s start rc=0 23:25:03 label=container_runtime_exec_t
kube-3 ip=10.10.0.13 k3s start rc=0 23:25:35 label=container_runtime_exec_t
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES                AGE   VERSION
kube-1   Ready    control-plane,etcd   ...   v1.37.3+k3s1
kube-2   Ready    control-plane,etcd   ...   v1.37.3+k3s1
kube-3   Ready    control-plane,etcd   ...   v1.37.3+k3s1
tim@ctl-0:~$ kubectl get nodes -o custom-columns=NAME:.metadata.name,RUNTIME:.status.nodeInfo.containerRuntimeVersion,TAINTS:.spec.taints
NAME     RUNTIME                    TAINTS
kube-1   containerd://2.3.7-k3s1    <none>
kube-2   containerd://2.3.7-k3s1    <none>
kube-3   containerd://2.3.7-k3s1    <none>
tim@ctl-0:~$ kubectl get csr
No resources found
tim@ctl-0:~$ kubectl top nodes
NAME     CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
kube-1   ...          ...      1050Mi          ...
kube-2   ...          ...      721Mi           ...
kube-3   ...          ...      718Mi           ...
```

> **Finding:** relabel before start works, all three Ready 30 s after the joins. containerd 2.3.7-k3s1 is k3s's own build, one minor behind the 2.4.3 installed by hand in earlier rounds. k3s servers aren't tainted by default, and there are no CSRs because k3s signs the kubelet serving certs with its own CA. `kubectl top` works right away.

> **Finding:** setup from the first install 00:21:48 (ctl-0) to all Ready 00:26:05 took about 4.5 min, including roadblock 6 (about 1.5 min of it).

### Pod to pod and DNS

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get pods -o wide
NAME       READY   STATUS    RESTARTS   AGE   IP           NODE     NOMINATED NODE   READINESS GATES
t-kube-1   1/1     Running   0          15s   10.42.0.32   kube-1   <none>           <none>
t-kube-3   1/1     Running   0          15s   10.42.2.19   kube-3   <none>           <none>
tim@ctl-0:~$ kubectl exec t-kube-1 -- ping -c 3 10.42.2.19
PING 10.42.2.19 (10.42.2.19): 56 data bytes
64 bytes from 10.42.2.19: seq=0 ttl=62 time=4.599 ms
64 bytes from 10.42.2.19: seq=1 ttl=62 time=0.617 ms
64 bytes from 10.42.2.19: seq=2 ttl=62 time=0.514 ms

--- 10.42.2.19 ping statistics ---
3 packets transmitted, 3 packets received, 0% packet loss
round-trip min/avg/max = 0.514/1.910/4.599 ms
tim@ctl-0:~$ kubectl exec t-kube-1 -- nslookup kubernetes.default
Server:		10.43.0.10
Address:	10.43.0.10:53

Name:	kubernetes.default.svc.cluster.local
Address: 10.43.0.1
```

> **Finding:** the same shape as round 1's flannel: the first packet pays for ARP and VXLAN FDB learning. [outputs/56](outputs/56-r5-pod-to-pod.txt).

### Storage and Traefik

local-path is k3s's bundled provisioner with the same StorageClass name, so pvc-test.yaml is unchanged. Traefik 43.2.0 uses the round 1 values with the kube-vip annotation.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl apply -f pvc-test.yaml
persistentvolumeclaim/t-pvc created
pod/t-pvc created
tim@ctl-0:~$ kubectl get pvc t-pvc
NAME    STATUS   ...   STORAGECLASS   ...
t-pvc   Bound    ...   local-path     ...
tim@ctl-0:~$ kubectl logs t-pvc
hello
tim@ctl-0:~$ kubectl -n traefik get svc traefik
NAME      TYPE           CLUSTER-IP   EXTERNAL-IP   PORT(S)   AGE
traefik   LoadBalancer   ...          10.10.0.20    ...       ...
tim@ctl-0:~$ for i in (seq 6); curl -s -o /dev/null -w '%{http_code} ' http://10.10.0.20/; end
200 200 200 200 200 200
```

> **Finding:** t-pvc ran on kube-2. No roadblock: k3s's own SELinux handling, the one copied in roadblock 3. Traefik runs 3 pods, one per node, the EXTERNAL-IP comes from kube-vip services mode, whoami runs 3 pods.

### NetworkPolicy test

Part 7 test 2: deny-all plus allow-traefik in `demo`, then a pod in `default` calls whoami directly and through Traefik.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl run t-client --image=busybox --restart=Never -- sleep 3600
pod/t-client created
tim@ctl-0:~$ kubectl wait --for=condition=Ready pod/t-client
pod/t-client condition met
tim@ctl-0:~$ kubectl apply -f deny-all.yaml -f allow-traefik.yaml
networkpolicy.networking.k8s.io/deny-all created
networkpolicy.networking.k8s.io/allow-traefik created
tim@ctl-0:~$ kubectl exec t-client -- wget -qO- -T 3 http://whoami.demo.svc.cluster.local/
wget: can't connect to remote host (10.43.50.164): Connection refused
command terminated with exit code 1
tim@ctl-0:~$ curl -s -m5 http://10.10.0.20/ | grep Hostname
Hostname: whoami-66698d6646-n65k8
```

> **Finding:** `netpol_ok = yes`. k3s's embedded kube-router policy controller rejects (REJECT, so an instant "refused"). Calico and Cilium dropped (wget waited 3 s for "timed out"). The check's grep only knew "timed out", hence an empty first result line. `exit=0` was tee's status: fish's `$status` after a pipe is the last command's. [outputs/57](outputs/57-r5-netpol.txt).

> **Finding:** flannel enforces policies inside k3s. The round 1 knock-out doesn't apply to k3s.

### RAM after 15 min idle

Cleanup at 00:29:35 (ctl-0), measured at 00:44:18, 14.7 min idle. 17 s short of the rule, kept because the curve is flat by then.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/58-ram-round5.txt
# round 5 RAM (k3s), 15 min idle after setup
00:44:18
kube-1 used_mb=1366 avail_mb=2543 kubepods_mb=94 kubepods_anon_mb=83 cp_mb=0
kube-2 used_mb=1081 avail_mb=2828 kubepods_mb=67 kubepods_anon_mb=63 cp_mb=0
kube-3 used_mb=1031 avail_mb=2878 kubepods_mb=50 kubepods_anon_mb=48 cp_mb=0
# k3s process per node (control plane + kubelet + flannel + containerd shim parent)
kube-1: k3s-server rss_mb=836 containerd rss_mb=213
kube-2: k3s-server rss_mb=583 containerd rss_mb=194
kube-3: k3s-server rss_mb=590 containerd rss_mb=184
```

| node | used | avail | kubepods ws | k3s-server rss | containerd rss | kubeadm+flannel used |
|---|---|---|---|---|---|---|
| kube-1 | 1366 | 2543 | 94 | 836 | 213 | 1526 |
| kube-2 | 1081 | 2828 | 67 | 583 | 194 | 1303 |
| kube-3 | 1031 | 2878 | 50 | 590 | 184 | 1197 |
| sum | **3478** | | | | | 4026 |

> **Finding:** k3s is the lightest by far: −548 MB (−14 %) vs kubeadm + flannel, −1410 vs Cilium, −1820 vs Calico, with enforced NetworkPolicies. Control plane, kubelet, flannel and the policy controller all run in one process (`k3s-server`). So kubepods (only app pods plus CoreDNS, metrics and local-path) and cp_mb (0, no control plane pods) don't compare with rounds 1-3. `used` is the fair number. RSS double-counts shared pages, so rss sums above `used` are fine. [outputs/58](outputs/58-ram-round5.txt).

> **Note:** a later option was a trimmed Cilium vs k3s comparison: Hubble off (relay + ui ≈ 53 MB), Envoy back into the agent (`envoy.enabled: false`, saves the DaemonSet ≈ 51 MB), operator at 1 replica (≈ 40-56 MB), or k3s + Cilium (`flannel-backend: none`, `disable-network-policy`, `disable-kube-proxy`, Cilium as CNI).

### Failover: stop kube-3

Before the run everything sat on kube-1: the leases k3s, k3s-etcd, k3s-cloud-controller-manager, kube-controller-manager, kube-scheduler, plndr-cp-lock, plndr-svcs-lock, and both VIPs .10 and .20. kube-3 held one whoami and one Traefik. A watcher on ctl-0 curls whoami and logs node and pod states.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm stop 183
```

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/59-failover-r5-kube-3.log
...
00:46:07 web=whoami-66698d6646-b5ssn 200 0.003067 | kube-1=Ready kube-2=Ready kube-3=Ready  | b5ssn@kube-2:Running n65k8@kube-1:Running ttzsv@kube-3:Running
00:46:08 web= 000 2.005414 | kube-1=Ready kube-2=Ready kube-3=Ready  | b5ssn@kube-2:Running n65k8@kube-1:Running ttzsv@kube-3:Running
...
00:46:52 web= 000 2.005604 | kube-1=Ready kube-2=Ready kube-3=Ready  | b5ssn@kube-2:Running n65k8@kube-1:Running ttzsv@kube-3:Running
00:46:56 web=whoami-66698d6646-b5ssn 200 0.003107 | kube-1=Ready kube-2=Ready kube-3=NotReady  | b5ssn@kube-2:Running n65k8@kube-1:Running ttzsv@kube-3:Running
...
00:51:55 web=whoami-66698d6646-b5ssn 200 0.002823 | kube-1=Ready kube-2=Ready kube-3=NotReady  | b5ssn@kube-2:Running fnfgz@kube-1:Running n65k8@kube-1:Running ttzsv@kube-3:Terminating
...
```

| time (ctl-0) | +s | what |
|---|---|---|
| 00:46:07 | 0 | last clean line, stop |
| 00:46:08 | +1 | first `000` (2 s timeout) |
| 00:46:52 | +45 | last `000` |
| 00:46:56 | +49 | kube-3 `NotReady`, clean from here |
| 00:51:55 | +348 | replacement fnfgz `Running` on kube-1, ttzsv `Terminating` |

> **Finding:** 11 of 19 samples failed in the window, then all 200. Same as rounds 1-3: node-monitor grace about 40-50 s, then the 300 s toleration. k3s keeps the upstream timers, the distro doesn't change failover. failover_s = 348. [outputs/59](outputs/59-failover-r5-kube-3.log).

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm start 183
```

> **Finding:** kube-3 started at 00:54:45 and was Ready within 60 s (a k3s server rejoins etcd on its own). ttzsv gone. whoami: kube-1 2, kube-2 1, kube-3 0.

### Drain kube-2

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl drain kube-2 --ignore-daemonsets --delete-emptydir-data
node/kube-2 cordoned
evicting pod demo/whoami-66698d6646-b5ssn
...
node/kube-2 drained
tim@ctl-0:~$ kubectl uncordon kube-2
node/kube-2 uncordoned
```

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/60-drain-r5.log
...
00:56:07 web=whoami-66698d6646-b5ssn 200 0.002983 | kube-1=Ready kube-2=Ready kube-3=Ready  | b5ssn@kube-2:Running fnfgz@kube-1:Running n65k8@kube-1:Running
00:56:08 web=whoami-66698d6646-n65k8 200 0.003190 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | b5ssn@kube-2:Terminating fnfgz@kube-1:Running n65k8@kube-1:Running pmcr9@<none>:Pending
00:56:09 web=whoami-66698d6646-fnfgz 200 0.002218 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | fnfgz@kube-1:Running n65k8@kube-1:Running pmcr9@kube-3:ContainerCreating
00:56:11 web=whoami-66698d6646-pmcr9 200 0.003056 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | fnfgz@kube-1:Running n65k8@kube-1:Running pmcr9@kube-3:Running
...
```

> **Finding:** 00:56:08 to 00:56:14, 6 s. Evicted 1 whoami, 2 Traefik (doubled up after the failover, as every round) and coredns. No DaemonSets to ignore (flannel and the policy controller live in the k3s process), no warning line. 0 lost requests (31 samples, all 200). kube-2 held no VIP. [outputs/60](outputs/60-drain-r5.log).

> **Finding:** 0 lost vs 1-2 in rounds 1-3 is timing luck, not a k3s feature. The termination race is still there. PDB plus preStop stays the fix.

### Round 5 summary (k3s v1.37.3+k3s1, flannel + embedded kube-router policies, kube-vip)

| | round 1 kubeadm+flannel | round 2 Calico | round 3 Cilium | **round 5 k3s** |
|---|---|---|---|---|
| RAM used (sum MB) | 4026 | 5298 | 4888 | **3478** |
| NetworkPolicy | no | yes (drop) | yes (drop) | **yes (reject)** |
| setup | – | 32 min | ~5 min | **~4.5 min** |
| failover (new pod) | ~345 s | 353 s | 345 s | 348 s |
| drain | 7 s / 1 lost | 10 s / 2 lost | 9 s / 1 lost | 6 s / 0 lost |
| roadblocks | – | 4, 5 | 5 | 6 (installer label) |

- lightest, enforces policies, fewest parts (control plane, kubelet, flannel, policy controller and containerd in one service). No CSRs, no taints, local-path and metrics bundled
- costs: k3s-selinux for EL10 only in Rancher's testing channel (own key), the installer skips the relabel when the RPM is skipped (roadblock 6), containerd version is whatever k3s bundles (2.3.7)
- failover and drain behave the same: upstream timers, distro and CNI don't matter

> **Decision:** the trimmed-Cilium run is dropped. The trim levers (Hubble, Envoy into the agent, 1 operator) add up to about 150 MB. Cilium would land near 4.7 GB, still about 1.2 GB over k3s, so it can't change the verdict. k3s + Cilium is dropped too (two update paths, about +400 MB estimated).

## Round 6: upgrade (k3s)

### Pick the upgrade path

Releases checked on the GitHub API: stable v1.37.3+k3s1 and v1.36.7+k3s1 (both 2026-12-02), v1.37.4 and v1.36.8 only as rc3.

> **Decision:** v1.36.7+k3s1 to v1.37.3+k3s1. Newest stable 1.36 to the version tested in round 5: a minor upgrade like a yearly production one, close to the CKA task. Not the 1.37.4 rc, not waiting for 1.37.4. By hand, one node at a time (drain, installer with the new version, relabel, uncordon). No system-upgrade-controller in this round.

### Read the installer source

The installer is pinned this time: `configs/round6/k3s-install.sh`, the copy from tag v1.37.3+k3s1.

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ sha256sum configs/round6/k3s-install.sh
ed01f89f...  configs/round6/k3s-install.sh
tim@kube-1:~$ sha256sum /tmp/k3s-install.sh
c2a2643d...  /tmp/k3s-install.sh
```

> **Finding:** the round 5 installer differs from the tag copy. `get.k3s.io` serves install.sh from k3s's main branch, not from the release tag. The binary was pinned with INSTALL_K3S_VERSION either way. For production: pin the installer too (download from the tag, keep the hash).

> **Finding:** roadblock 6 is confirmed in the source. `setup_selinux()` returns right after "Skipping installation of SELinux RPM" when `INSTALL_K3S_SKIP_SELINUX_RPM=true`, and the `chcon -t container_runtime_exec_t ${BIN_DIR}/k3s` comes after that return. So skip-RPM means no label, on every install and every upgrade (an upgrade swaps the binary the same way). Upgrade steps: installer with `INSTALL_K3S_SKIP_START=true`, restorecon, restart.

> **Finding:** in the same function, Alma 10 (`VERSION_ID=10.3`) falls into the `else` branch and would get the el9 RPM from the stable channel. Another reason to skip the installer's RPM step on EL10.

> **Finding:** `k3s-uninstall.sh` runs `dnf remove -y k3s-selinux`. So the teardown reinstalls it with the same signature check: `configs/round6/teardown.sh`.

> **Finding:** k3s-selinux release status on GitHub: 1.7 only as `testing` (5 builds, 2026-06 to 2026-10-28), every 1.7 build ships el9 and el10 from the same source. Last stable: 1.6 (el9 only, 2024-09). Stables come every 1-2 years, so a stable el10 has no date.

### Tear down the round 5 cluster

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h sudo bash /tmp/teardown.sh
end
kube-1 uninstall rc=0 selinux=package k3s-selinux is not installed
kube-1 k3s-selinux-1.7-5.el10... leftovers: 5
...
```

> **Finding:** uninstall rc=0 on all three. k3s-selinux was gone after the uninstall (confirms the source reading) and is back as 1.7-5.el10, then reboot. The `leftovers: 5` count was a bug in the check: `ls` on several paths prints a header line per existing directory, so empty parent dirs counted.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ sudo ls /etc/rancher /var/lib/rancher
/etc/rancher:
node

/var/lib/rancher:
k3s
tim@kube-1:~$ ls /usr/local/bin/k3s* 2>/dev/null | wc -l
0
```

> **Finding:** `/etc/rancher/node` is k3s's node password file, the uninstaller keeps it. Harmless for a fresh cluster. When one node is rebuilt into a running cluster, the old password would clash: `kubectl -n kube-system delete secret <node>.node-password.k3s` on the cluster side.

### OS question before round 7

Alma 10 was picked over Rocky 9 because the older nodes are x86-64-v2 and Rocky/RHEL 10 need v3. Rocky 9 active support ends 2027-05-31 (security to 2032), Alma 10 has a v2 build for its whole life.

> **Finding:** new input with k3s in the lead. Rocky 9 gets the stable k3s-selinux 1.6 (el9), Alma 10 only the testing 1.7. Against Rocky 9: Rocky 10 never runs on v2, so the next move from Rocky 9 is to Alma 10 or Debian anyway, before 2032. The round 7 choice is Alma 10 (testing policy) vs Rocky 9 (stable policy, dead end) vs Debian 13 (AppArmor, no policy RPM).

> **Decision:** post-quantum SSH is a requirement. Rocky 9's OpenSSH had no PQ kex in Part 1, Alma 10's has it (the warning is gone). That leaves Alma 10 vs Debian 13 for round 7.

### Install v1.36.7+k3s1

`configs/round6/k3s-node.sh <version> first|join` does the same steps as k3s-join.sh and also covers kube-1.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh kube-1 sudo bash /tmp/k3s-node.sh v1.36.7+k3s1 first
kube-1 ip=10.10.0.11 v1.36.7+k3s1 start rc=0 00:05:17 label=container_runtime_exec_t
tim@ctl-0:~$ for h in kube-2 kube-3
    ssh kube-1 sudo cat /var/lib/rancher/k3s/server/token | ssh $h sudo bash /tmp/k3s-node.sh v1.36.7+k3s1 join
end
kube-2 ip=10.10.0.12 v1.36.7+k3s1 start rc=0 00:06:18 label=container_runtime_exec_t
kube-3 ip=10.10.0.13 v1.36.7+k3s1 start rc=0 00:06:50 label=container_runtime_exec_t
tim@ctl-0:~$ kubectl get nodes
NAME     STATUS   ROLES                AGE   VERSION
kube-1   Ready    control-plane,etcd   ...   v1.36.7+k3s1
kube-2   Ready    control-plane,etcd   ...   v1.36.7+k3s1
kube-3   Ready    control-plane,etcd   ...   v1.36.7+k3s1
```

> **Finding:** times are node time (UTC), the check on ctl-0 ran at 01:07:21. Relabel before start works without a failed start this time. The kubeconfig was fetched again (new cluster CA).

### Traefik and whoami on 1.36.7

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for i in (seq 6); curl -s -o /dev/null -w '%{http_code} ' http://10.10.0.20/; end
503 503 503 503 503 503
tim@ctl-0:~$ sleep 10; for i in (seq 6); curl -s -o /dev/null -w '%{http_code} ' http://10.10.0.20/; end
200 200 200 200 200 200
```

> **Finding:** the 503s came right after the rollout. Traefik answered but had no route yet: it loads the Ingress and endpoints a few seconds after they exist (round 5 had a `sleep 15` before the curls). Then the endpointslice had 3 addresses and the ingress address 10.10.0.20. Timing, not a fault. Scripts should wait for a 200, not for the rollout.

### Upgrade to v1.37.3+k3s1, one node at a time

`configs/round6/k3s-upgrade.sh` runs the installer with the new version and SKIP_START, relabels, restarts, and prints old to new plus the label. Order kube-3, kube-2, kube-1: the node with the VIPs and leases goes last, so they move only once. 30 s pause between nodes, a watcher curls whoami the whole time.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-3 kube-2 kube-1
    echo "== $h drain "(date +%T)
    kubectl drain $h --ignore-daemonsets --delete-emptydir-data >/dev/null
    ssh $h sudo bash /tmp/k3s-upgrade.sh v1.37.3+k3s1
    kubectl wait --for=condition=Ready node/$h
    kubectl uncordon $h
    echo "== $h done "(date +%T)
    sleep 30
end
== kube-3 drain 01:11:39
kube-3 v1.36.7+k3s1 -> v1.37.3+k3s1 restart rc=0 00:12:01 label=container_runtime_exec_t
node/kube-3 condition met
node/kube-3 uncordoned
== kube-3 done 01:12:06
== kube-2 drain 01:12:37
kube-2 v1.36.7+k3s1 -> v1.37.3+k3s1 restart rc=0 00:13:00 label=container_runtime_exec_t
node/kube-2 condition met
node/kube-2 uncordoned
== kube-2 done 01:13:06
== kube-1 drain 01:13:36
kube-1 v1.36.7+k3s1 -> v1.37.3+k3s1 restart rc=0 00:13:58 label=container_runtime_exec_t
node/kube-1 condition met
node/kube-1 uncordoned
== kube-1 done 01:14:04
```

| node | drain (ctl-0) | restart rc=0 (node, UTC) | Ready + uncordoned | per node |
|---|---|---|---|---|
| kube-3 | 01:11:39 | 00:12:01 | 01:12:06 | 27 s |
| kube-2 | 01:12:37 | 00:13:00 | 01:13:06 | 29 s |
| kube-1 (VIPs, leases) | 01:13:36 | 00:13:58 | 01:14:04 | 28 s |

> **Finding:** whole cluster in 2 min 25 s including the pauses. SKIP_START plus restorecon works for upgrades too. No node was ever NotReady in the watcher. [outputs/61](outputs/61-upgrade-r6.txt).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ grep ' 000' outputs/62-upgrade-r6-watch.log
01:11:41 web= 000 2.005902 | kube-1=Ready kube-2=Ready kube-3=Ready,SchedulingDisabled  | bb5pl@kube-1:Running h7755@kube-2:Running qb5kl@kube-2:Running
01:12:38 web= 000 2.005338 | kube-1=Ready kube-2=Ready,SchedulingDisabled kube-3=Ready  | bb5pl@kube-1:Running cwpxf@kube-3:Running gm6cb@kube-3:Running
```

> **Finding:** 176 samples, 2 lost, both 2 s after a drain started: the termination race, same as the drain test. 0 lost while kube-1 restarted with both VIPs (kube-vip moved them inside the 1-2 s sample gap, or the restart was quicker than the lease). Max latency otherwise 11 ms. [outputs/62](outputs/62-upgrade-r6-watch.log).

> **Finding:** a k3s upgrade is one binary per node: control plane, kubelet, flannel, containerd and the CoreDNS/local-path/metrics manifests together. kubeadm needs `upgrade plan/apply` on the first node, `upgrade node` on the rest, plus the kubelet/kubectl packages and the CNI chart separately.

### Round 6 summary

- by hand, 3 commands per node (drain, script, uncordon), about 28 s per node, 2.5 min for the cluster, 2 requests lost to the drain race (PDB plus preStop fix them), nothing lost to the VIP move
- the one k3s-on-EL10 cost shows up again: every upgrade needs the relabel, so the upgrade must go through the script (or a system-upgrade-controller Plan that does the same), never the plain `curl | sh`
- results: round 6 is the upgrade, no RAM row

## Round 7: k3s on Debian 13

### Plan the Debian round

> **Decision:** run round 7 now. Replace VMs 181-183 with Debian 13 clones from template 9002 (same IDs, names, IPs; Alma gets rebuilt from 9003 and the staged scripts if it wins). Firewall: plain nftables (Debian's own way, not firewalld). Base config the same as Alma (banner plus vm_base sysctl), so only the OS and the firewall tool differ.

> **Note:** two things change at once (OS, and firewalld to nftables). firewalld's own RAM (a python daemon, about 40-50 MB on Alma, to be measured) has to be named when the numbers are compared.

Staged:

- `node-files-debian/`: a copy of node-files with apt instead of dnf/EPEL (fastfetch is in Debian main), no restorecon, the banner shows AppArmor (`aa-enabled`) instead of SELinux, apparmor-utils added
- `configs/round7/nftables.conf`: `table inet host`, input policy drop with the same openings as the Alma zones (kube: 22, 6443, 2379-2380, 10250, 10257, 10259, 8472/udp from 10.10.0.0/24; trusted: 10.42/16 and 10.43/16; public: 22 and 6443). Forward policy drop except established and to/from pods (LB traffic after kube-proxy's DNAT is forward, not input)

### Rebuild the VMs from the Debian template

Template 9002 `debian13-tmpl`: cpu x86-64-v2-AES, virtio-scsi-single, scsi0 3G (discard, iothread, ssd), 2048 MB, agent on, ciupgrade 0. Same settings as the Alma clones.

<sub>bash · pve-3</sub>
```console
root@pve-3:~# qm stop 181
root@pve-3:~# qm destroy 181 --purge
...
root@pve-3:~# qm clone 9002 181 --name kube-1
...
root@pve-3:~# qm set 181 --memory 4096 --balloon 0 --net0 virtio,bridge=k8s \
    --ipconfig0 ip=10.10.0.11/24 --nameserver .1 --ciuser <user>
update VM 181: -balloon 0 -ciuser <user> -ipconfig0 ip=10.10.0.11/24 -memory 4096 -nameserver .1 -net0 virtio,bridge=k8s
root@pve-3:~# qm resize 181 scsi0 30G
root@pve-3:~# qm start 181
```

> **Finding:** same for 182 and 183, from 01:18 to 01:20 (ctl-0), about 90 s including a 60 s wait. The Alma VMs and their k3s 1.37.3 cluster are gone.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh-keygen -R $h >/dev/null
    ssh -o StrictHostKeyChecking=accept-new $h '. /etc/os-release; echo $PRETTY_NAME; uname -r'
end
Debian GNU/Linux 13 (trixie)
6.12.118+deb13-cloud-amd64
Debian GNU/Linux 13 (trixie)
6.12.118+deb13-cloud-amd64
Debian GNU/Linux 13 (trixie)
6.12.118+deb13-cloud-amd64
```

> **Finding:** Debian's cloud kernel flavour has fewer drivers, so watch for missing modules (overlay, br_netfilter, vxlan). Root is 30G (cloud-init grew it). No post-quantum ssh warning (OpenSSH 10).

### Upgrade and measure the bare OS

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h 'sudo apt-get update && sudo apt-get -y full-upgrade && sudo reboot'
end
...
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h 'uname -r; cat /sys/module/apparmor/parameters/enabled'
end
6.12.121+deb13-cloud-amd64
Y
6.12.121+deb13-cloud-amd64
Y
6.12.121+deb13-cloud-amd64
Y
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    echo $h (ssh $h free -m | awk '/^Mem/ {print $3}')
end
kube-1 280
kube-2 281
kube-3 278
```

> **Finding:** 839 MB used for three nodes (avail about 3641 per node). Alma 10 after the same step: 391/388/419 = 1198. Debian is −359 MB (−30 %) bare, before any base config.

<sub>bash · kube-1</sub>
```console
tim@kube-1:~$ for m in overlay br_netfilter vxlan; do modprobe -n $m 2>/dev/null || echo -n "NO-$m "; done; echo
NO-overlay NO-br_netfilter NO-vxlan
```

> **Finding:** a bug in the check, not the kernel. On Debian `/usr/sbin` isn't in a normal user's PATH, so `modprobe` wasn't found. overlay, br_netfilter, vxlan, nf_conntrack, ip_tables and xt_conntrack all ship in /lib/modules for this kernel. Unlike Alma (br_netfilter in kernel-modules-extra), nothing extra to install.

### Base config and nftables

`configs/round7/node-prep.sh` writes the same modules-load and 99-k8s sysctl files as on Alma, installs nftables, and checks the ruleset with `nft -c` before it goes live.

<sub>fish · ctl-0, bash · kube-1</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h 'sudo bash /tmp/node-files-debian/install.sh && sudo bash /tmp/node-prep.sh'
end
kube-1: done
kube-1: fwd=1 bridge-nf=1 nft=table inet host
kube-2: done
kube-2: fwd=1 bridge-nf=1 nft=table inet host
kube-3: done
kube-3: fwd=1 bridge-nf=1 nft=table inet host
tim@kube-1:~$ sudo nft list ruleset | grep 10.42
... 10.42.0.0/15 ...
```

> **Finding:** modprobe as root worked, which confirms the PATH reading. The ruleset passed `nft -c` and is live. nft merged the two adjacent prefixes `{ 10.42.0.0/16, 10.43.0.0/16 }` into `10.42.0.0/15` in the listing (anonymous sets get auto-merged). Same addresses.

### Install k3s on Debian

`configs/round7/config-kube-1.yaml` and `config-join.yaml` are round 5 minus `selinux: true` (AppArmor needs no switch). `configs/round7/k3s-node.sh` is the round 6 script minus the RPM skip and restorecon: on Debian the installer's setup_selinux returns early because /usr/share/selinux doesn't exist. Same version v1.37.3+k3s1 as round 5, so the RAM compares. kube-vip.yaml unchanged (its spc_t seLinuxOptions are ignored without SELinux).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh kube-1 sudo bash /tmp/k3s-node.sh v1.37.3+k3s1 first
kube-1 ip=10.10.0.11 v1.37.3+k3s1 install rc=0 00:26:49 active=active
tim@ctl-0:~$ for h in kube-2 kube-3
    ssh kube-1 sudo cat /var/lib/rancher/k3s/server/token | ssh $h sudo bash /tmp/k3s-node.sh v1.37.3+k3s1 join
end
kube-2 ip=10.10.0.12 v1.37.3+k3s1 install rc=0 00:27:50 active=active
kube-3 ip=10.10.0.13 v1.37.3+k3s1 install rc=0 00:28:07 active=active
tim@ctl-0:~$ kubectl get nodes -o wide
NAME     STATUS   ROLES                AGE   VERSION        INTERNAL-IP   EXTERNAL-IP   OS-IMAGE                       KERNEL-VERSION               CONTAINER-RUNTIME
kube-1   Ready    control-plane,etcd   ...   v1.37.3+k3s1   10.10.0.11    <none>        Debian GNU/Linux 13 (trixie)   6.12.121+deb13-cloud-amd64   containerd://2.3.7-k3s1
kube-2   Ready    control-plane,etcd   ...   v1.37.3+k3s1   10.10.0.12    <none>        Debian GNU/Linux 13 (trixie)   6.12.121+deb13-cloud-amd64   containerd://2.3.7-k3s1
kube-3   Ready    control-plane,etcd   ...   v1.37.3+k3s1   10.10.0.13    <none>        Debian GNU/Linux 13 (trixie)   6.12.121+deb13-cloud-amd64   containerd://2.3.7-k3s1
```

> **Finding:** no roadblock. The installer started k3s itself. No policy RPM, no label, no firewall change for k3s. Install with the piped token took about 2 min. From the first VM clone (01:18) to Ready (01:28) about 10 min, including upgrade, reboot and base config.

### Tests on Debian

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ kubectl get pods -o custom-columns=NAME:.metadata.name,STATUS:.status.phase,IP:.status.podIP,NODE:.spec.nodeName --no-headers
t-client Running 10.42.1.2 kube-2
t-kube-1 Running 10.42.0.6 kube-1
t-kube-3 Running 10.42.3.2 kube-3
t-pvc Running 10.42.1.5 kube-2
tim@ctl-0:~$ kubectl exec t-kube-1 -- ping -c 3 10.42.3.2
PING 10.42.3.2 (10.42.3.2): 56 data bytes
64 bytes from 10.42.3.2: seq=0 ttl=62 time=3.718 ms
64 bytes from 10.42.3.2: seq=1 ttl=62 time=0.625 ms
64 bytes from 10.42.3.2: seq=2 ttl=62 time=0.715 ms

--- 10.42.3.2 ping statistics ---
3 packets transmitted, 3 packets received, 0% packet loss
round-trip min/avg/max = 0.625/1.686/3.718 ms
tim@ctl-0:~$ kubectl exec t-kube-1 -- nslookup kubernetes.default | grep Address | tail -1
Address: 10.43.0.1
tim@ctl-0:~$ kubectl get pvc t-pvc --no-headers
t-pvc   Bound   pvc-4391eb4b-9e2a-40c9-a8e5-240c27790e5f   100Mi   RWO   local-path   <unset>   48s
tim@ctl-0:~$ kubectl logs t-pvc
hello
tim@ctl-0:~$ kubectl -n traefik get svc traefik --no-headers
traefik   LoadBalancer   10.43.107.236   10.10.0.20   80:32132/TCP,443:32588/TCP   46s
tim@ctl-0:~$ sleep 15; for i in (seq 6); curl -s -o /dev/null -w '%{http_code} ' http://10.10.0.20/; end
200 200 200 200 200 200
tim@ctl-0:~$ kubectl apply -f deny-all.yaml -f allow-traefik.yaml
networkpolicy.networking.k8s.io/deny-all created
networkpolicy.networking.k8s.io/allow-traefik created
tim@ctl-0:~$ kubectl exec t-client -- wget -qO- -T 3 http://whoami.demo.svc.cluster.local/
wget: can't connect to remote host (10.43.14.87): Connection refused
command terminated with exit code 1
tim@ctl-0:~$ curl -s -m5 http://10.10.0.20/ | grep Hostname
Hostname: whoami-66698d6646-wbb4c
```

> **Finding:** all pass, same as round 5 on Alma. The ping goes through flannel VXLAN and the nftables forward chain. No SELinux, so nothing to label for local-path. The `sleep 15` avoided the 503 window. `netpol_ok = yes`. [outputs/63](outputs/63-r7-tests.txt).

> **Finding:** the nftables ruleset needed no change for any test. Forward accept to/from 10.42/16 covers VXLAN, LB DNAT and pod to pod.

> **Decision:** round 7 only decides the k8s node OS, not "Debian everywhere". Other machines stay on EL and NixOS either way.

> **Note:** "Rocky 9 has no PQ kex" is too strong. Rocky 9.8+ ships OpenSSH 9.9, RHEL 9.7 added the `DEFAULT:PQ` crypto subpolicy and 9.8 mlkem768x25519 for OpenSSH under it (release notes, only seen as search snippets). The lab's Rocky 9 template (9001) was likely an older minor with the default policy. So PQC rules Rocky 9 out only with the default policy. The Alma vs Debian framing stays (Rocky 9's 2027 end of active support still counts).

### RAM on Debian

Cleanup at 01:30:46 (ctl-0), measured at 01:46:06, 15.3 min idle.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/64-ram-round7.txt
# round 7 RAM (k3s on Debian 13), 15 min idle after setup
01:46:06
kube-1 used_mb=1246 avail_mb=2676 kubepods_mb=100 kubepods_anon_mb=90 cp_mb=0
kube-2 used_mb=917 avail_mb=3004 kubepods_mb=52 kubepods_anon_mb=48 cp_mb=0
kube-3 used_mb=932 avail_mb=2989 kubepods_mb=54 kubepods_anon_mb=52 cp_mb=0
kube-1: k3s-server rss_mb=814 containerd rss_mb=211
kube-2: k3s-server rss_mb=612 containerd rss_mb=186
kube-3: k3s-server rss_mb=616 containerd rss_mb=184
```

| node | Debian used | Alma used (r5) | diff | Debian k3s rss | Alma k3s rss |
|---|---|---|---|---|---|
| kube-1 | 1246 | 1366 | −120 | 814 | 836 |
| kube-2 | 917 | 1081 | −164 | 612 | 583 |
| kube-3 | 932 | 1031 | −99 | 616 | 590 |
| sum | **3095** | 3478 | **−383 (−11 %)** | | |

> **Finding:** k3s itself costs the same on both (rss within ±30 MB). The saving is the base OS: bare OS was −359 MB, with k3s −383. So firewalld vs nftables adds at most a few tens of MB over 3 nodes, inside the noise. Per node about 130 MB, about 1.6 % of an 8 GB production node. [outputs/64](outputs/64-ram-round7.txt).

> **Decision:** failover and drain not repeated on Debian. Rounds 1-6 showed both are timer-bound (node-monitor grace plus the 300 s toleration) and independent of CNI, distro and k8s flavour. The OS can't move them.

### Round 7 summary (k3s on Debian 13 vs Alma 10)

| | Alma 10 v2 | Debian 13 |
|---|---|---|
| bare OS RAM (3 nodes) | 1198 | 839 (−30 %) |
| with k3s, idle (3 nodes) | 3478 | 3095 (−11 %, ~130 MB/node) |
| roadblocks | 6: testing-channel SELinux RPM, installer skips the label (every install + upgrade), uninstall removes the RPM; br_netfilter in kernel-modules-extra | none |
| MAC | SELinux enforcing, k3s-selinux 1.7 testing only (no stable el10, no date) | AppArmor, nothing to install |
| firewall | firewalld zones | plain nftables ruleset, worked first time |
| kernel | 6.12 (RH backports) | 6.12 cloud flavour |
| PQ ssh | yes | yes |
| support | ~2035, v2 build is a side track | ~2030 (LTS ~2030) |
| career fit | Red Hat path (RHCSA, SELinux, OpenShift-adjacent) | Debian ops |

- the numbers say Debian (less RAM, zero friction). Alma's extra cost is mostly the testing SELinux policy and the label step, both already scripted. EL stays in use elsewhere either way, so the node OS doesn't decide whether EL stays in the repo

### Is the SELinux issue an RKE2 thing?

No. k3s and RKE2 are both Rancher distros with separate policy packages. k3s-selinux (k3s-io/k3s-selinux) has EL10 only in testing. rke2-selinux (rancher/rke2-selinux) `v0.24.stable.1` (2026-10-28) ships el10, plus el8/el9 (GitHub API, 2026-12-13).

> **Finding:** RKE2 on Alma 10 would run on a stable policy with RKE2's own confined types. RKE2 runs the control plane as static pods like kubeadm, uses Canal (Calico + flannel) as the default CNI and has a CIS profile. RAM not measured, likely nearer kubeadm than k3s (a guess). That needs a new round.

## Round 8: RKE2 RAM (for the docs)

### Plan the RKE2 round

> **Decision:** measure RKE2's RAM, nothing else. OS Alma 10 v2 (VMs rebuilt from 9003, rke2-selinux stable), CNI Canal (RKE2's default, enforces policies). Otherwise the same as round 5: kube-vip, our Traefik, whoami, 15 min idle, same measurement.

Versions from the GitHub API: RKE2 v1.37.3+rke2r1 (2026-12-02, same k8s minor and patch as the k3s rounds), rke2-selinux 0.24-1.el10 stable (v0.24.stable.1). The installer is pinned as `configs/round8/rke2-install.sh` from tag v1.37.3+rke2r1.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ sha256sum configs/round8/rke2-install.sh
42983c86...  configs/round8/rke2-install.sh
```

> **Finding:** on EL the installer defaults to the RPM method (adds the rpm.rancher.io repos with gpgkey, installs rke2-server and rke2-selinux via dnf). It maps VERSION_ID 10.3 to `centos/10` correctly (unlike k3s's installer, which falls to el9). The tar method runs restorecon on the binaries when rke2-selinux is present. So roadblock 6 shouldn't come back.

> **Decision:** use the upstream way (RPM method). Tar plus the GitHub RPM only if rpm.rancher.io has no centos/10 tree.

### What the k3s-selinux tracker says about EL10

Checked on the GitHub API, 2026-12-13.

> **Finding:** #78 "Packages for el10" is open since 2025-11-12. The opener: "From my tests, the el9 package does work for el10, but it would still be nice to have a package built for el10". A comment from 2026-09-30 asks when stable comes, no maintainer answer. A comment from 2026-11-12: `k3s-selinux-1.7-5.el10` (testing) installs and runs cleanly on RHEL 10.2 enforcing with k3s v1.37.2 (node Ready, system pods Running). PR #88 (merged 2026-07-07) "Set a better version for centos 10 rpms" adjusted versioning because the el10 policy was built newer than some el10 minors ship. Other open issues aren't el10-specific (#36 container-selinux > 2.188, #49 RPM versioning, #64 Cilium, #72 snapshot contexts).

> **Finding:** two user reports say both the el9 stable and the el10 testing RPM work on EL10, which matches rounds 5-6. No stable date from Rancher. The risk stays "unsupported but works in practice".

> **Decision:** production = k3s on Alma 10 v2 with the testing k3s-selinux. Later, on v3 hardware: kubeadm + Cilium on Rocky 10 as the learning path. Round 8 and the study docs come first.

### Rebuild on Alma 10

VMs 181-183 rebuilt from 9003, then `dnf upgrade` and reboot (done at 02:02:55 ctl-0).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h 'sudo dnf -y upgrade && sudo reboot'
end
...
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    echo $h (ssh $h getenforce) (ssh $h free -m | awk '/^Mem/ {print $3}')
end
kube-1 Enforcing 393
kube-2 Enforcing 372
kube-3 Enforcing 399
```

> **Finding:** the upgrade brought kernel 264.25.1, glibc, openssl 3.5.10 and the rest, the same set as Part 2. AlmaLinux 10.3. Part 2 had 391/388/419 MB used.

### Stage the RKE2 configs

- `configs/round8/node-prep.sh`: node-files, kernel-modules-extra, modules and sysctl, NetworkManager `rke2-canal.conf` from RKE2's known issues, nm-cloud-setup off if present, firewalld zones with RKE2's ports (plus 9345 supervisor, 2381 etcd metrics, 8472/udp Canal VXLAN)
- `config-kube-1.yaml` / `config-join.yaml`: `selinux: true`, `ingress-controller: none` (our Traefik like every round). Joins use :9345, not 6443
- `kube-vip.yaml` with the rke2 paths
- `rke2-node.sh`: RPM method, enables rke2-server, prints the rpm versions and the label

> **Finding:** from the RKE2 docs: v1.36+ deploys Traefik by default, `ingress-controller: none` turns it off. The disable list is coredns, metrics-server, snapshot controller/crd/webhook, security-responder and gateway-api-crd. All kept as shipped.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3
    ssh $h sudo bash /tmp/node-prep.sh
end
...
kube-1: prep done, zones: kube public trusted
...
kube-2: prep done, zones: kube public trusted
...
kube-3: prep done, zones: kube public trusted
```

> **Finding:** done by 02:08:07 (ctl-0). EPEL (altarch) and fastfetch, firewalld 2.4.3, nftables and iptables-nft, kernel-modules-extra 264.25.1. New vs Part 2: `selinux-policy-extra` and `selinux-policy-targeted-extra` 42.1.27 came in with the EPEL step (EL10.3 split some policy modules out). No nm-cloud-setup on the cloud image, nothing disabled.

### Install RKE2 v1.37.3+rke2r1 via the RPM method

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh kube-1 sudo bash /tmp/rke2-node.sh v1.37.3+rke2r1 first
kube-1 ip=10.10.0.11 v1.37.3+rke2r1 start rc=0 01:10:06 rke2-server-1.37.3~rke2r1-0.el10... rke2-selinux-0.24-1.el10... label=container_runtime_exec_t
tim@ctl-0:~$ for h in kube-2 kube-3
    ssh kube-1 sudo cat /var/lib/rancher/rke2/server/token | ssh $h sudo bash /tmp/rke2-node.sh v1.37.3+rke2r1 join
end
kube-2 ip=10.10.0.12 v1.37.3+rke2r1 start rc=0 01:12:10 rke2-server-1.37.3~rke2r1-0.el10... rke2-selinux-0.24-1.el10... label=container_runtime_exec_t
kube-3 ip=10.10.0.13 v1.37.3+rke2r1 start rc=0 01:13:47 rke2-server-1.37.3~rke2r1-0.el10... rke2-selinux-0.24-1.el10... label=container_runtime_exec_t
tim@ctl-0:~$ kubectl get nodes -o custom-columns=NAME:.metadata.name,STATUS:.status.conditions[-1].type,VERSION:.status.nodeInfo.kubeletVersion,RUNTIME:.status.nodeInfo.containerRuntimeVersion
NAME     STATUS   VERSION          RUNTIME
kube-1   Ready    v1.37.3+rke2r1   containerd://2.3.7-k3s1
kube-2   Ready    v1.37.3+rke2r1   containerd://2.3.7-k3s1
kube-3   Ready    v1.37.3+rke2r1   containerd://2.3.7-k3s1
```

> **Finding:** times are node time (UTC), about 2 min per node (dnf plus image pulls), the check on ctl-0 ran at 02:14:48. The packages come from Rancher's stable repo (the centos/10 tree exists), and the RPM labels `/usr/bin/rke2` itself. No roadblock: no manual RPM, no signature work, no relabel, SELinux enforcing. containerd is the same build as k3s.

> **Finding:** what runs: the control plane as static pods per node (etcd, kube-apiserver, kube-controller-manager, kube-scheduler, cloud-controller-manager, kube-proxy = 6 × 3), kube-vip ×3, the rke2-canal DaemonSet ×3, CoreDNS ×2 plus autoscaler, metrics-server, snapshot-controller. Helm installs for canal, coredns, gateway-api-crd, metrics-server, runtimeclasses, security-responder and snapshot-controller (+crd) completed.

### RAM with RKE2

Traefik and whoami installed (output not captured), measured at 02:31:41 (ctl-0) after 15 min idle.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/65-ram-round8.txt
# round 8 RAM (RKE2 on Alma 10, Canal), 15 min idle after setup
02:31:41
kube-1 used_mb=1990 avail_mb=1919 kubepods_mb=1399 kubepods_anon_mb=960 cp_mb=929
kube-2 used_mb=1589 avail_mb=2320 kubepods_mb=920 kubepods_anon_mb=621 cp_mb=632
kube-3 used_mb=1571 avail_mb=2338 kubepods_mb=862 kubepods_anon_mb=634 cp_mb=640
kube-1: rke2 rss_mb=108 containerd rss_mb=92 kubelet rss_mb=113
kube-2: rke2 rss_mb=116 containerd rss_mb=86 kubelet rss_mb=109
kube-3: rke2 rss_mb=88 containerd rss_mb=87 kubelet rss_mb=107
```

| node | used | avail | kubepods | cp_mb (static pods) | rke2 / containerd / kubelet rss |
|---|---|---|---|---|---|
| kube-1 | 1990 | 1919 | 1399 | 929 | 108 / 92 / 113 |
| kube-2 | 1589 | 2320 | 920 | 632 | 116 / 86 / 109 |
| kube-3 | 1571 | 2338 | 862 | 640 | 88 / 87 / 107 |
| sum | **5150** | | | **2201** | |

> **Finding:** vs k3s on Alma (round 5) 3478: +1672 MB (+48 %). vs kubeadm + flannel 4026: +1124. vs Calico 5298: −148. vs Cilium 4888: +262. RKE2 lands next to kubeadm + Calico, as expected: the same upstream control plane as pods (cp_mb 2201 vs Calico round 2's 2139) plus Canal (Calico's policy engine on flannel). The estimate before the run was +1.5-2.5 GB, measured +1.7 GB. kube-1 is 400 MB above the others (the first server: more control plane load, the VIP, leader leases). [outputs/65](outputs/65-ram-round8.txt).

### Round 8 summary (RKE2 RAM only)

- RKE2 on Alma 10 = 5150 MB for 3 nodes, +48 % over k3s. On 8 GB production nodes about 1.7 GB per node, vs about 1.2 GB for k3s
- what it gets you: stable rke2-selinux for el10 from Rancher's repo via dnf (no roadblock at all), the control plane as separate static pods (CKA-shaped), a CIS profile, Canal policies
- result: it confirms the paper call. RKE2 solves the SELinux packaging cleanly but costs about what kubeadm + Calico costs, so it lands in the same "too heavy for these nodes" bucket. k3s on Alma 10 with the testing policy stays the production pick

## Step 1: fresh k3s nodes (production path)

### Plan step 1

Round 8 ended the comparison. The production pick is k3s on Alma 10 v2 with the testing k3s-selinux. Steps 1-4 build that stack fresh and run it with a copy of the real services, so the long-run RAM data comes from the real thing and not from the RKE2 lab.

> **Decision:** step 1 = a fresh k3s cluster on kube-1..3, the round 5 setup as the production path. Node firewall = firewalld zones as in round 5. Installer = a copy from the release tag plus sha256 (the round 6 way). sudo gets a sudoers drop-in with `/usr/local/bin` in `secure_path`, checked with `visudo -c` before it goes live.

> **Decision:** step 2 Postgres = 3 Patroni VMs (Postgres, Patroni and an etcd member on each, VIP via vip-manager, pgBackRest). Lab on pve-3 first. RAM is checked in step 4. Fallback: Patroni inside k3s with Kubernetes as the DCS.

> **Decision:** the added services get installed too (step 3). Everything that runs outside the cluster (pgAdmin, Databasus, Headlamp, the Grafana and Prometheus side) goes on the sandbox VM 199 for the lab.

### Rebuild the VMs from the Alma 10 v2 template

VMs 181-183 destroyed (the RKE2 lab is gone) and cloned again from template 9003: 4096 MB, balloon 4096, bridge k8s, 30G disk.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pve-3 'for i in 1 2 3; do id=$((180+i)); qm stop $id; qm destroy $id --purge && qm clone 9003 $id --name kube-$i && qm set $id --memory 4096 --balloon 4096 --net0 virtio,bridge=k8s,firewall=0 --ipconfig0 ip=10.10.0.1$i/24,gw=10.10.0.1 --nameserver <redacted> && qm disk resize $id scsi0 30G && qm start $id; done; qm list | grep kube'
purging VM 181 from related configurations..
creating a clone of VM 9003 with ID 181
create full clone of drive ide2 (vmdata:vm-9003-cloudinit)
allocated target volume 'vmdata:vm-181-cloudinit'
create linked clone of drive scsi0 (vmdata:base-9003-disk-0)
update VM 181: -balloon 4096 -ipconfig0 ip=10.10.0.11/24,gw=10.10.0.1 -memory 4096 -nameserver <redacted> -net0 virtio,bridge=k8s,firewall=0
generating cloud-init ISO
...
       181 kube-1               running    4096              30.00 1034376
       182 kube-2               running    4096              30.00 1034649
       183 kube-3               running    4096              30.00 1034926
(27.994s, 21:07:29)
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3; ssh-keygen -R $h; ssh-keygen -R 10.10.0.1(string sub -s -1 $h); ssh -o StrictHostKeyChecking=accept-new $h 'hostname; cat /etc/redhat-release'; end
...
Warning: Permanently added '10.10.0.11' (ED25519) to the list of known hosts.
kube-1
AlmaLinux release 10.3 (Mauve Lion)
...
Warning: Permanently added '10.10.0.12' (ED25519) to the list of known hosts.
kube-2
AlmaLinux release 10.3 (Mauve Lion)
...
Warning: Permanently added '10.10.0.13' (ED25519) to the list of known hosts.
kube-3
AlmaLinux release 10.3 (Mauve Lion)
```

> **Finding:** about 28 s for all three clones. The old host keys are removed by IP and the new ones taken with `accept-new`. All three run AlmaLinux 10.3. Full capture: [outputs/66](outputs/66-step1-rebuild.txt).

### Upgrade and reboot

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in kube-1 kube-2 kube-3; ssh $h 'sudo dnf -y -q upgrade && sudo systemctl reboot'; end
(same on all three)
Upgraded:
  glib2-2.80.4-22.el10_3.24.x86_64_v2
  glibc-2.39-147.el10_3.2.alma.1.x86_64_v2
...
  openssl-libs-1:3.5.10-1.el10_3.alma.1.x86_64_v2
Installed:
  kernel-6.12.0-264.25.1.el10_3.x86_64_v2
  kernel-core-6.12.0-264.25.1.el10_3.x86_64_v2
  kernel-modules-6.12.0-264.25.1.el10_3.x86_64_v2
  kernel-modules-core-6.12.0-264.25.1.el10_3.x86_64_v2
Connection to 10.10.0.11 closed by remote host.
(223.156s, 21:13:05)
```

> **Finding:** 223 s for all three. Kernel 6.12.0-264.25.1, glibc 2.39-147, openssl 3.5.10. The same set as Part 2 and round 8.

### Node prep

`configs/step1/node-prep.sh` runs as root on each node:

- the base config from node-files, `kernel-modules-extra` for br_netfilter, the k8s modules and sysctls
- firewalld zones as in round 5: `kube` = the node subnet (ssh, 6443, 2379-2380, 10250, 10257, 10259, 8472/udp for flannel VXLAN), `trusted` = pod and service CIDRs, `public` = API only
- the sudoers drop-in `10-local-bin` with `/usr/local/bin` in `secure_path`, checked with `visudo -cqf` before install, so `sudo k3s` works (round 5 hit this)
- k3s-selinux 1.7-5.el10 from the testing channel, Rancher's testing key imported, the script stops if `rpm -K` isn't OK (the round 5 lesson)

Done on all three between the upgrade and the k3s install (21:13 to 21:17, ctl-0). The output wasn't captured.

### Install k3s v1.37.3+k3s1

The configs are the round 5 ones: `configs/step1/config-kube-1.yaml` (cluster-init, tls-san 10.10.0.10, `selinux: true`, Traefik and servicelb disabled), `config-join.yaml` and `kube-vip.yaml`. The installer is `configs/step1/k3s-install.sh`, a copy from the release tag with its sha256 checked (starts with ed01f89f). `configs/step1/k3s-node.sh` installs with `INSTALL_K3S_SKIP_START=true`, relabels the binary, then starts k3s. That is the roadblock 6 fix from round 5 built in.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh kube-1 'sudo bash /tmp/k3s-node.sh v1.37.3+k3s1 first'
kube-1 ip=10.10.0.11 v1.37.3+k3s1 start rc=0 20:17:49 label=container_runtime_exec_t
(16.783s, 21:17:49)
tim@ctl-0:~$ for h in kube-2 kube-3; ssh kube-1 'sudo cat /var/lib/rancher/k3s/server/node-token' | ssh $h 'sudo bash /tmp/k3s-node.sh v1.37.3+k3s1 join'; end
...
kube-2 ip=10.10.0.12 v1.37.3+k3s1 start rc=0 20:19:21 label=container_runtime_exec_t
...
kube-3 ip=10.10.0.13 v1.37.3+k3s1 start rc=0 20:19:56 label=container_runtime_exec_t
tim@ctl-0:~$ ssh kube-1 'sudo cat /etc/rancher/k3s/k3s.yaml' | sed 's/127.0.0.1/10.10.0.10/' > ~/.kube/kubelab.conf; chmod 600 ~/.kube/kubelab.conf; kubectl --kubeconfig ~/.kube/kubelab.conf get nodes -o wide
NAME     STATUS   ROLES                AGE     VERSION        INTERNAL-IP   EXTERNAL-IP   OS-IMAGE                      KERNEL-VERSION                             CONTAINER-RUNTIME
kube-1   Ready    control-plane,etcd   2m50s   v1.37.3+k3s1   10.10.0.11    <none>        AlmaLinux 10.3 (Mauve Lion)   6.12.0-264.25.1.el10_3.x86_64_v2 (amd64)   containerd://2.3.7-k3s1
kube-2   Ready    control-plane,etcd   77s     v1.37.3+k3s1   10.10.0.12    <none>        AlmaLinux 10.3 (Mauve Lion)   6.12.0-264.25.1.el10_3.x86_64_v2 (amd64)   containerd://2.3.7-k3s1
kube-3   Ready    control-plane,etcd   42s     v1.37.3+k3s1   10.10.0.13    <none>        AlmaLinux 10.3 (Mauve Lion)   6.12.0-264.25.1.el10_3.x86_64_v2 (amd64)   containerd://2.3.7-k3s1
(21:20:39)
```

> **Finding:** times in the script lines are node time (UTC). kube-1 took 16.8 s including the copy, the joins came about 35 s apart. The token goes from kube-1 through a pipe into the 0600 config only. The binary has `container_runtime_exec_t` on every node, so the relabel before start works. No roadblock this time. Full capture: [outputs/67](outputs/67-step1-k3s.txt). Config file reference: [k3s configuration](https://docs.k3s.io/installation/configuration), release: [v1.37.3+k3s1](https://github.com/k3s-io/k3s/releases/tag/v1.37.3%2Bk3s1).

### Ingress: Traefik and whoami

`configs/step1/ingress.sh` does it in one go: Traefik chart 43.2.0 with `configs/step1/traefik-values.yaml` (3 replicas, one per node, LB IP 10.10.0.20 from kube-vip), then `whoami.yaml`, then 6 requests through .20.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash /tmp/ingress.sh
Release "traefik" does not exist. Installing it now.
I1213 21:21:39.781793  247759 warnings.go:107] "Warning: x-kubernetes-list-type: set for items of type \"object\" is not supported by server-side apply or CEL validation rules"
NAME: traefik
...
STATUS: deployed
...
traefik with docker.io/traefik:v3.8.1 has been deployed successfully on traefik namespace!
namespace/demo created
deployment.apps/whoami created
service/whoami created
ingress.networking.k8s.io/whoami created
...
deployment "whoami" successfully rolled out
NAME                       READY   STATUS    RESTARTS   AGE   IP          NODE     NOMINATED NODE   READINESS GATES
traefik-85977b4f7d-2z25z   1/1     Running   0          27s   10.42.1.2   kube-2   <none>           <none>
traefik-85977b4f7d-6mq4b   1/1     Running   0          27s   10.42.0.6   kube-1   <none>           <none>
traefik-85977b4f7d-rmpmz   1/1     Running   0          27s   10.42.2.2   kube-3   <none>           <none>
NAME                      READY   STATUS    RESTARTS   AGE   IP          NODE     NOMINATED NODE   READINESS GATES
whoami-66698d6646-c2nkt   1/1     Running   0          4s    10.42.0.7   kube-1   <none>           <none>
whoami-66698d6646-qrvq5   1/1     Running   0          4s    10.42.1.3   kube-2   <none>           <none>
whoami-66698d6646-sjj76   1/1     Running   0          4s    10.42.2.3   kube-3   <none>           <none>
NAME      TYPE           CLUSTER-IP     EXTERNAL-IP   PORT(S)                      AGE
traefik   LoadBalancer   10.43.225.71   10.10.0.20    80:31451/TCP,443:30690/TCP   28s
6 requests to 10.10.0.20:
whoami-66698d6646-c2nkt
whoami-66698d6646-qrvq5
whoami-66698d6646-qrvq5
whoami-66698d6646-c2nkt
whoami-66698d6646-c2nkt
whoami-66698d6646-c2nkt
(33.991s, 21:22:12)
```

> **Finding:** 34 s for the whole script. Traefik v3.8.1 runs one pod per node, kube-vip gives the service 10.10.0.20, whoami runs one pod per node, and all 6 requests answer through .20. Full capture: [outputs/68](outputs/68-step1-ingress.txt).

### Step 1 summary

- 21:07 to 21:22 (ctl-0): 15 min from destroyed VMs to a working 3-node k3s with ingress
- k3s v1.37.3+k3s1, containerd 2.3.7-k3s1, kernel 264.25.1, SELinux enforcing, the testing k3s-selinux
- no new roadblock: the round 5 and 6 lessons (signature check, relabel before start, sudo path, pinned installer) are all in the scripts now

## Step 2: Patroni + pgBackRest on 3 VMs

### Plan the Patroni VMs

> **Decision:** 3 VMs on Alma 10 v2 from template 9003 (enterprises run Patroni on RHEL too). 2 vCPU, 1.5 GB, 20 GB each, VM IDs 184-186 as pg-1..3 at 10.10.0.14-16. Postgres 18 and Patroni from PGDG, etcd from PGDG if packaged, else a pinned binary plus sha256. VIP 10.10.0.30 via vip-manager. The pgBackRest repo goes on the sandbox VM 199.

> **Note:** in production Patroni may end up on the k3s VMs themselves, because of the RAM on 8 GB hosts. Open until step 4.

An older Patroni lab (db-1..3, VMs 195-197, Rocky 9) only got through setup. Its guide is reused for pg-1..3. PGDG has patroni and etcd RPMs for EL (checked 2026-12-11).

### Build pg-1..3

`configs/step2/vms.sh` clones the three VMs, sets SSH names and host keys, upgrades and reboots.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash /tmp/vms.sh
creating a clone of VM 9003 with ID 184
create full clone of drive ide2 (vmdata:vm-9003-cloudinit)
allocated target volume 'vmdata:vm-184-cloudinit'
create linked clone of drive scsi0 (vmdata:base-9003-disk-0)
update VM 184: -balloon 1536 -cores 2 -ipconfig0 ip=10.10.0.14/24,gw=10.10.0.1 -memory 1536 -nameserver <redacted> -net0 virtio,bridge=k8s,firewall=0
generating cloud-init ISO
(same for 185 → 10.10.0.15 and 186 → 10.10.0.16)
       184 pg-1                 running    1536              20.00 1047384
       185 pg-2                 running    1536              20.00 1047694
       186 pg-3                 running    1536              20.00 1047965
pg-1: AlmaLinux release 10.3 (Mauve Lion)
pg-2: AlmaLinux release 10.3 (Mauve Lion)
pg-3: AlmaLinux release 10.3 (Mauve Lion)
Connection to 10.10.0.14 closed by remote host.
Connection to 10.10.0.15 closed by remote host.
Connection to 10.10.0.16 closed by remote host.
upgrades done, vms rebooting
(114.791s, 21:29:58)
```

vms.sh missed the virtual watchdog. Patroni uses it for fencing: if Patroni stops feeding it, the VM gets reset ([Patroni watchdog docs](https://patroni.readthedocs.io/en/latest/watchdog.html)). It was added with `qm set` and `qm reboot`, together with the delete of the old db-1..3. That command started at 21:29:38, while vms.sh was still upgrading.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pve-3 'for id in 195 196 197; do qm destroy $id --purge; done; for id in 184 185 186; do qm set $id --watchdog model=i6300esb,action=reset && qm reboot $id; done; qm list | grep -E "db-|pg-"; qm config 184 | grep watchdog'
purging VM 195 from related configurations..
purging VM 196 from related configurations..
purging VM 197 from related configurations..
update VM 184: -watchdog model=i6300esb,action=reset
update VM 185: -watchdog model=i6300esb,action=reset
update VM 186: -watchdog model=i6300esb,action=reset
       184 pg-1                 running    1536              20.00 1049127
       185 pg-2                 running    1536              20.00 1049289
       186 pg-3                 stopped    1536              20.00 0
watchdog: model=i6300esb,action=reset
```

### An interrupted kernel upgrade

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pve-3 'qm start 186'; sleep 40; for h in pg-1 pg-2 pg-3; ssh $h 'echo "$(hostname) $(uname -r) kernels=$(rpm -q kernel | wc -l)"; sudo dnf -q check && echo "  rpmdb ok"; sudo dnf -q check-upgrade >/dev/null; echo "  pending updates rc=$? (0 = none, 100 = some)"'; end
VM 186 already running
pg-1 6.12.0-264.24.1.el10_3.x86_64_v2 kernels=2
  rpmdb ok
  pending updates rc=0 (0 = none, 100 = some)
pg-2 6.12.0-264.24.1.el10_3.x86_64_v2 kernels=1
  rpmdb ok
  pending updates rc=100 (0 = none, 100 = some)
pg-3 6.12.0-264.24.1.el10_3.x86_64_v2 kernels=1
  rpmdb ok
  pending updates rc=100 (0 = none, 100 = some)
```

> **Finding:** the `qm reboot` hit the VMs while dnf was running. On pg-2 and pg-3 dnf had not started yet (rpmdb ok, updates pending), so they were upgraded again. pg-1 had the new kernel installed, but no updates pending and still booted the old one.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pg-1 'sudo grubby --default-kernel; sudo grubby --info=ALL | grep -E "^kernel"; ls /boot | grep -E "initramfs|vmlinuz"'
/boot/vmlinuz-6.12.0-264.24.1.el10_3.x86_64_v2
kernel="/boot/vmlinuz-6.12.0-264.24.1.el10_3.x86_64_v2"
kernel="/boot/vmlinuz-6.12.0-264.25.1.el10_3.x86_64_v2"
initramfs-6.12.0-264.24.1.el10_3.x86_64_v2.img
vmlinuz-6.12.0-264.24.1.el10_3.x86_64_v2
vmlinuz-6.12.0-264.25.1.el10_3.x86_64_v2
```

> **Finding:** kernel 264.25.1 is on disk, but its posttrans step was cut off: no initramfs, and the grubby default is still 264.24.1.

> **Fix:** reinstall kernel-core. That runs kernel-install again (dracut plus the default boot entry).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pg-1 'sudo dnf -y -q reinstall kernel-core-6.12.0-264.25.1.el10_3 && ls /boot | grep initramfs && sudo grubby --default-kernel && sudo systemctl reboot'; sleep 50; ssh pg-1 'uname -r'
Reinstalled:
  kernel-core-6.12.0-264.25.1.el10_3.x86_64_v2
initramfs-6.12.0-264.24.1.el10_3.x86_64_v2.img
initramfs-6.12.0-264.25.1.el10_3.x86_64_v2.img
/boot/vmlinuz-6.12.0-264.25.1.el10_3.x86_64_v2
6.12.0-264.25.1.el10_3.x86_64_v2
```

> **Finding:** all three on 6.12.0-264.25.1 with no pending updates at 21:39. Lesson: never `qm reboot` a VM while dnf runs. After an interrupted upgrade, check `uname -r` and /boot. Full capture: [outputs/69](outputs/69-step2-vms.txt).

### Roadblock: PGDG for EL10 needs x86-64-v3

`configs/step2/pg-prep.sh` does the base config, hosts, firewalld, the watchdog device owner and the packages. It ends with a v2 check: every binary has to run on the v2 CPU. The first run on pg-1 took everything from PGDG.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pg-1 'sudo bash /tmp/pg-prep.sh'
...
Installed:
  pgdg-redhat-repo-42.0-71.rhel10PGDG.noarch
Importing GPG key 0x08B40D20:
 Userid     : "PostgreSQL RPM Repository <pgsql-pkg-yum@lists.postgresql.org>"
 Fingerprint: D4BF 08AE 67A0 B4C7 A1DB CCD2 40BC A2B4 08B4 0D20
...
Installed:
  etcd-3.7.4-1PGDG.rhel10.3.x86_64
  patroni-4.1.5-9PGDG.rhel10.3.noarch
  patroni-etcd-4.1.5-9PGDG.rhel10.3.noarch
  postgresql18-18.7-1PGDG.rhel10.3.x86_64
  postgresql18-contrib-18.7-1PGDG.rhel10.3.x86_64
  postgresql18-libs-18.7-1PGDG.rhel10.3.x86_64
  postgresql18-server-18.7-1PGDG.rhel10.3.x86_64
  python3-psycopg2-2.9.13-45PGDG.rhel10.3.x86_64
  ...
pg-1: postgresql18-server-18.7-1PGDG.rhel10.3.x86_64 patroni-4.1.5-9PGDG.rhel10.3.noarch etcd-3.7.4-1PGDG.rhel10.3.x86_64
pg-1: watchdog root:root, selinux Enforcing
pg-1: FAIL /usr/pgsql-18/bin/postgres rc=0 /usr/pgsql-18/bin/postgres: CPU ISA level is lower than required
pg-1: ok etcd Version: 3.7.4
Git SHA: 2e8a5c9
Go Version: go1.26.11
Go OS/Arch: linux/amd64
pg-1: FAIL initdb rc=0
pg-1: ok patroni
```

> **Finding:** PGDG's EL10 packages are built for x86-64-v3. The arch says plain `x86_64`, but glibc's loader checks the ISA level in the binary and refuses to start it: `CPU ISA level is lower than required`. So initdb fails. etcd 3.7.4 (Go) runs fine and patroni 4.1.5 (noarch) imports. The older Patroni lab on Rocky 9 avoided exactly this. AlmaLinux 10 ships a separate `x86_64_v2` architecture for older CPUs ([AlmaLinux 10.0 release notes](https://github.com/AlmaLinux/wiki/blob/master/docs/release-notes/10.0.md)), PGDG doesn't ([PGDG yum repo](https://yum.postgresql.org/)).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ ssh pg-1 'dnf -q list --available "postgresql*-server" 2>/dev/null; dnf -q repoquery --qf "%{name}-%{version} %{arch} %{repoid}" python3-psycopg2 2>/dev/null; rpm -q --qf "%{name} %{arch} %{vendor}\n" python3-psycopg2'
Available Packages
postgresql-server.x86_64_v2             16.16-1.el10_3                 appstream
postgresql14-server.x86_64              14.25-1PGDG.rhel10.3           pgdg14
postgresql15-server.x86_64              15.20-1PGDG.rhel10.3           pgdg15
postgresql16-server.x86_64              16.16-1PGDG.rhel10.3           pgdg16
postgresql17-server.x86_64              17.12-1PGDG.rhel10.3           pgdg17
postgresql18-server.x86_64_v2           18.7-1.el10_3                  appstream
postgresql19-server.x86_64              19.0-1PGDG.rhel10.3            pgdg19
python3-psycopg2-2.9.10 x86_64 pgdg-common
python3-psycopg2-2.9.11 x86_64 pgdg-common
python3-psycopg2-2.9.12 x86_64 pgdg-common
python3-psycopg2-2.9.13 x86_64 pgdg-common
python3-psycopg2-2.9.9 x86_64_v2 appstream
python3-psycopg2 x86_64 PostgreSQL Global Development Group
```

> **Finding:** Alma 10.3 v2 AppStream has `postgresql18-server` 18.7 and `python3-psycopg2` 2.9.9 as v2 builds. PGDG's psycopg2 2.9.13 is a v3 build like its Postgres. Full capture: [outputs/70](outputs/70-step2-pgdg-v3.txt).

> **Decision:** Postgres and psycopg2 from Alma. Only patroni (noarch) and etcd (Go) from PGDG. The pgdg14-19 repos off, `postgresql*` and `psycopg2` excluded on pgdg-common.

### Postgres from Alma, Patroni and etcd from PGDG

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in pg-1 pg-2 pg-3; ssh $h 'sudo bash /tmp/pg-prep.sh' | tail -8; end
pg-1: watchdog postgres:postgres, selinux Enforcing
pg-1: ok postgres (PostgreSQL) 18.7
pg-1: ok etcd Version: 3.7.4
Git SHA: 2e8a5c9
Go Version: go1.26.11
Go OS/Arch: linux/amd64
pg-1: ok initdb
pg-1: ok patroni patroni 4.1.5
pg-2: watchdog root:root, selinux Enforcing
pg-2: ok postgres (PostgreSQL) 18.7
pg-2: ok etcd Version: 3.7.4
...
pg-2: ok initdb
pg-2: ok patroni patroni 4.1.5
pg-3: watchdog root:root, selinux Enforcing
pg-3: ok postgres (PostgreSQL) 18.7
pg-3: ok etcd Version: 3.7.4
...
pg-3: ok initdb
pg-3: ok patroni patroni 4.1.5
(137.915s, 21:46:37)
```

> **Finding:** 138 s for all three. Postgres 18.7 (Alma v2), etcd 3.7.4, patroni 4.1.5, initdb ok, SELinux enforcing. The watchdog device on pg-2 and pg-3 is still root:root. udev applies the new owner rule async, and `ls` ran before it was done.

> **Fix:** `udevadm settle` after the trigger in pg-prep.sh.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ for h in pg-1 pg-2 pg-3; ssh $h 'sudo udevadm trigger --action=add; sudo udevadm settle; echo "$(hostname) $(ls -l /dev/watchdog | cut -d" " -f3,4) | $(rpm -q --qf "%{name} %{arch}  " postgresql18-server python3-psycopg2)"'; end
pg-1 postgres postgres | postgresql18-server x86_64_v2  python3-psycopg2 x86_64_v2
pg-2 postgres postgres | postgresql18-server x86_64_v2  python3-psycopg2 x86_64_v2
pg-3 postgres postgres | postgresql18-server x86_64_v2  python3-psycopg2 x86_64_v2
```

> **Finding:** prep done at 21:47. Watchdog owned by postgres, Postgres and psycopg2 both v2 builds from Alma. Full capture: [outputs/71](outputs/71-step2-pg-prep.txt). From here on the scripts tee their output into a file on ctl-0.

### etcd and a hosts line that matched too early

`configs/step2/cluster.sh` starts etcd on pg-1..3 (`etcd-node.sh`), then Patroni (`patroni-node.sh`, pg-1 first, it bootstraps), then prints the state.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash cluster.sh
pg-1: etcd starting
pg-2: etcd starting
pg-3: etcd starting
waiting for etcd quorum
{"level":"warn","ts":"2026-12-13T20:52:29.122822Z","logger":"etcd-client",...,"error":"rpc error: code = DeadlineExceeded desc = latest balancer error: connection error: desc = \"transport: Error while dialing: dial tcp: lookup pg-2 on <redacted>:53: no such host\""}
Failed to get the status of endpoint pg-2:2379 (context deadline exceeded)
(same for pg-3)
+-----------+-----------------+---------+-----------------+---------+--------+------+--------+-----------+------------+-----------+------------+--------------------+
| ENDPOINT  |       ID        | VERSION | STORAGE VERSION | DB SIZE | IN USE | ...  | QUOTA  | IS LEADER | IS LEARNER | RAFT TERM | RAFT INDEX | RAFT APPLIED INDEX |
| pg-1:2379 | 8cf0b3b36aa8032 |   3.7.4 |           3.7.0 |   20 kB |  16 kB | 20%  | 2.1 GB |      true |      false |         2 |         38 |                 38 |
+-----------+-----------------+---------+-----------------+---------+--------+------+--------+-----------+------------+-----------+------------+--------------------+
(229.789s, rc 1, stopped before patroni)
```

> **Finding:** etcd formed (pg-1 leader, raft term 2), but the status check from pg-1 can't resolve pg-2 and pg-3. pg-prep's hosts check grepped for `' pg-1$'`. On pg-1 that matched cloud-init's own line for the host, so pg-1 never got the lines for pg-2 and pg-3. `set -e` stopped the script before Patroni. [outputs/72](outputs/72-step2-cluster-run1.txt).

> **Fix:** one hosts line per name, each checked on its own.

### Patroni dumps core with SIGILL

Second run at 21:56: etcd 3/3 ok, then Patroni on pg-1.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash cluster.sh
...
pg-1: patroni started
waiting for pg-1 to become leader
pg-2: patroni started
pg-3: patroni started
waiting for the replicas
+ Cluster: pg-lab (initializing) ---------+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State   | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
| pg-2   | 10.10.0.15 | Replica | stopped |    |     unknown |     |    unknown |     |
| pg-3   | 10.10.0.16 | Replica | stopped |    |     unknown |     |    unknown |     |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
tim@ctl-0:~$ ssh pg-1 'sudo journalctl -u patroni -n 40 --no-pager'
patroni[4262]: INFO: Lock owner: None; I am pg-1
patroni[4262]: INFO: trying to bootstrap a new cluster
...
patroni[4286]: Success. You can now start the database server using:
patroni[4286]:     /usr/bin/pg_ctl -D /var/lib/pgsql/18/data -l logfile start
patroni[4262]: INFO: postmaster pid=4316
patroni[4317]: 10.10.0.14:5432 - accepting connections
systemd-coredump[4347]: Process 4262 (patroni) of user 26 dumped core.
  Module _psycopg.cpython-312-x86_64-linux-gnu.so from rpm python-psycopg2-2.9.9-6.el10.x86_64
  (libpq.so.5 listed without an rpm)
  Stack trace of thread 4262:
  #0  termPQExpBuffer (libpq.so.5 + 0x2c161)
  #1  PQconninfoParse (libpq.so.5 + 0x1294f)
  #2  parse_dsn (_psycopg.cpython-312-x86_64-linux-gnu.so + 0x171e7)
systemd[1]: patroni.service: Main process exited, code=dumped, status=4/ILL
systemd[1]: patroni.service: Unit process 4316 (postgres) remains running after unit stopped.
```

> **Finding:** initdb ok, Postgres up, then Patroni dies with SIGILL (`status=4/ILL`, illegal instruction) inside libpq.so.5, called from psycopg2. psycopg2 is Alma's v2 build, but `/lib64/libpq.so.5` comes from PGDG's `libpq5-18.7-1PGDG` (a v3 build). The exclude didn't cover it. The import check in pg-prep passed because importing psycopg2 doesn't run any libpq code. An orphan postgres stays running on pg-1. [outputs/73](outputs/73-step2-cluster.txt), [outputs/74](outputs/74-step2-patroni-sigill.txt).

> **Fix:** `libpq5*` into the pgdg-common exclude, Alma's libpq in, and the v2 check now calls `parse_dsn` so it runs libpq code. `configs/step2/reset.sh` runs `libpq-fix.sh` on all three, stops the orphan postgres, wipes the data dir and deletes `/service/pg-lab/` in etcd.

### Swap libpq and start again

The first reset.sh run stopped on pg-1: `dnf swap libpq5 libpq` failed with "cannot install the best candidate" and "conflicting requests". `dnf repoquery --whatrequires` showed that only python3-psycopg2 needs libpq.so.5. Alma's postgresql18 brings its own private libs. Alma has libpq 16.14 as a v2 build in BaseOS, which is fine for psycopg2.

> **Fix:** `rpm -e --nodeps libpq5`, then `dnf install libpq`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash reset.sh
...
Installed:
  libpq-16.14-1.el10_2.x86_64_v2

pg-1: libpq-16.14 x86_64_v2
pg-1: ok libpq
...
pg-2: libpq-16.14 x86_64_v2
pg-2: ok libpq
...
pg-3: libpq-16.14 x86_64_v2
pg-3: ok libpq
3
pg-1: etcd starting
pg-2: etcd starting
pg-3: etcd starting
waiting for etcd quorum
┌───────────┬──────────────────┬─────────┬─────────────────┬─────────┬────────┬─────┬───────────┬────────────┬───────────┬────────────┬─────┐
│ ENDPOINT  │        ID        │ VERSION │ STORAGE VERSION │ DB SIZE │ IN USE │ ... │ IS LEADER │ IS LEARNER │ RAFT TERM │ RAFT INDEX │ ... │
├───────────┼──────────────────┼─────────┼─────────────────┼─────────┼────────┼─────┼───────────┼────────────┼───────────┼────────────┼─────┤
│ pg-1:2379 │  8cf0b3b36aa8032 │   3.7.4 │           3.7.0 │   25 kB │  25 kB │ ... │      true │      false │         2 │         57 │ ... │
│ pg-2:2379 │ e38c260d063b332b │   3.7.4 │           3.7.0 │   25 kB │  25 kB │ ... │     false │      false │         2 │         57 │ ... │
│ pg-3:2379 │ 4f0445891b257391 │   3.7.4 │           3.7.0 │   25 kB │  25 kB │ ... │     false │      false │         2 │         57 │ ... │
└───────────┴──────────────────┴─────────┴─────────────────┴─────────┴────────┴─────┴───────────┴────────────┴───────────┴────────────┴─────┘
pg-1: patroni started
waiting for pg-1 to become leader
pg-2: patroni started
pg-3: patroni started
waiting for the replicas
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  1 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  1 |   0/4000060 |   0 |  0/4000060 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  1 |   0/4000060 |   0 |  0/4000060 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
```

> **Finding:** 52 s for reset plus cluster at 22:02. libpq 16.14 v2 on all three. The `3` is the etcd delete: three keys left behind by the crashed bootstrap. etcd 3/3, raft index 57. Patroni cluster pg-lab is up: pg-1 Leader on timeline 1, pg-2 and pg-3 streaming with lag 0. [outputs/75](outputs/75-step2-libpq-fix.txt), [outputs/76](outputs/76-step2-cluster.txt).

### vip-manager reads another config file

`configs/step2/vip.sh` installs vip-manager 5.1.0 from PGDG (Go, so no v3 problem) on all three, then checks who holds 10.10.0.30.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash vip.sh
...
Installed:
  vip-manager-5.1.0-1PGDG.rhel10.3.x86_64

pg-1: vip-manager 5.1.0 x86_64 on eth0
...
pg-1: 0 x vip
pg-2: 0 x vip
pg-3: 0 x vip
...
PING 10.10.0.30 (10.10.0.30) 56(84) bytes of data.
From <redacted> icmp_seq=1 Destination Host Unreachable
From <redacted> icmp_seq=2 Destination Host Unreachable
From <redacted> icmp_seq=3 Destination Host Unreachable

--- 10.10.0.30 ping statistics ---
3 packets transmitted, 0 received, +3 errors, 100% packet loss, time 2046ms
```

> **Finding:** no node holds the VIP. Patroni is fine (pg-1 leader). The vip-manager 5.1 unit from PGDG reads `/etc/vip-manager/vip-manager.yml`, a sample full of placeholders (192.168.0.123, enp0s3, a TLS CA at `/path/to/...`). The config the script wrote to `/etc/default/vip-manager.yml` was ignored, so vip-manager crash-looped on the missing CA until systemd's start limit. The upstream README names `/etc/default/vip-manager.yml` as the sample path, the PGDG unit doesn't ([vip-manager README](https://github.com/cybertec-postgresql/vip-manager/blob/master/README.md)). The leader key `/service/pg-lab/leader` in etcd was right (pg-1). [outputs/77](outputs/77-step2-vip.txt).

> **Fix:** write the config to the path the unit reads, then `systemctl reset-failed`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash vip.sh
pg-1: vip-manager 5.1.0 x86_64 on eth0, active
pg-2: vip-manager 5.1.0 x86_64 on eth0, active
pg-3: vip-manager 5.1.0 x86_64 on eth0, active
pg-1: 1 x vip
pg-2: 0 x vip
pg-3: 0 x vip
...
PING 10.10.0.30 (10.10.0.30) 56(84) bytes of data.
64 bytes from 10.10.0.30: icmp_seq=1 ttl=63 time=0.279 ms
64 bytes from 10.10.0.30: icmp_seq=2 ttl=63 time=0.452 ms
64 bytes from 10.10.0.30: icmp_seq=3 ttl=63 time=0.291 ms
...
10.10.0.30:5432 - no response
```

> **Finding:** vip-manager active on all three, the VIP on pg-1 only, ping ok from ctl-0. But `pg_isready` on the VIP gets no response: Postgres listens on 10.10.0.14 only (Patroni's `listen`), not on the VIP. [outputs/78](outputs/78-step2-vip.txt).

> **Decision:** Postgres listens on 0.0.0.0, firewalld and pg_hba limit who gets in. That's the usual vip-manager setup.

### Postgres on the VIP

`configs/step2/listen.sh` changes `listen` in patroni.yml, reloads Patroni and runs `patronictl restart --pending`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash listen.sh
pg-1:   listen: 0.0.0.0:5432
pg-2:   listen: 0.0.0.0:5432
pg-3:   listen: 0.0.0.0:5432
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+-----------------+---------------------------------------+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag | Pending restart | Pending restart reason                |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+-----------------+---------------------------------------+
| pg-1   | 10.10.0.14 | Leader  | running   |  1 |             |     |            |     | *               | listen_addresses: 10.10.0.14->0.0.0.0 |
| pg-2   | 10.10.0.15 | Replica | streaming |  1 |   0/4050198 |   0 |  0/4050198 |   0 | *               | listen_addresses: 10.10.0.15->0.0.0.0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  1 |   0/4050198 |   0 |  0/4050198 |   0 | *               | listen_addresses: 10.10.0.16->0.0.0.0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+-----------------+---------------------------------------+
...
Success: restart on member pg-1
Success: restart on member pg-2
Success: restart on member pg-3
+ Cluster: pg-lab (7718896866195449226) --+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State   | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running |    |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | running |    |     unknown |     |    unknown |     |
| pg-3   | 10.10.0.16 | Replica | running |    |     unknown |     |    unknown |     |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
10.10.0.30:5432 - accepting connections
...
```

> **Finding:** the VIP accepts connections on 5432. Patroni shows the pending restart with its reason. But after the restart the leader has no timeline and the replicas show LSN `unknown`, still at 22:10:34. [outputs/79](outputs/79-step2-listen.txt).

### Patroni loses its own Postgres

The Patroni log on pg-1 says `localhost:5432 - accepting connections`, then `Failed to determine PostgreSQL state` and a PostgresConnectionException. With `listen: 0.0.0.0` Patroni connects to its own Postgres via localhost TCP: "Patroni will use the first address from this list to establish local connections" ([Patroni YAML configuration](https://patroni.readthedocs.io/en/latest/yaml_configuration.html), `postgresql.listen`). pg_hba has only the local peer line and 10.10.0.0/24, no 127.0.0.1.

These fixes came one after the other:

1. `configs/step2/socket.sh`: `use_unix_socket: true` in all three patroni.yml plus a reload. The local peer line would cover the socket. The list didn't change.
2. The Postgres log had the real error: FATAL, no pg_hba.conf entry for host 127.0.0.1, user postgres. `use_unix_socket` isn't picked up by a reload: Patroni sets up its local connection at start, and a Patroni restart on the leader means a failover. `configs/step2/loopback.sh`: `host all postgres 127.0.0.1/32` and `::1/128` with scram into the yml, applied by reload. The `pg_hba_file_rules` query returned no rows: Patroni didn't rewrite pg_hba.conf, because it can't reach Postgres, so its reload does nothing there.
3. `configs/step2/hba-direct.sh`: the loopback lines straight into the live `data/pg_hba.conf`, then `pg_reload_conf()` over the socket (peer auth).

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash socket.sh
pg-1: 1 x use_unix_socket
pg-2: 1 x use_unix_socket
pg-3: 1 x use_unix_socket
+ Cluster: pg-lab (7718896866195449226) --+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State   | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running |    |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | running |    |     unknown |     |    unknown |     |
| pg-3   | 10.10.0.16 | Replica | running |    |     unknown |     |    unknown |     |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
tim@ctl-0:~$ bash loopback.sh
pg-1: 2 loopback lines
pg-2: 2 loopback lines
pg-3: 2 loopback lines
...
| pg-2   | 10.10.0.15 | Replica | running |    |     unknown |     |    unknown |     |
...
tim@ctl-0:~$ bash hba-direct.sh
pg-1: 2
pg-2: 2
pg-3: 2
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  1 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  1 |   0/4050420 |   0 |  0/4050420 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  1 |   0/4050420 |   0 |  0/4050420 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
```

> **Finding:** 2 error-free loopback rules per node, Patroni sees Postgres again: pg-1 Leader on timeline 1, both replicas streaming with lag 0. Cluster and VIP done at 22:15. [outputs/80](outputs/80-step2-socket.txt). pg_hba format: [PostgreSQL 18: pg_hba.conf](https://www.postgresql.org/docs/18/auth-pg-hba-conf.html).

> **Finding:** lesson: `listen: 0.0.0.0` makes Patroni connect via localhost TCP. Set `use_unix_socket` (or the loopback pg_hba lines) before the first start. A reload can't fix it once Patroni has lost its connection.

### HA tests: the writer

> **Decision:** the core HA tests now: topology, replication, switchover, hard kill, rejoin, watchdog. The writer is a pod in k3s (`postgres:18` image, `configs/step2/writer.yaml`) that writes a row to the VIP every 0.5 s. That's the same path the apps take later. `configs/step2/ha-tests.sh <0-6>` runs one test each.

The first test 0 showed two problems. `inet_server_addr()` returns the VIP (the address the server accepted the connection on), not the node. And psql printed `INSERT 0 1` tags. Fix: the node name from `/etc/hostname` via `pg_read_file`, and `psql -q`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash ha-tests.sh 0
== test 0 setup, start 22:19:53
CREATE TABLE
NOTICE:  relation "ha_writer" already exists, skipping
secret "pglab" deleted from demo namespace
secret/pglab created
pod "writer" deleted from demo namespace
pod/writer created
pod/writer condition met
ok 21:20:29.756|pg-1
ok 21:20:30.323|pg-1
ok 21:20:30.892|pg-1
ok 21:20:31.475|pg-1
```

> **Finding:** the writer writes to pg-1 through the VIP, about 0.57 s per row (0.5 s sleep plus connect). Writer times are UTC, the `start` lines are ctl-0 time (UTC+1). [outputs/81](outputs/81-step2-test0-setup.txt).

### Test 1: topology, test 2: replication

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash ha-tests.sh 1
== test 1 topology, start 22:21:39
== 22:21:39 state
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  1 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  1 |   0/4085278 |   0 |  0/4085278 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  1 |   0/4085278 |   0 |  0/4085278 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
pg-1: 1 x vip
pg-2: 0 x vip
pg-3: 0 x vip
┌──────────────────┬─────────┬──────┬────────────────────────┬────────────────────────┬────────────┐
│        ID        │ STATUS  │ NAME │       PEER ADDRS       │      CLIENT ADDRS      │ IS LEARNER │
├──────────────────┼─────────┼──────┼────────────────────────┼────────────────────────┼────────────┤
│  8cf0b3b36aa8032 │ started │ pg-1 │ http://10.10.0.14:2380 │ http://10.10.0.14:2379 │      false │
│ 4f0445891b257391 │ started │ pg-3 │ http://10.10.0.16:2380 │ http://10.10.0.16:2379 │      false │
│ e38c260d063b332b │ started │ pg-2 │ http://10.10.0.15:2380 │ http://10.10.0.15:2379 │      false │
└──────────────────┴─────────┴──────┴────────────────────────┴────────────────────────┴────────────┘
tim@ctl-0:~$ bash ha-tests.sh 2
== test 2 replication, start 22:21:42
CREATE TABLE
INSERT 0 1
pg-2 reads: written on pg-1 at 22:21:42
pg-2 write: ERROR:  cannot execute INSERT in a read-only transaction
pg-3 reads: written on pg-1 at 22:21:42
pg-3 write: ERROR:  cannot execute INSERT in a read-only transaction
```

> **Finding:** test 1: pg-1 leader with the VIP, 2 replicas streaming with lag 0, 3 etcd members started. Test 2: a row written on pg-1 is readable on pg-2 and pg-3 within 2 s, writes there fail with `read-only transaction`. Both pass. etcd runs plain HTTP inside the lab net for now, TLS is a later test. [outputs/82](outputs/82-step2-test1-topology.txt), [outputs/83](outputs/83-step2-test2-replication.txt).

### Test 3: switchover pg-1 to pg-2

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash ha-tests.sh 3
== test 3 switchover, start 22:22:12
switchover pg-1 -> pg-2
...
2026-12-13 21:22:15.78992 Successfully switched over to "pg-2"
+ Cluster: pg-lab (7718896866195449226) --+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State   | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Replica | stopped |    |     unknown |     |    unknown |     |
| pg-2   | 10.10.0.15 | Leader  | running |    |             |     |            |     |
| pg-3   | 10.10.0.16 | Replica | running |    |   0/40AF438 |   0 |  0/40AF438 |   0 |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
== 22:22:35 state
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Replica | running   |    |     unknown |     |    unknown |     |
| pg-2   | 10.10.0.15 | Leader  | running   |  2 |             |     |            |     |
| pg-3   | 10.10.0.16 | Replica | streaming |  2 |   0/40B50B0 |   0 |  0/40B50B0 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
pg-1: 0 x vip
pg-2: 1 x vip
pg-3: 0 x vip
== writer since 22:22:12
rows ok: 44, FAIL: 3
FAIL 21:22:14.360 psql: error: connection to server at "10.10.0.30", port 5432 failed: Connection refused
FAIL 21:22:15.451 psql: error: connection to server at "10.10.0.30", port 5432 failed: Connection refused
writes went to: pg-1 pg-2
```

> **Finding:** `patronictl switchover` done in about 3 s. 3 failed writes (connection refused on the VIP) from 21:22:14.36 to 21:22:15.45, so about 1.6 s of write outage. Writes went to pg-1, then pg-2. Timeline 2, the VIP moved to pg-2, pg-3 streams on timeline 2. But pg-1 is still `running` with LSN `unknown` 20 s later. [outputs/84](outputs/84-step2-test3-switchover.txt). [patronictl docs](https://patroni.readthedocs.io/en/latest/patronictl.html).

### pg_hba rewritten after the switchover

The Postgres log on pg-1 again: no pg_hba.conf entry for host 127.0.0.1.

> **Finding:** on the demote restart Patroni rewrote pg_hba.conf from its in-memory config. That config never took the yml edits, because the reloads ran while Patroni couldn't reach Postgres. So the loopback lines from hba-direct.sh were gone again.

> **Fix:** restart Patroni on the replicas pg-1 and pg-3, so they read the fresh yml (`use_unix_socket` plus the loopback lines). The leader pg-2 gets its fresh start in tests 4 and 5 (power off, start).

At 22:24 pg-1 and pg-3 stream on timeline 2 with lag 0. The output wasn't saved.

### Test 4: hard power-off of the leader

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash ha-tests.sh 4
== test 4 hard-kill, start 22:25:17
hard power off of the leader pg-2 (vm 185)
pg-2 off at 22:25:21
== 22:26:06 state
2026-12-13 21:26:09,659 - ERROR - Failed to get list of machines from http://pg-2:2379/v3beta: MaxRetryError("HTTPConnectionPool(host='pg-2', port=2379): Max retries exceeded with url: /version (Caused by ConnectTimeoutError(..., 'Connection to pg-2 timed out. (connect timeout=1.6666666666666667)'))")
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  3 |             |     |            |     |
| pg-3   | 10.10.0.16 | Replica | streaming |  3 |   0/40C44D8 |   0 |  0/40C44D8 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
pg-1: 1 x vip
pg-2: down
pg-3: 0 x vip
== writer since 22:25:17
rows ok: 45, FAIL: 19
FAIL 21:25:22.041 psql: error: connection to server at "10.10.0.30", port 5432 failed: timeout expired
FAIL 21:25:49.789 psql: error: connection to server at "10.10.0.30", port 5432 failed: timeout expired
writes went to: pg-2 pg-1
```

> **Finding:** `qm stop 185` at 22:25:21. pg-1 is the new leader on timeline 3, pg-3 streams, the VIP is on pg-1. 19 failed writes (connect timeout on the VIP) from 21:25:22.0 to 21:25:49.8, so about 28 s of write outage. That matches `ttl: 30`: the replicas wait for the dead leader's key to expire. The ERROR line is patronictl trying the dead etcd member pg-2, harmless. [outputs/85](outputs/85-step2-test4-hard-kill.txt).

### Test 5: rejoin

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash ha-tests.sh 5
== test 5 rejoin, start 22:27:57
start pg-2 again (vm 185)
generating cloud-init ISO
== 22:29:00 state
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  3 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  3 |   0/40D45F0 |   0 |  0/40D45F0 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  3 |   0/40D45F0 |   0 |  0/40D45F0 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
pg-1: 1 x vip
pg-2: 0 x vip
pg-3: 0 x vip
== pg-2 patroni journal: rewind or basebackup?
Dec 13 21:28:15 pg-2 patroni[1061]: pg_rewind: rewinding from last common checkpoint at 0/40B2BE8 on timeline 2
Dec 13 21:28:15 pg-2 patroni[1061]: pg_rewind: Done!
Dec 13 21:28:17 pg-2 patroni[1061]: 2026-12-13 21:28:17,434 INFO: no action. I am (pg-2), a secondary, and following a leader (pg-1)
...
== writer since 22:27:57
rows ok: 117, FAIL: 0
writes went to: pg-1
```

> **Finding:** pg-2 boots, Patroni runs pg_rewind from the last common checkpoint 0/40B2BE8 on timeline 2 at 21:28:15 (about 18 s after the start), then follows pg-1. All three on timeline 3, lag 0. The writer saw 117 ok, 0 failed. pg-2 now runs on the fresh yml (socket plus loopback lines). [outputs/86](outputs/86-step2-test5-rejoin.txt). [PostgreSQL 18: pg_rewind](https://www.postgresql.org/docs/18/app-pgrewind.html).

### Test 6: watchdog

`SIGSTOP` on the Patroni process of the leader pg-1. Patroni stops feeding the watchdog, so the VM should get reset.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash ha-tests.sh 6
== test 6 watchdog, start 22:30:23
freeze patroni on the leader pg-1: the watchdog isn't fed, pve should reset the vm
frozen at 22:30:24
== 22:31:14 state
2026-12-13 21:31:14,686 - WARNING - failed to resolve host pg-3: [Errno -2] Name or service not known
...
2026-12-13 21:31:14,687 - WARNING - failed to resolve host pg-2: [Errno -2] Name or service not known
...
+ Cluster: pg-lab (7718896866195449226) --+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State   | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running |  4 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | running |    |   0/40D9330 |  15 |  0/40D9330 |  15 |
| pg-3   | 10.10.0.16 | Replica | running |    |   0/40D9330 |  15 |  0/40D9330 |  15 |
+--------+------------+---------+---------+----+-------------+-----+------------+-----+
pg-1: 1 x vip
pg-2: 0 x vip
pg-3: 0 x vip
== pve-3: pg-1
status: running
...
== 22:31:58 state
...
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  4 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  4 |   0/5003540 |   0 |  0/5003540 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  4 |   0/5003540 |   0 |  0/5003540 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
pg-1: 1 x vip
pg-2: 0 x vip
pg-3: 0 x vip
== writer since 22:30:23
rows ok: 139, FAIL: 15
FAIL 21:30:46.071 psql: error: connection to server at "10.10.0.30", port 5432 failed: timeout expired
FAIL 21:31:03.765 ERROR:  cannot execute INSERT in a read-only transaction
writes went to: pg-1
```

At first this looked odd. VM 184 is `running`, pg-1 is leader again, now on timeline 4, and writes only went to pg-1. The syslog grep on pve-3 showed nothing useful (left out above). [outputs/87](outputs/87-step2-test6-watchdog.txt).

> **Finding:** pg-1 is up since 21:30:50. The freeze was at 21:30:24, so the watchdog did reset it, about 25 s without a keepalive plus the boot. Patroni on pg-1 started at 21:31:01 and found the leader key still its own (`Lock owner: pg-1`, "I am the leader but not owner of the lease"). So no replica ever got promoted. pg-1 started Postgres, read-only for a moment (that's the `read-only transaction` failure at 21:31:03), then promoted itself to timeline 4. Fencing works and there is no split-brain. Write outage 18 s. But it wasn't a failover.

> **Finding:** why the key outlived `ttl: 30` is not proven. Likely: pg-1 was also the etcd raft leader, and etcd refreshes lease TTLs on a leader change. That still needs a check in the etcd docs. Watchdog timing: Patroni sets the watchdog to expire 5 s before the TTL by default ([Patroni watchdog docs](https://patroni.readthedocs.io/en/latest/watchdog.html)).

### cloud-init rewrites /etc/hosts

patronictl on pg-1 can't resolve pg-2 and pg-3 anymore (the WARNING lines in test 6).

> **Finding:** after a reboot /etc/hosts only has the node's own lines. pg-2 is the same since test 5. `manage_etc_hosts` isn't set anywhere in /etc/cloud. It comes from the Proxmox cloud-init user-data (`manage_etc_hosts: true` by default, "generating cloud-init ISO" on every `qm start`). So cloud-init rewrites /etc/hosts on every boot from its template ([cloud-init update_etc_hosts module](https://cloudinit.readthedocs.io/en/latest/reference/modules.html#update-etc-hosts)). Patroni coped by using the etcd IP it had found (`Selected new etcd server http://10.10.0.16:2379`), but that's fragile.

> **Decision:** the hosts lines go into the cloud-init template, and patroni.yml gets the etcd IPs instead of names.

The first `configs/step2/hosts-fix.sh` run did the template, the hosts and the etcd IPs on all three, then exited 1. The leader lookup loop ends with a failed grep (the last node isn't the leader), and `set -e` kills the `L=$(...)` assignment. Fixed with `|| true`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash hosts-fix.sh
pg-1: 3 names, template 3,   hosts: [10.10.0.14:2379, 10.10.0.15:2379, 10.10.0.16:2379]
pg-2: 3 names, template 3,   hosts: [10.10.0.14:2379, 10.10.0.15:2379, 10.10.0.16:2379]
pg-3: 3 names, template 3,   hosts: [10.10.0.14:2379, 10.10.0.15:2379, 10.10.0.16:2379]
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  4 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  4 |   0/501AB40 |   0 |  0/501AB40 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  4 |   0/501AB40 |   0 |  0/501AB40 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
```

> **Finding:** at 22:36 all three resolve pg-1..3, the template has the lines, patroni.yml has the etcd IPs. Replicas restarted, both stream on timeline 4. The leader pg-1 takes the IP list at its next restart. [outputs/88](outputs/88-step2-hosts-fix.txt).

### HA test results

| test | result | write outage |
|---|---|---|
| 1 topology | 1 leader, 2 streaming, 3 etcd members | - |
| 2 replication | row visible on both replicas within 2 s, writes there refused | - |
| 3 switchover pg-1 to pg-2 | clean, timeline 2, patronictl about 3 s | ~1.6 s |
| 4 hard power-off of the leader | pg-1 promoted, timeline 3 | ~28 s (ttl 30) |
| 5 rejoin | pg_rewind, about 18 s after boot | 0 |
| 6 watchdog (Patroni frozen) | VM reset after about 25 s, pg-1 came back first and kept the key, timeline 4 | ~18 s |

Found on the way: Patroni's in-memory config vs the yml after failed reloads, cloud-init rewriting /etc/hosts, and the etcd lease refresh on a raft leader change (not verified yet).

### pgBackRest: the repo host and the build

The repo goes on the sandbox VM 199 (Debian 13 on pve-3).

> **Decision:** the sandbox keeps 8 GB fixed RAM. pve-3 had 62 GB, 13 available, 1 free at 22:37. ZFS ARC gives way first, and the k3s and pg VMs have fixed RAM, so their numbers stay clean.

The sandbox came up at 22:41: Debian 13, 32 GB disk (24 free), 7.9 GB RAM, 1.9 GB used. An old k3s test was still active on it. It was uninstalled at 22:42 (rc 0): `/usr/local/bin` empty, RAM used 1925 to 1318 MB. `/etc/rancher/node` stays behind (the uninstall keeps the node password dir).

> **Finding:** on Alma only PGDG builds pgBackRest (2.55.1 to 2.60.1, all arch `x86_64`), none in EPEL or AppStream. Debian 13 has 2.55.1-1. The version must match exactly between the repo host and the db hosts. PGDG's 2.60.1 unpacked on pg-1 doesn't load (libssh2.so.1 missing), and `readelf` on it shows x86-64-v3. Alma's postgres needs only v2, as expected.

> **Finding:** the build deps for a v2 pgBackRest are all there: libssh2 and libssh2-devel 1.11.1 as v2 builds (Alma's EPEL is a v2 build), libyaml-devel v2 and meson (noarch) in CRB.

The first plan was PGDG's 2.55.1 SRPM rebuilt for v2, to match Debian 13. Its builddep failed: the spec wants `postgresql%{pgmajorversion}-devel` (a PGDG macro, undefined here) and requires `postgresql-libs` (doesn't exist on Alma, it's libpq there).

> **Finding:** 2.55.1 is from 2025-05-05. 2.55.0 had "PostgreSQL 18 experimental support" (18 was still beta). The current stable is 2.60.1 (2026-11-16), already testing PG 19 betas. Upstream ships fixes only in new releases (no LTS branches in the release list). So 2.55.1 is Debian 13's frozen version, patched by Debian only for security ([pgBackRest releases](https://github.com/pgbackrest/pgbackrest/releases)).

> **Decision:** 2.60.1. PGDG's SRPM rebuilt for v2 on pg-1 and installed on pg-1..3, `pgbackrest*` added to the pgdg-common exclude. The sandbox gets 2.60.1 from apt.postgresql.org, pinned and held ([PostgreSQL apt repo](https://wiki.postgresql.org/wiki/Apt)). Spec fixes: `postgresql%{pgmajorversion}-devel` / `libpq5-devel` to `libpq-devel`, `postgresql-libs` / `libpq5` to `libpq`.

### Build a v2 pgBackRest 2.60.1

`configs/step2/build-pgbackrest.sh` (on pg-1) took four builds:

1. The 2.60.1 spec builds against PGDG's own `pgdg-libssh2` (installed under /usr/pgdg-libssh2, a plain x86_64 = v3 build). rpmbuild's check-rpaths fails: invalid rpath `/usr/pgdg-libssh2/lib64` in /usr/bin/pgbackrest. In the spec, `%if 0%{?rhel}` picks pgdg-libssh2 and drops the libssh2.so auto-require. Fix: perl turns both rhel branches off (BuildRequires libssh2-devel from EPEL, soname require kept), pgdg-libssh2 removed before builddep.
2. Now on EPEL's libssh2 1.11.1 v2, but the same rpath still lands in the binary. The spec only names pgdg-libssh2 in a comment and the changelog, so the blame went to `pgdg-srpm-macros`. Fix tried: drop that package, define `pgmajorversion 18` on the command line.
3. Without the macros package the rpath became the literal `%{pgdg_libssh2instdir}/lib64`. So the rpath is set in the spec's `%build` through that macro. The grep had looked for the dir name, not the macro.
4. The `%build` section has `export LDFLAGS="%{build_ldflags} -Wl,-rpath,%{pgdg_libssh2instdir}/lib64"` and `PKG_CONFIG_PATH` through the same macro. Fix: strip the rpath, map the macro to /usr.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash pgbackrest-pkgs.sh
pgbackrest-2.60.1-1PGDG.rhel10.3.src.rpm: digests signatures OK
== spec lines with pgdg_libssh2instdir:
94:export PKG_CONFIG_PATH=%{pgdg_libssh2instdir}/lib64/pkgconfig
95:export LDFLAGS="%{build_ldflags} -Wl,-rpath,%{pgdg_libssh2instdir}/lib64"
== after:
16:# not provide its soname; it is found through the rpath:
94:export PKG_CONFIG_PATH=/usr/lib64/pkgconfig
35:BuildRequires:	gcc libpq-devel libxml2-devel
36:BuildRequires:	rpm-build
37:BuildRequires:	libssh2-devel
...
57:Requires:	libssh2
...
68:Requires:	libpq
...
cat: /root/rpmbuild/SOURCES/pgbackrest-sysusers.conf: No such file or directory
built: /home/<user>/rpmbuild/RPMS/x86_64/pgbackrest-2.60.1-1PGDG.el10.x86_64.rpm
	x86 ISA needed: x86-64-baseline, x86-64-v2
 0x0000000000000001 (NEEDED)             Shared library: [libssh2.so.1]

Installed:
  pgbackrest-2.60.1-1PGDG.el10.x86_64

pg-1: pgbackrest-2.60.1-1PGDG.el10 x86_64, pgBackRest 2.60.1

Installed:
  libssh2-1.11.1-9.el10_3.alma_altarch.x86_64_v2
  pgbackrest-2.60.1-1PGDG.el10.x86_64

pg-2: pgbackrest-2.60.1-1PGDG.el10 x86_64, pgBackRest 2.60.1
...
pg-3: pgbackrest-2.60.1-1PGDG.el10 x86_64, pgBackRest 2.60.1
debconf: unable to initialize frontend: Dialog
...
sandbox: pgbackrest-2.60.1-1.pgdg13+1 amd64 held, pgBackRest 2.60.1
```

> **Finding:** done at 22:56. The SRPM signature is OK. The rpm arch says `x86_64`, but the binary's ISA note says baseline plus v2, it needs libssh2.so.1, and it has no rpath. EPEL's v2 libssh2 came in on pg-2 and pg-3. The sandbox has 2.60.1-1.pgdg13+1, held. All four hosts run pgBackRest 2.60.1. The debconf lines are apt without a tty, harmless. [outputs/89](outputs/89-step2-pgbackrest-build.txt).

> **Finding:** lesson: read the real cause before the next fix. Four guesses cost rounds tonight: `dnf swap`, `use_unix_socket` by reload, pg_hba by Patroni reload, the rpath blamed on the macros package.

### Transport, encryption and retention

From the 2.60.1 user guide source (`doc/xml/user-guide.xml` at `release/2.60.1`): the RHEL edition sets up the repo host with TLS ("can use TLS with client certificates ... It is also possible to use SSH"), the Debian edition with SSH. No stated preference ([user guide source](https://github.com/pgbackrest/pgbackrest/blob/release/2.60.1/doc/xml/user-guide.xml), [RHEL user guide](https://pgbackrest.org/user-guide-rhel.html)).

> **Finding:** retention is count-based. With `repo1-retention-full=2` the new full is done before the oldest goes, so there are 3 fulls on disk for a moment. Diff retention counts diffs per full. WAL older than the oldest kept backup expires ([pgBackRest configuration reference](https://pgbackrest.org/configuration.html)).

> **Decision:** repo encrypted with aes-256-cbc. TLS first. Retention: 2 fulls (weekly full plus daily diff). `backup-standby=y`. The lab CA key on the sandbox, RSA 2048 certs for 1 year (like the guide). Sync archiving.

> **Finding:** read before writing the config: `archive-push` on a db host reads archive.info with the cipher settings of its own config and encrypts locally ([push.c](https://github.com/pgbackrest/pgbackrest/blob/release/2.60.1/src/command/archive/push/push.c), [file.c](https://github.com/pgbackrest/pgbackrest/blob/release/2.60.1/src/command/archive/push/file.c)). So `repo1-cipher-type` and `repo1-cipher-pass` must be on the db hosts too, not only on the repo host. The guide's repo host chapter uses an unencrypted repo, so it doesn't show this. `pg-socket-path` defaults to /var/run/postgresql (Alma's path too). `tls-server-auth` maps client CN to stanza, CN only, no wildcard.

### TLS setup, part a

`configs/step2/pgbr/pgbr-a.sh` runs `repo.sh`, `keys.sh`, `db.sh` and `unit.sh`: CA and cipher pass on the sandbox (`/etc/pgbackrest-ca`, 0700), keys and CSRs per host, signed on the sandbox (server CN and SAN = host name, client CN `pgbackrest-client`), the guide's systemd unit (user pgbackrest on the repo host, postgres on the db hosts), 8432 in the firewalld zone, then a server-ping both ways.

Two runs failed first:

- run 1 (23:07): the cert verify did `cd /etc/pgbackrest/cert` as tim on a 0750 dir (cosmetic). Then it stopped at the first `db.sh` with no output. cipher.pass has no trailing newline, so `read -r pass` hits EOF and returns 1, and `set -e` exits. Evidence: no "pg-1: socket dir" line, exit right after the cert loop. Fixed with `read ... || true` (the empty check stays).
- run 2 (23:09): `Error loading file ca.crt: no certificate found` on all four hosts. For the sandbox the script piped `ssh cat /etc/pgbackrest/cert/ca.crt` into `ssh tee` of the same file. tee truncates on open, so the source was already empty, and the empty file then went to pg-1..3. Fixed: copy the CA from `/etc/pgbackrest-ca/ca.crt`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash pgbr-a.sh
sandbox: user pgbackrest, ca notAfter=Dec 13 22:07:40 2027 GMT, firewall: no ufw, nft rules: 0
server.crt: OK client.crt: OK
server.crt: OK client.crt: OK
server.crt: OK client.crt: OK
server.crt: OK client.crt: OK
pg-1: socket dir /var/run/postgresql, /tmp, 8432 in zone pg: yes
pg-2: socket dir /var/run/postgresql, /tmp, 8432 in zone pg: yes
pg-3: socket dir /var/run/postgresql, /tmp, 8432 in zone pg: yes
sandbox: pgbackrest server active, 1 listener on 8432
pg-1: pgbackrest server active, 1 listener on 8432
pg-2: pgbackrest server active, 1 listener on 8432
pg-3: pgbackrest server active, 1 listener on 8432
sandbox -> pg-1: ok
sandbox -> pg-2: ok
sandbox -> pg-3: ok
pg-1 -> sandbox: ok
pg-2 -> sandbox: ok
pg-3 -> sandbox: ok
```

> **Finding:** run 3 at 23:10: 4 certs OK, 4 servers active on 8432, server-ping ok both ways. [outputs/90](outputs/90-step2-pgbackrest-a.txt).

> **Note:** a CA feels risky for production. Open question, not decided in the lab.

### Part b: archiving, stanza, first full backup

`configs/step2/pgbr/pgbr-b.sh`: archive_mode and archive_command through `patronictl edit-config` (the dynamic config lives in etcd), restart where pending, stanza-create, check, a full backup from a standby, info.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash pgbr-b.sh
== why the sandbox server failed at 23:08 (first ca.crt run)
-- No entries --
== archiving: the dynamic config lives in etcd now, so edit-config, not the yml
---
+++
@@ -2,6 +2,8 @@
 maximum_lag_on_failover: 1048576
 postgresql:
   parameters:
+    archive_command: pgbackrest --stanza=pg-lab archive-push %p
+    archive_mode: true
     hot_standby: 'on'
     max_replication_slots: 10
     max_wal_senders: 10
Configuration changed
...
Success: restart on member pg-1
Success: restart on member pg-2
Success: restart on member pg-3
...
== stanza + check (check forces a wal switch and waits for it in the repo)
2026-12-13 22:11:42.977 P00   INFO: stanza-create command begin 2.60.1: ...
2026-12-13 22:11:43.099 P00   INFO: stanza-create for stanza 'pg-lab' on repo1
2026-12-13 22:11:43.133 P00   INFO: stanza-create command end: completed successfully (160ms)
2026-12-13 22:11:43.340 P00   INFO: check command begin 2.60.1: --backup-standby=y ...
2026-12-13 22:11:43.432 P00   INFO: check repo1 (standby)
2026-12-13 22:11:43.432 P00   INFO: switch wal not performed because this is a standby
2026-12-13 22:11:43.433 P00   INFO: check repo1 configuration (primary)
2026-12-13 22:11:43.460 P00   INFO: check repo1 archive for WAL (primary)
2026-12-13 22:11:43.761 P00   INFO: WAL segment 000000040000000000000005 successfully archived to '/var/lib/pgbackrest/archive/pg-lab/18-1/0000000400000000/000000040000000000000005-63087b396e3a8eff7e4...
2026-12-13 22:11:43.763 P00   INFO: check command end: completed successfully (426ms)
== first full backup, from a standby
2026-12-13 22:11:43.939 P00   INFO: backup command begin 2.60.1: --backup-standby=y ...
2026-12-13 22:11:44.043 P00   INFO: execute backup start: backup begins after the requested immediate checkpoint completes
2026-12-13 22:11:44.157 P00   INFO: backup start archive = 000000040000000000000007, lsn = 0/7000028
2026-12-13 22:11:44.158 P00   INFO: wait for replay on the standby to reach 0/7000028
2026-12-13 22:11:44.311 P00   INFO: replay on the standby reached 0/7000028
...
2026-12-13 22:11:51.322 P00   INFO: new backup label = 20261213-221144F
2026-12-13 22:11:51.405 P00   INFO: full backup size = 23.3MB, file total = 982
2026-12-13 22:11:51.405 P00   INFO: backup command end: completed successfully (7468ms)
2026-12-13 22:11:51.405 P00   INFO: expire command begin 2.60.1: --exec-id=10701-5e38d2c6 --log-level-console=info --log-level-file=detail --repo1-cipher-pass=<redacted> --repo1-cipher-type=aes-256-cb...
2026-12-13 22:11:51.406 P00   INFO: expire command end: completed successfully (1ms)
stanza: pg-lab
    status: ok
    cipher: aes-256-cbc

    db (current)
        wal archive min/max (18): 000000030000000000000004/000000040000000000000007

        full backup: 20261213-221144F
            timestamp start/stop: 2026-12-13 22:11:44+00 / 2026-12-13 22:11:51+00
            wal start/stop: 000000040000000000000007 / 000000040000000000000007
            database size: 23.3MB, database backup size: 23.3MB
            repo1: backup set size: 3.1MB, backup size: 3.1MB
== archiver on the leader, selinux denials on the pg nodes
```

> **Finding:** the archive settings changed with no failover. stanza-create ok, check ok (WAL ...05 archived over TLS, encrypted). The first full backup from a standby: 23.3 MB of data, 3.1 MB in the repo, 7.5 s, label 20261213-221144F. info: status ok, cipher aes-256-cbc. Times in pgBackRest lines are UTC. [outputs/91](outputs/91-step2-pgbackrest-b.txt).

> **Finding:** then the script hung on the last loop, `sudo ausearch` over ssh. ausearch reads stdin when stdin isn't a tty, and ssh's remote stdin is a socket, so it waits forever. `--input-logs` is the fix (man ausearch). The same hang hit an earlier Patroni journal plus ausearch command and in round 5.

> **Finding:** the journal window for the run 2 failure showed `-- No entries --` because the window was in local time and the sandbox logs in UTC. Read again at 23:25: `ERROR: [095]: unable to load CA file /etc/pgbackrest/cert/ca.crt: no certificate or crl found` (the emptied ca.crt), restart counter 19 until run 3 fixed it. avc 0 on all three pg nodes, so archive-push from Postgres works under SELinux enforcing.

> **Finding:** `pg_stat_archiver` on pg-1: archived 5, failed 3. The last failure was 000000030000000000000004 at 22:11:22, before stanza-create (22:11:43). Archiving is ok since then (last archived 22:11:51). So that's the gap between `archive_mode` on and the stanza.

### Where the repo goes in production

> **Finding:** PBS isn't a pgBackRest repo type (posix, cifs, s3, gcs, azure, sftp only). The guide says to back up the repo host with traditional backup software. So PBS is a layer around the repo, not the repo.

> **Note:** open production question: the repo on a small VM or CT that PBS backs up, on the PBS machine itself (that's pve-3, PBS runs bare metal next to PVE, so the datastore shares the host with guests), or S3-compatible. Sources: the pgBackRest 2.37 release note (TLS server "instead of SSH"), and the 2.60.1 reference has no CRL option.

### Switch to SSH

> **Decision:** pgBackRest over SSH. No CA to manage.

PQC keys were the wish. OpenSSH 10.0p2 (Debian 13) offers no PQC key types (`ssh -Q key`: ed25519, ecdsa, rsa, sk-*), and openssh-portable master has no ML-DSA or SLH-DSA key names. PQC in SSH today means key exchange: `mlkem768x25519-sha256` (OpenSSH 9.9+, the default since 10.0) and `sntrup761x25519-sha512` ([OpenSSH release notes](https://www.openssh.com/releasenotes.html)). pgBackRest uses the system ssh binary (`cmd-ssh`), so the key exchange follows OpenSSH and the crypto policies.

> **Finding:** checked at 23:28: pg-1 has OpenSSH 9.9p1, crypto policy DEFAULT, and sshd's kex list starts with `mlkem768x25519-sha256` (also mlkem768nistp256, mlkem1024nistp384). The sandbox has OpenSSH 10.0p2, its kex list starts with `mlkem768x25519-sha256` too. So both ends already negotiate the ML-KEM hybrid by default. No AllowUsers or AllowGroups, pubkey auth on. postgres's home is /var/lib/pgsql (bash), and `matchpathcon` gives `ssh_home_t` for its authorized_keys. pgbackrest's home on the sandbox is /home/pgbackrest.

> **Decision:** ed25519 keys (no PQC key types exist). The ML-KEM kex pinned client-side for the service users, no classic fallback. The guide's authorized_keys restriction: no forwarding plus a forced command `/usr/bin/pgbackrest`. Host keys taken over ctl-0's already verified ssh sessions instead of trust on first use. The TLS parts go (units, certs, CA, port 8432). The cipher pass stays root-only on the sandbox.

### SSH setup

`configs/step2/pgbr/pgbr-ssh.sh` with `ssh-keys.sh`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash pgbr-ssh.sh
== keys
== authorized_keys + known_hosts
== configs: tls options out, ssh users in
== tls server, certs, ca and port 8432 gone
sandbox: 0 tls lines left, cipher copy
pg-1: 0 tls lines left, 8432 open: no
pg-2: 0 tls lines left, 8432 open: no
pg-3: 0 tls lines left, 8432 open: no
== ssh both ways: forced command + key exchange
sandbox -> pg-1: debug1: kex: algorithm: mlkem768x25519-sha256
sandbox -> pg-1: pgBackRest 2.60.1
pg-1 -> sandbox: debug1: kex: algorithm: mlkem768x25519-sha256
pg-1 -> sandbox: pgBackRest 2.60.1
...
pg-3 -> sandbox: debug1: kex: algorithm: mlkem768x25519-sha256
pg-3 -> sandbox: pgBackRest 2.60.1
== check + incremental backup over ssh
...
2026-12-13 22:30:18.184 P00   INFO: WAL segment 000000040000000000000008 successfully archived to '/var/lib/pgbackrest/archive/pg-lab/18-1/0000000400000000/000000040000000000000008-54e8def7938ef289e43...
2026-12-13 22:30:18.492 P00   INFO: check command end: completed successfully (1530ms)
...
2026-12-13 22:30:21.449 P00   INFO: new backup label = 20261213-221144F_20261213-223019I
2026-12-13 22:30:21.544 P00   INFO: incr backup size = 640.7KB, file total = 982
2026-12-13 22:30:21.544 P00   INFO: backup command end: completed successfully (2858ms)
...
        incr backup: 20261213-221144F_20261213-223019I
            timestamp start/stop: 2026-12-13 22:30:19+00 / 2026-12-13 22:30:21+00
            wal start/stop: 00000004000000000000000A / 00000004000000000000000A
            database size: 23.4MB, database backup size: 640.7KB
            repo1: backup set size: 3.1MB, backup size: 137.3KB
            backup reference total: 1 full
pg-1: leader: archived 9, failed 3, last failed 2026-12-13 22:11:22.401529+00, avc today: 0, logs: all-server.log
pg-2: replica, avc today: 0, logs: all-server.log
pg-3: replica, avc today: 0, logs: all-server.log
```

> **Finding:** at 23:30: ed25519 keys with the guide's forced command, `mlkem768x25519-sha256` in all 6 directions, and the forced command answers `pgBackRest 2.60.1`. TLS is gone (0 TLS lines, 8432 closed, units off). check over SSH ok, an incremental backup of 640.7 KB became 137.3 KB in the repo, 2.9 s. archived 9, failed still the old 3, avc 0. So archive-push over ssh from `postgresql_t` is allowed by the policy. [outputs/92](outputs/92-step2-pgbackrest-ssh.txt).

> **Finding:** bug: `cipher copy` came back empty. The `[ -f /etc/pgbackrest-ca/cipher.pass ]` test ran as tim on a root 0700 dir, so it was false, no copy was made, and then `rm -rf` removed the dir. The passphrase still existed in the four pgbackrest.conf files. Fix at 23:33: extracted from the sandbox conf into `/root/pg-lab-cipher.pass` (0600 root, 64 bytes), its sha256 matches pg-1's conf. It also belongs in the password manager.

### Backup timers

> **Decision:** full on Sunday 14:00, diff Monday to Saturday 14:00.

`configs/step2/pgbr/timers.sh` on the sandbox: oneshot services as user pgbackrest, `OnCalendar` with Europe/Berlin (the sandbox clock is UTC), `Persistent=true`. Live at 23:35: diff next on Mon 2026-12-14 13:00 UTC (14:00 Berlin), full on Sun 2026-12-20 13:00 UTC.

### Restore test (PITR)

> **Decision:** restore on pg-3 into `/var/lib/pgsql/restore-test`, port 5433, localhost only, `archive_mode=off`. The pgBackRest restore docs say it's "not a good idea to push WAL from the cluster into the repository" from a restored copy ([pgBackRest command reference](https://pgbackrest.org/command.html#command-restore)). Point-in-time recovery to a marked time between two marker rows, deleted afterwards.

`configs/step2/pgbr/restore-test.sh`: row 1 before the target time, row 2 after it. The restore must have row 1 and not row 2.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash restore-test.sh
== markers on the leader pg-1
CREATE TABLE
TRUNCATE TABLE
INSERT 0 1
target time: 2026-12-13 22:38:21.707053+00
INSERT 0 1
1|before the target|2026-12-13 22:38:20.377589+00
2|after the target|2026-12-13 22:38:24.040933+00
wal with both rows archived
== restore on pg-3 into /var/lib/pgsql/restore-test
2026-12-13 22:38:27.165 P00   INFO: restore command begin 2.60.1: --archive-mode=off ... --pg1-path=/var/lib/pgsql/restore-test ...
2026-12-13 22:38:27.433 P00   INFO: repo1: restore backup set 20261213-221144F_20261213-223019I, recovery will start at 2026-12-13 22:30:19
2026-12-13 22:38:27.433 P00   INFO: remap data directory to '/var/lib/pgsql/restore-test'
2026-12-13 22:38:32.788 P00   INFO: write updated /var/lib/pgsql/restore-test/postgresql.auto.conf
2026-12-13 22:38:32.800 P00   INFO: restore global/pg_control (performed last to ensure aborted restores cannot be started)
2026-12-13 22:38:32.802 P00   INFO: restore size = 23.4MB, file total = 982
2026-12-13 22:38:32.803 P00   INFO: restore command end: completed successfully (5640ms)
-- restored config lines that matter for a second instance on this host:
archive_command = 'pgbackrest --stanza=pg-lab archive-push %p'
archive_mode = 'True'
listen_addresses = '0.0.0.0'
port = '5432'
hba_file = '/var/lib/pgsql/18/data/pg_hba.conf'
ident_file = '/var/lib/pgsql/18/data/pg_ident.conf'
...
archive_mode = 'off'
restore_command = 'pgbackrest --pg1-path=/var/lib/pgsql/restore-test --stanza=pg-lab archive-get %f "%p"'
recovery_target_time = '2026-12-13 22:38:21.707053+00'
recovery_target_action = 'promote'
== start it on 5433, localhost only
waiting for server to start..... done
server started
in recovery: f (f = target reached and promoted)
row 1: before the target
timeline 5
off
...
2026-12-13 22:38:35.118 UTC [6575] LOG:  recovery stopping before commit of transaction 9185, time 2026-12-13 22:38:21.970194+00
2026-12-13 22:38:35.690 UTC [6575] LOG:  selected new timeline ID: 5
2026-12-13 22:38:36.012 UTC [6575] LOG:  archive recovery complete
== clean up
waiting for server to shut down.... done
server stopped
removed /var/lib/pgsql/restore-test
DROP TABLE
+ Cluster: pg-lab (7718896866195449226) ----+----+-------------+-----+------------+-----+
| Member | Host       | Role    | State     | TL | Receive LSN | Lag | Replay LSN | Lag |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
| pg-1   | 10.10.0.14 | Leader  | running   |  4 |             |     |            |     |
| pg-2   | 10.10.0.15 | Replica | streaming |  4 |   0/C0003D0 |   0 |  0/C0003D0 |   0 |
| pg-3   | 10.10.0.16 | Replica | streaming |  4 |   0/C0003D0 |   0 |  0/C0003D0 |   0 |
+--------+------------+---------+-----------+----+-------------+-----+------------+-----+
```

> **Finding:** pgBackRest picked the backup set 20261213-221144F_20261213-223019I by itself and restored 23.4 MB in 5.6 s. It wrote `recovery_target_time`, `promote` and `archive_mode=off` into postgresql.auto.conf. Started on 5433: promoted, only row 1 present, timeline 5, archive_mode off. "recovery stopping before commit of transaction 9185, time 22:38:21.970" is a writer pod insert just after the target. Cleaned up, the cluster is unchanged on timeline 4. PITR works. [outputs/93](outputs/93-step2-restore-test.txt). Recovery target settings: [PostgreSQL 18: recovery target](https://www.postgresql.org/docs/18/runtime-config-wal.html#RUNTIME-CONFIG-WAL-RECOVERY-TARGET).

> **Finding:** the restored postgresql.conf from Patroni has `hba_file` and `ident_file` as absolute paths into the live data dir (`/var/lib/pgsql/18/data/pg_hba.conf`), plus listen 0.0.0.0, port 5432 and archive on. Harmless here: the files are only read, the port is set on the command line, and pgBackRest's `archive_mode=off` in auto.conf wins. A restore on another host needs those paths to exist or overridden.

### Why there's no archive-push log file

The pg nodes had no `pg-lab-archive-push.log`, only `all-server.log` from the old TLS server.

> **Finding:** answered from the 2.60.1 source. [build/config.yaml](https://github.com/pgbackrest/pgbackrest/blob/release/2.60.1/build/config.yaml) marks archive-get, archive-push, check, info, server-ping and others with `log-file: false`. `cfgLogFile()` in [src/config/config.c](https://github.com/pgbackrest/pgbackrest/blob/release/2.60.1/src/config/config.c) opens a file only if the command logs to a file by design, or `log-level-file` came as a command-line option or env var (not from the config file), or the role is async. So sync archive-push never writes that file from our config. Its errors go to stderr, which lands in the Postgres log, plus `pg_stat_archiver`. Not SELinux (a manual archive-get as postgres made no file either). The log folder is fine (postgres 0750, `var_log_t`).

### Step 2 summary

- 3 Patroni VMs on Alma 10 v2: Postgres 18.7, psycopg2 and libpq from Alma (v2 builds), Patroni 4.1.5, etcd 3.7.4 and vip-manager 5.1.0 from PGDG, VIP 10.10.0.30, a virtual watchdog, SELinux enforcing
- the big roadblock: PGDG's EL10 builds need x86-64-v3. Every C binary from PGDG (postgres, psycopg2, libpq5, pgbackrest) had to come from Alma or a v2 rebuild. Only Go and noarch packages work from PGDG on a v2 CPU
- HA works: switchover ~1.6 s, hard power-off ~28 s (ttl 30), rejoin by pg_rewind with no write loss, the watchdog fences a frozen leader. Three config traps on the way: the localhost connection with `listen: 0.0.0.0`, Patroni's in-memory config after failed reloads, cloud-init rewriting /etc/hosts
- pgBackRest 2.60.1 (own v2 build on the db hosts), repo on the sandbox, aes-256-cbc, over SSH with ed25519 keys, a forced command and ML-KEM hybrid key exchange, backups from a standby, weekly full plus daily diff, PITR tested
- open for production: where the repo lives (Garage S3 or a VM behind PBS), the cipher pass in the password manager, and whether Patroni fits the small hosts at all (step 4)

## Step 3: every production service with fake data

### Plan step 3

Step 1 and 2 left a fresh k3s cluster (kube-1..3, Alma 10 v2, Traefik on 10.10.0.20, whoami), Patroni on pg-1..3 (VIP 10.10.0.30) and the sandbox VM 199 with the pgBackRest repo. Step 3 puts every service planned for production on top, with fake data, and measures RAM after each one.

> **Decision:** everything planned for production goes into the lab, to check that it fits. Fake data only. No TLS in the lab: plain HTTP through Traefik, so cert-manager is not tested here. cloudflare-ddns and the NetBird routing peer stay out, they would touch the real DNS zone and the VPN. They get tested in step 7.

> **Decision:** everything that runs outside the cluster in production (Prometheus, Grafana, pgAdmin, Databasus, Headlamp) goes on the sandbox VM 199 for the lab.

> **Decision:** deploy with helm and plain manifests from scripts (GitOps comes in step 5). One item at a time, a RAM snapshot after each.

> **Finding:** a pod with a local-path PVC can't start on another node. So a dead node takes the whole app down, not just its files. Storage plan: no Longhorn, the apps keep nothing outside Postgres where possible.

> **Decision:** Vaultwarden: attachments off (not used), `USER_SEND_LIMIT=0` (no file sends, text sends should still work), the RSA key as a Secret. Vaultwarden has no S3 backend: `s3` is a build feature in its [.env.template](https://github.com/dani-garcia/vaultwarden/blob/main/.env.template), and `docker/Dockerfile.debian` builds with `DB=sqlite,mysql,postgresql` only. Authentik media goes to S3 (`storage.backend` is `file` or `s3` in `authentik/lib/default.yml`). S3 = Garage on the sandbox, which sits on pve-3 like production's Garage plan. AdGuard: config from a ConfigMap, query log and stats in an emptyDir in the lab, Loki for production.

> **Decision:** idea for the ADR: pgBackRest supports `repo1-type=s3`, so the production repo could live in Garage on pve-3, with PBS backing up the bucket.

### RAM snapshot per item

`tools/step3-ram.sh <label>` runs `measure.sh` (the same numbers as every round), adds `free` for pg-1..3 and the sandbox, and the top 8 pods by memory. Each run appends to output 94.

> **Finding:** the first run ended with exit 141. That is SIGPIPE: `head -8` closes the pipe while kubectl still writes, and `pipefail` turns it into a failure. The output was complete. Fix: no `pipefail` in that script.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash tools/step3-ram.sh baseline
== 2026-12-13T22:53:43Z after: baseline
kube-1 used_mb=1402 avail_mb=2507 kubepods_mb=104 kubepods_anon_mb=98 cp_mb=0
kube-2 used_mb=1194 avail_mb=2715 kubepods_mb=57 kubepods_anon_mb=53 cp_mb=0
kube-3 used_mb=1097 avail_mb=2812 kubepods_mb=55 kubepods_anon_mb=52 cp_mb=0
pg-1 used_mb=504 avail_mb=952
pg-2 used_mb=487 avail_mb=969
pg-3 used_mb=528 avail_mb=928
sandbox used_mb=1363 avail_mb=6584
top pods by memory:
traefik       traefik-85977b4f7d-rmpmz                  1m    33Mi   
traefik       traefik-85977b4f7d-2z25z                  1m    32Mi   
traefik       traefik-85977b4f7d-6mq4b                  1m    30Mi   
kube-system   metrics-server-7ff696777f-pk5n5           4m    24Mi   
kube-system   kube-vip-kube-1                           2m    17Mi   
kube-system   kube-vip-kube-3                           1m    15Mi   
kube-system   kube-vip-kube-2                           1m    14Mi   
kube-system   coredns-b665f9f77-njb2h                   1m    14Mi   
```

> **Finding:** baseline (k3s + Traefik + whoami) = 1402 / 1194 / 1097 MB used. pg-1..3 about 490-530 MB used of 1.5 GB. `cp_mb=0`: k3s runs the control plane inside the k3s process, not as pods (same as round 7). [outputs/94](outputs/94-step3-ram.txt).

### Garage on the sandbox

> **Decision:** Garage runs as a podman quadlet on the sandbox. S3 on port 3900 is open to the whole LAN in the lab ("don't overcomplicate before prod"), access by keys only.

`configs/step3/garage-node.sh`:
- Garage v2.6.0 (latest stable, v3.0.0-beta1 skipped), quadlet with `Network=host`
- `/etc/garage.toml` 0600, the secrets are generated there and never printed
- RPC and admin API on loopback, S3 :3900 on all addresses
- `--single-node`: auto layout, from the [quick start](https://garagehq.deuxfleurs.fr/documentation/quick-start/) since v2.3.0
- bucket `authentik-media` and key `authentik` (read/write)

> **Finding:** run 1: `podman: command not found`. podman was not installed on the sandbox at all (no package, no podman.socket unit). An earlier note that said "podman.socket inactive" was wrong. Debian 13 has 5.4.2. Fix: the script installs podman if it's missing.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/95-step3-garage.txt
podman version 5.4.2
==== HEALTHY NODES ====
ID                Hostname  Address         Tags       Zone  Capacity  DataAvail         ResyncQueue  Version
0916014b8454cfd1  sandbox   127.0.0.1:3901  [default]  dc1   31.3 GiB  24.4 GiB (77.9%)  0            v2.6.0
==== BUCKET INFORMATION ====
...
Global alias:    authentik-media

==== KEYS FOR THIS BUCKET ====
Permissions  Access key                             Local aliases
RW           <redacted>  authentik  
LISTEN 0      128        127.0.0.1:3903       0.0.0.0:*    users:(("garage",pid=20171,fd=31))       
LISTEN 0      128        127.0.0.1:3901       0.0.0.0:*    users:(("garage",pid=20171,fd=29))       
LISTEN 0      128                *:3900             *:*    users:(("garage",pid=20171,fd=30))       
```

> **Finding:** run 2 took about 61 s including apt. Garage v2.6.0 healthy as a single node in zone dc1. `--single-node` set the capacity to the whole disk (31.3 GiB). The bucket has the `authentik` key with RW, the key secret is not printed. 3900 listens on all addresses, 3901 and 3903 only on 127.0.0.1. [outputs/95](outputs/95-step3-garage.txt).

> **Finding:** RAM after Garage (22:58 UTC): sandbox 1363 → 1399 MB used (+36 MB for podman and an idle Garage). kube and pg unchanged.

### AdGuard: plan

> **Decision:** AdGuard v1.0.2, 2 replicas, DNS on its own LB IP 10.10.0.21 (kube-vip annotation). Lab domain `*.lab.internal`, rewritten to Traefik on .20. Config = production's `nixos/edge/adguard.nix` (Quad9 + Cloudflare DoT/DoH upstreams, AdGuard DNS filter, query log 7 days, no AdGuard login) plus the lab rewrites. The UI only via `kubectl port-forward` until Authentik puts it behind a Traefik route.

> **Decision:** client IPs: the Service gets `externalTrafficPolicy: Local`, so the query log shows the real devices, like the current edge host does. From the [kube-vip docs](https://kube-vip.io/docs/usage/kubernetes-services/) ("External traffic policy"): Local needs `svc_election=true`, then only nodes with a local pod join that service's leader election. Our `kube-vip.yaml` has no svc_election yet, so one env line more. Traefik stays on Cluster for now.

> **Decision:** a PodDisruptionBudget with `minAvailable: 1` for AdGuard, and the same pattern for later multi-replica apps.

`configs/step3/adguard.yaml` and `adguard.sh`:
- kube-vip.yaml gets `svc_election=true`, rolled one node at a time (static pod, k3s recreates it), API VIP checked after each node
- the ConfigMap is copied into an emptyDir `conf` on every start. That is what NixOS does with `mutableSettings = false` too (nixpkgs `adguardhome.nix`, installFresh). `schema_version: 35` (`configmigrate.LastSchemaVersion` in v1.0.2)
- runs as nobody with no capabilities. Port 53 via the namespaced sysctl `net.ipv4.ip_unprivileged_port_start=53` instead of the image's file capability
- image facts from [docker/build.Dockerfile v1.0.2](https://github.com/AdguardTeam/AdGuardHome/blob/v1.0.2/docker/build.Dockerfile): entrypoint plus `CMD -c conf -w work`, runs as root by default
- required pod anti-affinity, PDB minAvailable 1, Service Local on .21
- tests: dig over UDP and TCP, a blocklisted name, a rewrite, client IPs in the query log per pod

### AdGuard run 1: exec not permitted

Run 1 at 00:09 (ctl-0). The kube-vip roll worked on all three nodes (svc_election=true, ready, the API VIP answers 401 = up, anonymous not allowed). The AdGuard rollout timed out after 3 min with 0 of 2 pods available.

> **Finding:** both pods in CrashLoopBackOff, log `exec /opt/adguardhome/AdGuardHome: operation not permitted`. The image sets a file capability (`setcap cap_net_bind_service=+eip` in build.Dockerfile). The securityContext had `allowPrivilegeEscalation: false` (= no_new_privs) plus drop ALL. [PR_SET_NO_NEW_PRIVS(2const)](https://man7.org/linux/man-pages/man2/PR_SET_NO_NEW_PRIVS.2const.html): no_new_privs makes file capabilities non-functional. [capabilities(7)](https://man7.org/linux/man-pages/man7/capabilities.7.html), "Safety checking for capability-dumb binaries": a file with the effective bit whose permitted capabilities the process doesn't get fails execve with EPERM. The plan assumed the file cap would just not apply. In fact the kernel refuses the exec.

> **Decision:** allow just that one capability. The adguard container gets `allowPrivilegeEscalation: true`, drop ALL, add `NET_BIND_SERVICE`, still nobody and a read-only root. The sysctl is gone. The init container keeps the full lockdown.

### AdGuard run 2: the blocklist "doesn't work"

Run 2 at 00:14 (ctl-0): both pods Running on kube-1 and kube-2 (required anti-affinity). The one Error pod was the crashing replica being replaced. kube-1 held .21, a node with a pod, so svc_election with Local works. example.com over UDP and TCP ok, the rewrite `vault.lab.internal → 10.10.0.20` ok. The query log on the .21 pod showed 5 queries from ctl-0's real LAN IP, so the client IP option works. The other pod got no queries (Local: only the holder's pod answers). The PDB allowed 1 disruption.

> **Finding:** `doubleclick.net` resolved to a real address, so the blocklist looked inactive. Diagnosis: the pod on kube-1 started 23:13:56 UTC, the list was saved 23:14:02 (4.9 MB, 204088 rules, enabled). The script's dig ran right after the rollout, inside those ~6 s, so it got its answer before the list was loaded. Timing, not config. A re-test at 00:16 (ctl-0) gave `doubleclick.net → 0.0.0.0`.

> **Finding:** two side issues in the AdGuard log. (1) permcheck error: AdGuard wants its work dir 0700, but the emptyDir is root-owned 0777, so nobody can't chmod it (only the owner can). (2) `ERROR reading logging settings from config err=no value`: our config has no `log:` section. `readLogSettings` → `LogConfig.Validate` returns ErrNoValue on a nil block (`internal/configmgr/log.go` v1.0.2), AdGuard falls back to defaults.

> **Decision:** fixes: an init container (as nobody) makes `/data/work` 0700 and adguard runs with `-w /data/work`, so it owns its work dir. The config gets `log: {enabled: true, file: ""}`, same values as the defaults. The test now waits for the blocklist (doubleclick → 0.0.0.0) instead of any answer.

### AdGuard run 3: read-only file system

Run 3 at 00:21 (ctl-0): the rollout timed out at "1 out of 2 new replicas updated".

> **Finding:** init container log `cp: can't create /opt/adguardhome/conf/AdGuardHome.yaml: Read-only file system`, exit 1. The edit for the work dir replaced the init container's `conf` mount with the `work` mount instead of adding it, so cp hit the read-only root. Fix: the init container mounts config, conf and work.

> **Finding:** the old pods kept serving during runs 1 and 3. The rolling update keeps the old pods until a new one is ready, and the PDB holds one. A crashing new pod never cost DNS.

### AdGuard run 4

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/96-step3-adguard.txt
== kube-vip: svc_election, one node at a time
kube-1: svc_election=true ready=true, api vip: 401
kube-2: svc_election=true ready=true, api vip: 401
kube-3: svc_election=true ready=true, api vip: 401
== adguard
namespace/dns unchanged
configmap/adguard unchanged
deployment.apps/adguard configured
service/adguard unchanged
poddisruptionbudget.policy/adguard configured
Waiting for deployment "adguard" rollout to finish: 1 out of 2 new replicas have been updated...
...
deployment "adguard" successfully rolled out
NAME                       READY   STATUS        RESTARTS   AGE   IP          NODE     NOMINATED NODE   READINESS GATES
adguard-6ff7bbbfd5-2vv9k   1/1     Running       0          6s    10.42.2.6   kube-3   <none>           <none>
adguard-6ff7bbbfd5-l2tnp   1/1     Running       0          3s    10.42.0.9   kube-1   <none>           <none>
adguard-848b764fb4-55cxl   1/1     Terminating   0          12m   10.42.1.7   kube-2   <none>           <none>
NAME      TYPE           CLUSTER-IP      EXTERNAL-IP   PORT(S)                     AGE
adguard   LoadBalancer   10.43.168.102   10.10.0.21    53:31798/UDP,53:31798/TCP   20m
== dns through 10.10.0.21 (wait until the blocklist is loaded, ~6 s after start)
example.com:        104.20.23.154
example.com (tcp):  104.20.23.154
doubleclick.net:    0.0.0.0  (blocklist: 0.0.0.0)
vault.lab.internal: 10.10.0.20  (rewrite: 10.10.0.20)
== query log: who asked (want <ctl-0 ip> = ctl-0, not a node ip)
pod/adguard-6ff7bbbfd5-2vv9k: 
pod/adguard-6ff7bbbfd5-l2tnp:       7 "client":"<ctl-0 ip>" 
NAME      MIN AVAILABLE   MAX UNAVAILABLE   ALLOWED DISRUPTIONS   AGE
adguard   1               N/A               1                     20m
```

> **Finding:** run 4 at 00:26 (ctl-0): all four DNS tests pass straight away. The query log shows 7 queries from ctl-0's real IP on the kube-1 pod. No ERROR line anymore, permcheck only logs `[info] changed permissions`. The "held by" line of the script printed nothing this time: it ran while .21 was being re-elected (both old pods were replaced). The kube-1 pod answering shows kube-1 holds it now. [outputs/96](outputs/96-step3-adguard.txt).

> **Finding:** RAM after AdGuard (23:27 UTC): kube-1 1394 → 1495 MB used (+101, kubepods 103 → 186), kube-3 1096 → 1212 (+116, kubepods 55 → 140), kube-2 unchanged. The two AdGuard pods use 85 and 81 Mi, the 204k filter rules sit in memory.

### The rest in one script: plan

> **Decision:** the rest goes in one go: one driver script for all remaining items, still with a RAM snapshot after each item.

> **Decision:** Authentik chart 2026.11.0, server ×2 + worker ×1, DB on Patroni, media in Garage, `auth.lab.internal`. The AdGuard UI goes behind forward-auth. Vaultwarden as a plain manifest ×1, DB on Patroni, attachments off, RSA key Secret, SSO via Authentik OIDC, `/admin` behind Authentik, pinned tag. The browser test goes through a port-forward, because Vaultwarden's web crypto needs https or localhost. Tooling and sandbox tools: install with defaults plus a minimal working config, RAM after each.

> **Decision:** metrics: Alloy in the cluster scrapes and remote-writes to Prometheus on the sandbox, so the node firewalls stay unchanged. Headlamp on the sandbox with a read-only service-account kubeconfig (OIDC later). Vaultwarden `ADMIN_TOKEN` = an argon2 PHC string made in a one-off pod.

Versions pinned from the upstream repos on 2026-12-14:

| item | chart | app |
|---|---|---|
| Authentik ([charts.goauthentik.io](https://charts.goauthentik.io)) | 2026.11.0 | 2026.11.0 |
| Vaultwarden (manifest) | - | 1.37.5 |
| kube-state-metrics ([prometheus-community](https://prometheus-community.github.io/helm-charts)) | 9.2.0 | 2.21.0 |
| prometheus-node-exporter (prometheus-community) | 6.0.0 | 1.13.1 |
| Alloy ([grafana](https://grafana.github.io/helm-charts)) | 1.16.1 | 1.22.1 |
| flux2 ([fluxcd-community](https://fluxcd-community.github.io/helm-charts)) | 2.20.0 | 2.10.0 |
| kured ([kubereboot](https://kubereboot.github.io/charts)) | 6.1.0 | 1.23.0 |
| descheduler ([kubernetes-sigs](https://kubernetes-sigs.github.io/descheduler/)) | 0.37.0 | 0.37.0 |
| Kyverno ([kyverno](https://kyverno.github.io/kyverno/)) | 3.9.2 | 1.19.2 |
| trivy-operator ([aquasecurity](https://aquasecurity.github.io/helm-charts/)) | 0.39.0 | 0.37.0 |
| Velero ([vmware-tanzu](https://vmware-tanzu.github.io/helm-charts)) + aws plugin | 12.2.5 | 1.18.2 + v1.14.5 |
| kube-bench ([job.yaml](https://raw.githubusercontent.com/aquasecurity/kube-bench/v0.17.0/job.yaml)) | - | v0.17.0 |
| sandbox: Prometheus, Grafana, pgAdmin, Databasus, Headlamp | - | v3.17.0, 13.4.0, 9.20, v3.80.0, v0.46.0 |

The aws plugin version comes from the [plugin README](https://github.com/vmware-tanzu/velero-plugin-for-aws#compatibility) matrix: 1.14.x goes with Velero 1.18.x.

`configs/step3/rest.sh` runs the items in this order: dbs → authentik → forward-auth → vaultwarden → sandbox-tools → kube-state-metrics → node-exporter → alloy → flux → kured → descheduler → kyverno → trivy → velero → kube-bench. It stops at the first failure and reruns with item names. Secrets live in `~/lab-secrets` on ctl-0 (0600, made once, never printed). The Garage keys go over ssh straight into k8s Secrets via process substitution, never in argv.

Design details:
- an Authentik blueprint (`configs/step3/authentik-blueprint.yaml`, a ConfigMap via the chart's `blueprints.configMaps`) makes the fake users alice and bob plus a group, the Vaultwarden OIDC provider and app (scopes openid email profile offline_access, redirect `http://localhost:8080/identity/connect/oidc-signin`), and forward_single proxy providers for `dns.lab.internal` and `vault.lab.internal` on the embedded outpost. Field names from [blueprints/schema.json](https://github.com/goauthentik/authentik/blob/version/2026.11.0/blueprints/schema.json) at version/2026.11.0
- a Traefik Middleware per namespace (dns, vault), since the chart default is `allowCrossNamespace=false` (`configs/step3/forward-auth.yaml`)
- Alloy as a DaemonSet (`configs/step3/alloy-values.yaml`), each pod only scrapes its own node (field selector `spec.nodeName` = HOSTNAME, which the chart sets from spec.nodeName). Pod → own node IP isn't masqueraded, so the trusted zone covers node-exporter :9100. kubelet :10250 is open in the kube zone anyway. The chart's RBAC has `nodes/metrics`, not `nodes/proxy`, so the kubelet is scraped directly
- Vaultwarden runs as nobody on 8080, RSA key from a Secret, `DOMAIN=http://localhost:8080` for the port-forward test (`configs/step3/vaultwarden.yaml`)
- Velero writes to a `velero` bucket in Garage, no volume snapshots since there are no PVCs (`configs/step3/velero-values.yaml`)

> **Finding:** known limits before the run. The AdGuard UI now listens on 0.0.0.0:3000 in the pod (ClusterIP only, but other pods reach it without a login; production has it on localhost behind Traefik on the same host). kured on Alma has no `/var/run/reboot-required` sentinel, so with defaults it never reboots. The descheduler defaults may evict pods every 2 min (the PDBs hold).

### Rest run 1: Authentik needs a base URL

Run 1 from 23:39 to 23:45 UTC. dbs ok (authentik and vaultwarden, each owned by its role). Authentik: worker up, migrations done, blueprint applied (the providers show up on the embedded outpost). Both servers in CrashLoopBackOff with exit 1. The run was stopped with Ctrl+C during `helm --wait`.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/97-step3-rest.txt
######## dbs (23:39:42 UTC)
authentik owner authentik
vaultwarden owner vaultwarden
  ram kube-1 used_mb=1525 avail_mb=2384
  ram kube-2 used_mb=1199 avail_mb=2710
  ram kube-3 used_mb=1212 avail_mb=2697

######## authentik (23:39:48 UTC)
Error: context canceled
```

> **Finding:** server log: `ImproperlyConfigured "No base URL is configured. Set AUTHENTIK_WEB__BASE_URL"`. A new requirement in 2026.11 ([Authentik configuration docs](https://docs.goauthentik.io/install-config/configuration/#authentik_web__base_url)). Fix: `AUTHENTIK_WEB__BASE_URL=http://auth.lab.internal` in `global.env` of `configs/step3/authentik-values.yaml`.

> **Finding:** Ctrl+C during `helm --wait` leaves the release in pending-install with no deployed revision, and that blocks `helm upgrade --install`. Fix in `rest.sh`: a release in pending-install or failed with no deployed revision gets uninstalled first.

### Rest run 2: all items

Run 2 from 23:46 to 23:57 UTC, 646 s, all items ok. It reran from authentik on, appended to the same output. Long redirect URLs trimmed.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/97-step3-rest.txt
...

######## authentik (23:46:21 UTC)
authentik 2026.11.0: "status":"deployed"
  authentik-server-6bc775494d-jmsj5 1/1 Running kube-2
  authentik-server-6bc775494d-wgzzh 1/1 Running kube-3
  authentik-worker-75b6fdff68-g8h4d 1/1 Running kube-2
auth.lab.internal ready: 200, vaultwarden oidc: 200
  ram kube-1 used_mb=1535 avail_mb=2374
  ram kube-2 used_mb=1779 avail_mb=2130
  ram kube-3 used_mb=1715 avail_mb=2194

######## forward-auth (23:47:11 UTC)
dns.lab.internal: 302 -> http://auth.lab.internal/application/o/authorize/?client_id=<redacted>&redirect_uri=http%3A%2F%2Fdns.lab.internal%2Foutpost.goauthentik.io%2Fcallback%3FX-authentik-auth-callback%3Dtrue&response_type=code&scope=entitlements+email+openid+ak_proxy+profile&state=...
  ram kube-1 used_mb=1457 avail_mb=2452
  ram kube-2 used_mb=1839 avail_mb=2070
  ram kube-3 used_mb=1660 avail_mb=2249

######## vaultwarden (23:47:23 UTC)
  vaultwarden-55b5544795-nnxh4 1/1 Running kube-3
vault.lab.internal /alive: 200, /admin: 302 -> http://auth.lab.internal/application/o/authorize/?client_id=<redacted>&redirect_uri=http%3A%2F%2Fvault.lab.internal%2Foutpost.goauthentik.io%2Fcallback...
tables in vaultwarden db: 29
...
  ram kube-1 used_mb=1454 avail_mb=2454
  ram kube-2 used_mb=1894 avail_mb=2015
  ram kube-3 used_mb=1691 avail_mb=2217

######## sandbox-tools (23:47:44 UTC)
...
prometheus: active
grafana: active
pgadmin: active
databasus: active
headlamp: active
*:4466 users:(("headlamp-server",pid=28966,fd=4))
*:9090 users:(("prometheus",pid=27853,fd=7))
*:5050 users:(("python3-cap",pid=29217,fd=5),("python3-cap",pid=28286,fd=5))
*:4005 users:(("main",pid=28815,fd=8))
*:3000 users:(("grafana",pid=28099,fd=78))
...
######## alloy (23:50:12 UTC)
alloy 1.16.1: "status":"deployed"
  alloy-tb6s2 2/2 Running kube-3
  alloy-tjl2v 2/2 Running kube-1
  alloy-w777k 2/2 Running kube-2
...
series in prometheus by job:
job:prometheus.scrape.kubelet, 116129
job:prometheus.scrape.cadvisor, 5234
job:prometheus.scrape.exporters, 4609
...
######## flux (23:52:21 UTC)
flux 2.20.0: "status":"deployed"
  helm-controller-b8f66df85-fjfm6 1/1 Running kube-3
  image-automation-controller-867c77978-lq74m 1/1 Running kube-1
  image-reflector-controller-66cc86c5cf-zhxj2 1/1 Running kube-2
  kustomize-controller-69d9849ff6-ph4rd 1/1 Running kube-3
  notification-controller-778bcc7cd7-vsk9g 1/1 Running kube-3
  source-controller-5f68b7bb6-kbv8t 1/1 Running kube-1
...
######## kyverno (23:53:46 UTC)
kyverno 3.9.2: "status":"deployed"
  kyverno-admission-controller-75c55c6475-4sfh7 1/1 Running kube-2
  kyverno-background-controller-7f5648c454-jmmcr 1/1 Running kube-3
  kyverno-cleanup-controller-6b96f7d9b-26gdb 1/1 Running kube-3
  kyverno-reports-controller-7866559564-9fmgk 1/1 Running kube-1
...
######## trivy (23:54:32 UTC)
trivy-operator 0.39.0: "status":"deployed"
  node-collector-74d76d49dc-d4bhr 1/1 Running kube-2
  node-collector-754449d64b-cwsbb 0/1 ContainerCreating kube-1
  scan-vulnerabilityreport-586b649cb7-ssszn 0/1 Init:0/1 kube-1
...
  trivy-operator-5b68dd78c4-wqlw2 1/1 Running kube-1
...
######## velero (23:55:04 UTC)
velero 12.2.5: "status":"deployed"
  velero-67858dc945-p6jbl 1/1 Running kube-2
storage location: Available, test backup: Completed, items: 140
...
######## kube-bench (23:56:32 UTC)
== Summary total ==
10 checks PASS
7 checks FAIL
38 checks WARN
5 checks INFO

  ram kube-1 used_mb=2687 avail_mb=1222
  ram kube-2 used_mb=2680 avail_mb=1229
  ram kube-3 used_mb=2345 avail_mb=1564

######## done 23:57:07 UTC
```

> **Finding:** Authentik: deployed, servers on kube-2 and kube-3, worker on kube-2. `/-/health/ready` 200, the Vaultwarden OIDC discovery 200, so the blueprint applied. Forward-auth: `dns.lab.internal` gives a 302 to the Authentik authorize URL, with the outpost callback on the app host.

> **Finding:** Vaultwarden on kube-3: `/alive` 200, `/admin` 302 to Authentik, 29 tables in its database (the migrations ran on Patroni). Its log shows only the startup banner.

> **Finding:** sandbox tools: Prometheus, Grafana, pgAdmin, Databasus and Headlamp active as quadlets, on ports 9090 / 3000 / 5050 / 4005 / 4466.

> **Finding:** Alloy → Prometheus after 60 s: kubelet 116129 series, cadvisor 5234, exporters 4609. The kubelet's own metrics are the bulk. Drop rules are needed before production.

> **Finding:** flux runs 6 controllers, kured 3 pods, the descheduler a CronJob, Kyverno 4 controllers. trivy-operator started with 11 vulnerability scan jobs, still running at measure time. Velero: storage location Available, a test backup of namespace dns Completed with 140 items, into Garage.

> **Finding:** kube-bench (the generic `job.yaml` v0.17.0): 10 PASS, 7 FAIL, 38 WARN, 5 INFO. Not read during step 3. The open question was whether the generic job picks the k3s benchmark (see the final state below). [outputs/97](outputs/97-step3-rest.txt).

### RAM per item

From output 94, `free` used in MB, each snapshot taken right after the item was installed (not idle).

| time UTC | after | kube-1 | kube-2 | kube-3 | sum | change | sandbox |
|---|---|---|---|---|---|---|---|
| 22:53 | baseline | 1402 | 1194 | 1097 | 3693 | | 1363 |
| 22:58 | garage | 1394 | 1178 | 1096 | 3668 | −25 | 1399 |
| 23:27 | adguard | 1495 | 1195 | 1212 | 3902 | +234 | 1413 |
| 23:39 | dbs | 1525 | 1199 | 1212 | 3936 | +34 | 1405 |
| 23:47 | authentik | 1535 | 1779 | 1715 | 5029 | +1093 | 1416 |
| 23:47 | forward-auth | 1457 | 1839 | 1660 | 4956 | −73 | 1412 |
| 23:47 | vaultwarden | 1454 | 1894 | 1691 | 5039 | +83 | 1421 |
| 23:49 | sandbox-tools | 1444 | 1928 | 1700 | 5072 | +33 | 2209 |
| 23:49 | kube-state-metrics | 1486 | 1929 | 1706 | 5121 | +49 | 2195 |
| 23:50 | node-exporter | 1512 | 1934 | 1733 | 5179 | +58 | 2190 |
| 23:52 | alloy | 1712 | 2102 | 1888 | 5702 | +523 | 2412 |
| 23:52 | flux | 1860 | 2149 | 2047 | 6056 | +354 | 2419 |
| 23:53 | kured | 1875 | 2173 | 2072 | 6120 | +64 | 2401 |
| 23:53 | descheduler | 1874 | 2179 | 2074 | 6127 | +7 | 2396 |
| 23:54 | kyverno | 2337 | 2723 | 2396 | 7456 | +1329 | 2414 |
| 23:54 | trivy | 2560 | 2638 | 2651 | 7849 | +393 | 2415 |
| 23:56 | velero | 2635 | 2556 | 2460 | 7651 | −198 | 2430 |
| 23:56 | kube-bench | 2687 | 2680 | 2345 | 7712 | +61 | 2448 |

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/94-step3-ram.txt
...
== 2026-12-13T23:56:59Z after: kube-bench
kube-1 used_mb=2687 avail_mb=1222 kubepods_mb=1260 kubepods_anon_mb=819 cp_mb=0
kube-2 used_mb=2680 avail_mb=1229 kubepods_mb=1099 kubepods_anon_mb=917 cp_mb=0
kube-3 used_mb=2345 avail_mb=1564 kubepods_mb=1151 kubepods_anon_mb=737 cp_mb=0
pg-1 used_mb=610 avail_mb=847
pg-2 used_mb=526 avail_mb=930
pg-3 used_mb=564 avail_mb=892
sandbox used_mb=2448 avail_mb=5499
top pods by memory:
monitoring     alloy-tjl2v                                      4m     285Mi   
authentik      authentik-server-6bc775494d-wgzzh                22m    272Mi   
monitoring     alloy-tb6s2                                      5m     266Mi   
authentik      authentik-server-6bc775494d-jmsj5                9m     252Mi   
trivy-system   trivy-operator-5b68dd78c4-wqlw2                  25m    239Mi   
monitoring     alloy-w777k                                      20m    213Mi   
authentik      authentik-worker-75b6fdff68-g8h4d                30m    165Mi   
kyverno        kyverno-admission-controller-75c55c6475-4sfh7    5m     95Mi    
```

> **Finding:** baseline 1402 / 1194 / 1097 → after everything 2687 / 2680 / 2345 MB used (avail 1222 / 1229 / 1564 of about 3.9 GB each). The costliest items, summed over 3 nodes right after install: Authentik about +1100 (2 servers + worker), Kyverno about +1330 (surprisingly high, to check at idle), Alloy about +520, flux about +350. trivy is transient (scan jobs). Single snapshots right after an install are noisy (forward-auth and velero show drops). The real numbers come from step 4: idle, after trivy's scans finish.

> **Finding:** pg-1..3 went from about 490-530 to 526-626 MB used with Authentik and Vaultwarden on Patroni. The sandbox went from 1363 to 2448 MB (Garage + 5 tools).

### First fit check

A snapshot at 00:01 UTC, about 5 min after the run, with one trivy scan still going.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash tools/step3-ram.sh check
== 2026-12-14T00:01:41Z after: check
kube-1 used_mb=2640 avail_mb=1269 kubepods_mb=989 kubepods_anon_mb=695 cp_mb=0
kube-2 used_mb=3015 avail_mb=894 kubepods_mb=1259 kubepods_anon_mb=1113 cp_mb=0
kube-3 used_mb=2077 avail_mb=1832 kubepods_mb=793 kubepods_anon_mb=450 cp_mb=0
pg-1 used_mb=605 avail_mb=851
pg-2 used_mb=518 avail_mb=939
pg-3 used_mb=564 avail_mb=893
sandbox used_mb=2563 avail_mb=5383
top pods by memory:
monitoring     alloy-tjl2v                                      5m     287Mi   
authentik      authentik-server-6bc775494d-jmsj5                15m    256Mi   
monitoring     alloy-w777k                                      6m     238Mi   
trivy-system   scan-vulnerabilityreport-75774c9d67-5ww8p        145m   216Mi   
monitoring     alloy-tb6s2                                      5m     212Mi   
authentik      authentik-worker-75b6fdff68-g8h4d                19m    164Mi   
trivy-system   trivy-operator-5b68dd78c4-zl7n4                  6m     138Mi   
traefik        traefik-85977b4f7d-z876s                         1m     101Mi
```

> **Finding:** kube-1/2/3 used 2640 / 3015 / 2077 MB (sum 7.7 GB). kubepods 989 / 1259 / 793 (sum about 3.0 GB, anon 2.26 GB). So about 1.3-1.75 GB per node is OS + k3s + etcd. pg-1..3 used 518-605 MB of 1.5 GB. Sandbox 2.6 GB used.

> **Finding:** against the production budget: the kube VMs get about 4.5 GB (pve-1), 4 GB (pve-2) and 8 GB (pve-3). Normal operation fits (2-3 GB per node). N-1 with pve-3 down: kube-1 and kube-2 carry all pods, about 3 GB + 2 × ~1.5 GB base = ~6 of 8.5 GB, fits with about 1 GB headroom per node. pve-1 or pve-2 down: kube-3 (8 GB) takes the share easily.

### Host check pve-1 and pve-2

At 01:04 (ctl-0), output not captured.

- both hosts 7760 MB total, no ZFS ARC
- pve-1: used 6226, avail 1534 MB. kvm RSS 2704 + 1480 (pod-1 with 4096 MB configured, edge with 1536), plus the iot container
- pve-2: used 6236, avail 1525 MB. kvm RSS 2091 + 1565 (pod-2 with 4096, netbird with 2048)
- host overhead = used − kvm RSS: pve-1 about 2040 MB (incl. the iot container), pve-2 about 2580 MB (no container). Why pve-2 is that high is not read yet. `ps` RSS of pveproxy/pvedaemon/corosync gives about 0.9 GB but double-counts shared pages

> **Finding:** with the configured sizes after the switch: pve-2 = 2.6 overhead + netbird 2.0 + kube-2 4.0 = 8.6 GB > 7.76. It doesn't fit even without Patroni. With a 3 GB kube-2 (the lab needs about 3 GB at N-1) it is 7.6 GB, no margin. pve-1 = 2.0 + kube-1 4.5 = 6.5, plus a Patroni VM 1.5 = 8.0 GB, doesn't fit.

> **Finding:** verdict for now: the k3s workload fits the VMs. The small hosts don't have room for a kube VM plus a Patroni VM (plus NetBird on pve-2). Caveat: measured right after install, no real traffic, fake data, Kyverno without policies.

> **Decision:** open until the 24 h data is in: Patroni placement, kube VM size, NetBird placement, and why pve-2's own overhead is 2.6 GB.

### Step 3 summary

- every production service runs on the 3-node k3s lab with fake data: AdGuard, Authentik with forward-auth, Vaultwarden with OIDC, the metrics stack, flux, kured, descheduler, Kyverno, trivy-operator, Velero into Garage, kube-bench. Postgres for the apps on Patroni, S3 in Garage, the tools outside the cluster on the sandbox
- 8 problems on the way, each cause read before the fix: the SIGPIPE in the RAM script, podman missing, the file capability under no_new_privs, the blocklist timing, two AdGuard warnings, a swapped mount, Authentik's new base URL setting, a helm release stuck after Ctrl+C
- the rolling update and the PDB kept DNS up through every failed AdGuard rollout
- RAM right after install: 7.7 GB used over 3 nodes, about 4 GB more than the bare cluster. The idle numbers come next

## Step 4: 24 h long-run RAM data

### Plan step 4

> **Decision:** long-run data from Prometheus only. No CSV sampler, `tools/longrun-install.sh` stays unused. A 24 h window. The sandbox doesn't start on boot, so a pve-3 reboot would leave a gap. Window: 2026-12-14 00:15 UTC (trivy's scans are done by then) → 2026-12-15 00:15 UTC.

`tools/step4-report.sh <end time>` asks Prometheus on the sandbox (the [query API](https://prometheus.io/docs/prometheus/latest/querying/api/)) for avg and max over the 24 h before the end time, 5 min steps:
- per node: `node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes` from node-exporter
- per namespace: `sum by (namespace) (container_memory_working_set_bytes{container!=""})` from cadvisor, the same number `kubectl top` shows

### The 24 h report

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ bash tools/step4-report.sh 2026-12-15T00:15:00Z
== 24 h before 2026-12-15T00:15:00Z
node used (avg): MemTotal - MemAvailable, like free's used
  kube-1                   3161 MB
  kube-2                   3009 MB
  kube-3                   2331 MB
per namespace (avg): container working set, like kubectl top
  authentik                 891 MB
  demo                       41 MB
  dns                       173 MB
  flux-system               222 MB
  kube-system               221 MB
  kyverno                   314 MB
  monitoring                928 MB
  traefik                   163 MB
  trivy-system              151 MB
  vault                      19 MB
  velero                     56 MB
node used (max): MemTotal - MemAvailable, like free's used
  kube-1                   3427 MB
  kube-2                   3342 MB
  kube-3                   2436 MB
per namespace (max): container working set, like kubectl top
  authentik                1010 MB
  demo                       54 MB
  dns                       245 MB
  flux-system               302 MB
  kube-system               418 MB
  kyverno                   375 MB
  monitoring               1170 MB
  traefik                   334 MB
  trivy-system             1423 MB
  vault                      29 MB
  velero                    171 MB
```

| node | avg MB | max MB |
|---|---|---|
| kube-1 | 3161 | 3427 |
| kube-2 | 3009 | 3342 |
| kube-3 | 2331 | 2436 |
| sum | **8501** | |

| namespace | avg MB | max MB |
|---|---|---|
| monitoring | 928 | 1170 |
| authentik | 891 | 1010 |
| kyverno | 314 | 375 |
| flux-system | 222 | 302 |
| kube-system | 221 | 418 |
| dns | 173 | 245 |
| traefik | 163 | 334 |
| trivy-system | 151 | 1423 (scan jobs) |
| velero | 56 | 171 |
| demo | 41 | 54 |
| vault | 19 | 29 |
| sum | **3179** | |

> **Finding:** the pods average about 3.18 GB over 3 nodes. So OS + k3s + etcd ≈ (8501 − 3179) / 3 ≈ 1.8 GB per node. [outputs/98](outputs/98-step4-24h.txt).

> **Finding:** Kyverno at idle is 314 MB, not the ~1.3 GB seen right after install. The biggest lever is monitoring (Alloy with 116k kubelet series, drop rules still open), then trivy's scan peaks (max 1423 MB).

### Patroni VMs

The Patroni VMs are not in Prometheus, so there is no 24 h data for them. A snapshot on 2026-12-15 at 21:41: pg-1/2/3 used 657 / 571 / 612 MB, avail 800 / 886 / 845 MB of about 1.5 GB. Sum about 1.84 GB.

### Final state before the teardown

Output 99 was taken right before the k3s VMs were destroyed: the full kube-bench log, trivy's vulnerability reports, the helm releases and the pod placement.

<sub>fish · ctl-0</sub>
```console
tim@ctl-0:~$ cat outputs/99-step4-final.txt
== kube-bench
[INFO] 4 Worker Node Security Configuration
[INFO] 4.1 Worker Node Configuration Files
...
[FAIL] 4.1.3 If proxy kubeconfig file exists ensure permissions are set to 600 or more restrictive (Automated)
[FAIL] 4.1.4 If proxy kubeconfig file exists ensure ownership is set to root:root (Automated)
[FAIL] 4.1.5 Ensure that the --kubeconfig kubelet.conf file permissions are set to 600 or more restrictive (Automated)
[FAIL] 4.1.6 Ensure that the --kubeconfig kubelet.conf file ownership is set to root:root (Automated)
[FAIL] 4.1.7 Ensure that the certificate authorities file permissions are set to 600 or more restrictive (Automated)
[FAIL] 4.1.8 Ensure that the client certificate authorities file ownership is set to root:root (Automated)
...
[FAIL] 4.2.9 Ensure that the --tls-cert-file and --tls-private-key-file arguments are set as appropriate (Automated)
...
[WARN] 4.2.12 Ensure that the Kubelet only makes use of Strong Cryptographic Ciphers (Manual)
[WARN] 4.2.13 Ensure that a limit is set on pod PIDs (Manual)
[WARN] 4.2.14 Ensure that the --seccomp-default parameter is set to true (Manual)
...
== Remediations node ==
4.1.3 Run the below command (based on the file location on your system) on the each worker node.
For example,
chmod 600 /var/lib/rancher/k3s/agent/kubeproxy.kubeconfig
...
== Summary node ==
10 checks PASS
7 checks FAIL
3 checks WARN
5 checks INFO
...
== Summary policies ==
0 checks PASS
0 checks FAIL
35 checks WARN
0 checks INFO
...
== trivy
NAMESPACE      NAME                                                             REPOSITORY                                       TAG                     SCANNER   AGE     CRITICAL   HIGH   MEDIUM   LOW   UNKNOWN
authentik      replicaset-authentik-server-6bc775494d-server                    goauthentik/server                               2026.11.0               Trivy     38m     1          11     13       87    265
...
demo           pod-writer-writer                                                library/postgres                                 18                      Trivy     21h     2          26     20       120   320
...
traefik        replicaset-traefik-85977b4f7d-traefik                            library/traefik                                  v3.8.1                  Trivy     21h     0          0      0        0     36
...
vault          replicaset-vaultwarden-55b5544795-vaultwarden                    vaultwarden/server                               1.37.5                  Trivy     21h     4          10     13       97    502
velero         replicaset-velero-67858dc945-velero                              velero/velero                                    v1.18.2                 Trivy     21h     0          15     55       20    152
...
== pods
NAMESPACE      NAME                                             READY   STATUS      RESTARTS       AGE     IP            NODE     NOMINATED NODE   READINESS GATES
authentik      authentik-server-6bc775494d-jmsj5                1/1     Running     18 (17h ago)   45h     10.42.1.10    kube-2   <none>           <none>
authentik      authentik-server-6bc775494d-xlkzx                1/1     Running     3 (17h ago)    45h     10.42.0.40    kube-1   <none>           <none>
authentik      authentik-worker-75b6fdff68-g8h4d                1/1     Running     19 (17h ago)   45h     10.42.1.9     kube-2   <none>           <none>
...
monitoring     kube-state-metrics-67bdcc8f4b-2q6cp              1/1     Running     21 (17h ago)   45h     10.42.1.16    kube-2   <none>           <none>
...
traefik        traefik-85977b4f7d-2z25z                         1/1     Running     22 (17h ago)   2d1h    10.42.1.2     kube-2   <none>           <none>
...
vault          vaultwarden-55b5544795-nnxh4                     1/1     Running     0              45h     10.42.2.12    kube-3   <none>           <none>
```

> **Finding:** kube-bench: all 7 FAILs are worker node checks, 4.1.3-4.1.8 (kube-proxy and kubelet kubeconfig and CA file modes and owners) and 4.2.9 (kubelet TLS cert args). The policy section is 35 WARN, all manual checks. The remediation text names k3s paths (`/var/lib/rancher/k3s/agent/...`, `/etc/rancher/k3s/config.yaml`).

> **Finding:** trivy: critical findings in vaultwarden 1.37.5 (4), the postgres 18 writer pod (2) and the Authentik image (1 per container). Traefik, AdGuard, kube-vip and node-exporter have no critical or high findings.

> **Finding:** helm shows 12 releases, all `deployed` at revision 1. Several pods on kube-2 restarted many times (Traefik 22, kube-state-metrics 21, the Authentik worker 19), the last restarts all "17h ago", which is after the 24 h window. The cause was not read before the teardown. [outputs/99](outputs/99-step4-final.txt).

The scheduled pgBackRest backups also ran during this time. Two timer diffs on 2026-12-14 and 2026-12-15 at 13:00 UTC, 17 s each, status ok. The database grew from 23 to 81.5 MB with Authentik and Vaultwarden on it ([outputs/100](outputs/100-step2-pgbackrest-timers.txt)).

On 2026-12-15 at 22:39 (ctl-0) the k3s lab was destroyed (`qm destroy 181-183 --purge` on pve-3). pg-1..3 and the sandbox VM 199 stay.

### Step 4 summary and what it led to

- k3s with every production service, idle for 24 h: 3161 / 3009 / 2331 MB avg per node (max 3427 / 3342 / 2436), 8.5 GB over 3 nodes
- the pods are about 3.2 GB of that, OS + k3s + etcd about 1.8 GB per node
- the biggest pods: monitoring 928 MB and Authentik 891 MB. Kyverno settles at 314 MB. trivy peaks at 1.4 GB during scans
- the workload fits the kube VMs. The small hosts still don't fit a kube VM plus a Patroni VM. The Postgres options (A Patroni VMs, B host services, C CloudNativePG, D Zalando/PGO, E own manifests, F single) are collected as the base for the ADRs

> **Decision:** next run: kubeadm + CRI-O + Cilium on Alma 10 v2 with the k8s-bootc kit (its first real run, fixes go into the kit repo). The k3s lab gets destroyed, the 24 h data is in. A new NixOS VM becomes the build box.

> **Decision:** placement rule for the kubeadm run. kube-3 is the pve-3 VM and gets the single-instance things that may die with it (trivy, flux, hubble, velero). Apps and Authentik (incl. the worker) run as pairs: 1× kube-3 + 1× kube-1/2. Vaultwarden on kube-1/2. Small things not pinned. kured and the demo app are out. Logging, app use and cluster operations must survive the loss of kube-3. A log store on pve-3 is accepted.

## Round 9: kubeadm + CRI-O + Cilium on bootc nodes, with the real apps

### Plan round 9

> **Decision:** one more kubeadm run, this time the way production would build it: the [k8s-bootc](https://github.com/yaml-0x74696d/k8s-bootc) kit makes an AlmaLinux 10 v2 bootc image with kubeadm, kubelet and CRI-O inside, Proxmox clones three VMs from it, Ansible bootstraps the cluster. CNI Cilium (kube-proxy replacement, L2 announcements for the LoadBalancer pool), kube-vip for the API. On top the app set from step 3, so the numbers compare with k3s step 4.

> **Decision:** placement rule for this run. kube-3 is the big side and may take single-instance tools that can die with it (Trivy, Flux, Hubble, Velero). Authentik server and worker run as pairs, one on kube-3 and one on kube-1 or kube-2. Vaultwarden on kube-1/2. Logging, app access and cluster operations have to survive kube-3.

The k3s cluster from steps 1-4 was destroyed first (VMs 181-183). pg-1..3 and the sandbox VM with Garage stayed.

### Build the image, the template and the VMs

All from a NixOS build box next to the lab, four `just` targets of the kit:

- `just image`, about 6 min: base AlmaLinux 10.3 v2, kubeadm/kubelet/kubectl 1.37.4, CRI-O 1.37.5, cri-tools 1.37.0, kubernetes-cni 1.9.1. qcow2 1.3 GB
- `just template`: qcow2 upload 7 s, template 9004 in 12 s (OVMF, q35)
- `just cluster`: VMs 181-183 as full clones of 9004, QEMU agent up after about 65 s each, inventory written
- `just bootstrap`: kubeadm init on kube-1, Cilium, joins, metrics-server, local-path, LB pool + L2, Traefik

> **Finding:** the first image build stopped with `grep: invalid max count`. The v2 tag pattern starts with a dash (`-amd64_v2$`), grep read it as options. Fixed in the kit with `grep -E -e`.

> **Finding:** the first bootstrap failed in the Cilium helm step with `no route to host` on the API VIP 10.10.0.10. The kit rewrites the kube-vip static pod to use admin.conf, and the "API reachable" check was still answered by the old kube-vip, the kubelet started the new one a second later. Proven from `crictl logs`. The kit now waits for the new kube-vip before it goes on.

> **Finding:** Traefik runs one replica per node with required anti-affinity. The chart's default rolling update (`maxSurge: 1`, `maxUnavailable: 0`) wants a fourth pod that never fits, so every Traefik upgrade hung. The kit now rolls Traefik with `maxSurge: 0`.

Bootstrap run 2 finished in 237 s with no failed task. Three nodes Ready, control plane on all three, kernel 6.12.0-264.25.1, CRI-O 1.37.5, Traefik's LoadBalancer IP 10.10.0.20 from the Cilium pool.

### Deploy the apps

The same items as step 3, one after another from `configs/kit-run1/apps/apps.sh`, with the placement rule above. 13 minutes for everything ([outputs/101](outputs/101-kit1-apps.txt)).

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ cat outputs/101-kit1-apps.txt
######## labels (23:27:29 UTC)
  kube-1 small
  kube-2 small
  kube-3 big
...
######## adguard (23:27:55 UTC)
  adguard-7ddd6f5565-d4fn5   Running   kube-3
  adguard-7ddd6f5565-whlwj   Running   kube-1
svc: 10.10.0.21
example.com udp: 104.20.23.154, tcp: 104.20.23.154
doubleclick.net: 0.0.0.0, vault.lab.internal: 10.10.0.20

######## authentik (23:28:10 UTC)
authentik 2026.11.0: "status":"deployed"
  authentik-server-756bd945f5-24qx6   Running   kube-3
  authentik-server-756bd945f5-fttcd   Running   kube-2
...
auth.lab.internal ready: 200, vaultwarden oidc: 200
...
######## kube-bench (23:40:12 UTC)
...
== Summary total ==
62 checks PASS
13 checks FAIL
56 checks WARN
0 checks INFO
...
######## done 23:40:32 UTC
```

> **Finding:** placement held: Authentik server on kube-3 + kube-2, worker on kube-3 + kube-1, AdGuard on kube-3 + kube-1, CoreDNS on kube-3 + kube-2. Flux, Hubble, Trivy, Velero and metrics-server on kube-3. Traefik, Alloy and node-exporter on all three. AdGuard answers on 10.10.0.21 with the blocklist and the rewrite, the Velero test backup completed with 47 items.

> **Finding:** kube-bench runs the real kubeadm benchmark here (on k3s it only had the k3s profile): 62 pass, 13 fail, 56 warn, the same on all three nodes. Fixable in the kit: profiling off, the API server audit log, kubelet file modes, the etcd data dir owner. Check 4.3.1 (kube-proxy) is a false positive, Cilium replaces kube-proxy.

> **Finding:** Alloy scrapes 6767 kubelet series here, k3s had 116129. On kubeadm the kubelet endpoint only carries the kubelet's own metrics, k3s's single binary exposed everything through it.

### CloudNativePG next to it

> **Decision:** CNPG on the same cluster as a test database: 3 instances, one per node (`podAntiAffinityType: required`, the default is preferred), 2 Gi local-path volumes, WAL and base backups to Garage on the sandbox VM through the Barman Cloud plugin. cert-manager provides the plugin's TLS. The manifest is `configs/kit-run1/apps/cnpg.yaml`.

Versions: [cloudnative-pg chart](https://github.com/cloudnative-pg/charts) 0.30.0 = operator 1.31.0, plugin-barman-cloud chart 0.9.0 = v0.16.0, [cert-manager](https://github.com/cert-manager/cert-manager/releases) v1.21.3. The plugin needs cert-manager ready first. The old built-in `barmanObjectStore` is deprecated ([CNPG backup](https://github.com/cloudnative-pg/cloudnative-pg/blob/v1.31.0/docs/src/backup.md)).

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ sed -n "/######## cnpg/,$p" outputs/101-kit1-apps.txt
######## cnpg (23:51:33 UTC)
cert-manager v1.21.3: "status":"deployed"
cnpg 0.30.0: "status":"deployed"
plugin-barman-cloud 0.9.0: "status":"deployed"
  pg-test-1   Running   kube-2
  pg-test-2   Running   kube-1
  pg-test-3   Running   kube-3
primary: pg-test-1, archiving: True
base backup: completed
...
######## done 23:56:41 UTC
```

> **Finding:** green on the first try. Each instance takes about 70 s (three init containers, then Postgres plus the plugin sidecar), started one after the other. Strict `kubectl apply` accepted the ObjectStore and plugin fields, so the field names are right.

> **Finding:** the operator warns that replication is asynchronous: a hard primary loss can drop commits that hadn't reached a replica yet (`spec.postgresql.synchronous`).

### Resource check after the deploy

About 1 h 18 min after the nodes came up, everything running ([outputs/102](outputs/102-kit1-resources.txt)).

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ cat outputs/102-kit1-resources.txt
NAME     CPU(cores)   CPU(%)   MEMORY(bytes)   MEMORY(%)
kube-1   330m         16%      2207Mi          58%
kube-2   441m         22%      1991Mi          53%
kube-3   355m         17%      2708Mi          72%
kube-1 total 3842 used 2804 avail 1038 kubepods_ws 2134 anon 1730
kube-2 total 3842 used 2463 avail 1379 kubepods_ws 1872 anon 1411
kube-3 total 3842 used 3079 avail 763 kubepods_ws 2557 anon 2214
NAMESPACE     NAME                                CPU(cores)   MEMORY(bytes)
kube-system   kube-apiserver-kube-1               72m          907Mi
kube-system   kube-apiserver-kube-3               61m          800Mi
kube-system   kube-apiserver-kube-2               49m          579Mi
authentik     authentik-server-756bd945f5-24qx6   12m          313Mi
authentik     authentik-server-756bd945f5-fttcd   13m          305Mi
kube-system   cilium-dh7wh                        30m          280Mi
...
```

> **Finding:** 8.3 GB used over three nodes. Step 3 on k3s used 7.7 GB, but this run also carries CNPG, cert-manager and the plugin, and not Kyverno or kured. Same apps, about 0.3 GB apart.

> **Finding:** kube-apiserver is the biggest single process, 2.3 GB over the three nodes. Every CRD (Cilium, CNPG, cert-manager, Flux, Trivy, Velero) adds to its watch cache. etcd only takes about 100 MB per node. On kubeadm the control plane runs as static pods inside kubepods, on k3s it ran inside the k3s process, so compare the node lines, not kubepods.

### 24 hours idle

Same as step 4: no load, Alloy ships the metrics to Prometheus on the sandbox VM, the report queries it afterwards (`configs/kit-run1/apps/longrun-report.sh`). Extra this time: CPU, restarts, OOM kills and /var growth ([outputs/103](outputs/103-kit1-24h.txt)).

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ cat outputs/103-kit1-24h.txt
== 22h35m before 2026-12-16T22:55:00Z (cluster="k8s-kubeadm")
node used (avg): MemTotal - MemAvailable
  kube-1                                       2966 MB
  kube-2                                       2652 MB
  kube-3                                       3172 MB
per namespace (avg): container working set
  authentik                                    1060 MB
  cert-manager                                  102 MB
  cnpg-system                                    61 MB
  dns                                           164 MB
  flux-system                                   154 MB
  kube-system                                  4340 MB
  monitoring                                    445 MB
  pg                                            276 MB
...
node cpu (avg)
  kube-1                                        364 m
  kube-2                                        330 m
  kube-3                                        373 m
...
node used (max): MemTotal - MemAvailable
  kube-1                                       3271 MB
  kube-2                                       2755 MB
  kube-3                                       3428 MB
...
restarts in the window (pods with > 0)
oom killed in the window (last terminated reason)
...
```

> **Finding:** 8.8 GB on average over the three nodes, k3s step 4 had 8.5 GB with the same apps. No restarts, no OOM kills. The load sits on kube-3 now, as the placement rule wants.

> **Finding:** kube-3 peaked at 3428 MB of 3842, about 450 MB left. kube-system's 4.3 GB is the control plane static pods, not comparable to step 4's 221 MB where k3s ran them outside pods.

> **Decision:** kube-3 goes to 6 GB. In production too: kube-3 on pve-3 gets 6 GB and the heavy single pods, kube-1 and kube-2 stay at 4 GB.

### Grow kube-3 and stop it hard

kube-3 drained, VM 183 changed from 4096 to 6144 MB through the kit's tofu, uncordoned once Ready. Then a hard stop of kube-3 (`qm stop 183`) with a probe on the API VIP and a `SELECT 1` on the Postgres primary on kube-2.

> **Finding:** the API VIP failed for 16 s (from 23:37:02 to 23:37:18 UTC), kube-3 showed NotReady after about 1 min. The other two nodes stayed Ready and peaked at 75 and 78 % memory. `SELECT 1` on the primary kept working. After the restart kube-3 was Ready by 23:40:11 and `pg-test-3` came back.

## Round 9b: CloudNativePG failover and restore

### Plan the failover test

> **Decision:** Postgres in production runs on CloudNativePG in the cluster, not on Patroni VMs. Before that goes into an ADR it gets the same test as Patroni: hard power-off of the primary's node while something writes. Then a point-in-time restore from Garage.

Start state: `pg-test-1` primary on kube-2, replicas on kube-1 and kube-3, archiving works, one base backup.

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.11 'sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n pg get cluster,pods -o wide -L cnpg.io/instanceRole'
NAME                                 AGE   INSTANCES   READY   STATUS                     PRIMARY     SYNCTOPOLOGY   INSTANCEROLE
cluster.postgresql.cnpg.io/pg-test   31h   3           3       Cluster in healthy state   pg-test-1

NAME            READY   STATUS    RESTARTS   AGE   IP            NODE     NOMINATED NODE   READINESS GATES   INSTANCEROLE
pod/pg-test-1   2/2     Running   0          31h   10.42.1.188   kube-2   <none>           <none>            primary
pod/pg-test-2   2/2     Running   0          31h   10.42.0.75    kube-1   <none>           <none>            replica
pod/pg-test-3   2/2     Running   2          8h    10.42.2.228   kube-3   <none>           <none>            replica
tim@ctl-1:~$ ssh tim@10.10.0.11 'sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n pg get cluster pg-test -o jsonpath="{range .status.conditions[*]}{.type}={.status} {.reason}{\"\n\"}{end}"; sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n pg get backups'
Initialized=True BootstrapCompleted
ReplicasHealthy=True AllReplicasHealthy
ConsistentSystemID=True Unique
Ready=True ClusterIsReady
ContinuousArchiving=True ContinuousArchivingSuccess
LastBackupSucceeded=True LastBackupSucceeded
NAME        AGE   CLUSTER   METHOD   PHASE       ERROR
kit1-base   31h   pg-test   plugin   completed
```

The probe: one insert per second through `pg-test-rw`, the service that follows the primary, run inside a replica pod on a node that stays up. The connection URI comes from the app secret over stdin, so the password shows up in neither `ps` nor the output. kubectl talks to that node's own API server, not the VIP.

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.11 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf --server https://10.10.0.11:6443 -n pg"; $K get secret pg-test-app -o jsonpath="{.data.uri}" | base64 -d | $K exec -i pg-test-2 -c postgres -- bash -c "read -r U; export PGCONNECT_TIMEOUT=2; while :; do echo \"\$(date +%T) \$(psql \"\$U\" -qAtc \"insert into probe select now() returning inet_server_addr()\" 2>&1 | tail -n1)\"; sleep 1; done"'
```

### Run 1: the primary's node goes away

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh root@pve-3 'qm config 182 | grep -q "^name: kube-2" && qm stop 182 && date -u +%T'
07:45:32
```

The probe in terminal 1 (its saved copy got overwritten later, the lines are from the screen):

<sub>bash · ctl-1</sub>
```console
07:45:30 INSERT 0 1
07:45:31 INSERT 0 1
07:45:32 psql: error: could not translate host name "pg-test-rw.pg" to address: Name or service not known
07:45:43 psql: error: could not translate host name "pg-test-rw.pg" to address: Temporary failure in name resolution
07:46:04 psql: error: could not translate host name "pg-test-rw.pg" to address: Name or service not known
07:46:15     Is the server running on that host and accepting TCP/IP connections?
07:46:20     Is the server running on that host and accepting TCP/IP connections?
...
07:48:14     Is the server running on that host and accepting TCP/IP connections?
```

Three and a half minutes in, still no new primary:

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.11 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf --server https://10.10.0.11:6443"; date -u +%T; $K get nodes; $K -n pg get cluster,pods -o wide -L cnpg.io/instanceRole; $K -n pg get endpointslices -l kubernetes.io/service-name=pg-test-rw; $K -n pg get events --sort-by=.lastTimestamp | tail -n 15'
07:49:04
NAME     STATUS     ROLES           AGE   VERSION
kube-1   Ready      control-plane   32h   v1.37.4
kube-2   NotReady   control-plane   32h   v1.37.4
kube-3   Ready      control-plane   32h   v1.37.4
NAME                                 AGE   INSTANCES   READY   STATUS                                                                                    PRIMARY     SYNCTOPOLOGY   INSTANCEROLE
cluster.postgresql.cnpg.io/pg-test   31h   3           3       Cluster cannot proceed to reconciliation due to an error while interacting with plugins   pg-test-1
...
NAME               ADDRESSTYPE   PORTS   ENDPOINTS     AGE
pg-test-rw-c5267   IPv4          5432    10.42.1.188   31h
LAST SEEN   TYPE      REASON         OBJECT          MESSAGE
2m46s       Warning   NodeNotReady   pod/pg-test-1   Node is not ready
tim@ctl-1:~$ ssh tim@10.10.0.11 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf --server https://10.10.0.11:6443"; $K get pods -A -o wide | grep -i -E "cnpg|barman|plugin|NAME"'
NAMESPACE     NAME                                   READY   STATUS    RESTARTS       AGE   IP            NODE
cnpg-system   cnpg-cloudnative-pg-654d8b9fbb-7hzx2   1/1     Running   2 (8h ago)     31h   10.42.0.87    kube-1
cnpg-system   plugin-barman-cloud-79cff54f9-qwkls    1/1     Running   3 (8h ago)     31h   10.42.1.136   kube-2
```

> **Finding:** the Barman plugin runs as a single pod, and it was on kube-2. The operator stops its whole reconcile loop, failover included, while it can't reach the plugin. `pg-test-rw` still pointed at the dead primary.

> **Finding:** the DNS errors in the first 40 s come from the CoreDNS pod on the dead node: until Kubernetes drops its endpoint, some lookups go there and wait for the resolver's timeout, once per search domain ([DNS for Services and Pods](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/)).

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.11 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf --server https://10.10.0.11:6443"; date -u +%T; $K get nodes; $K -n pg get cluster,pods -o wide -L cnpg.io/instanceRole; $K -n pg get endpointslices -l kubernetes.io/service-name=pg-test-rw; $K -n pg get events --sort-by=.lastTimestamp | tail -n 15'
07:55:20
...
NAME               ADDRESSTYPE   PORTS   ENDPOINTS    AGE
pg-test-rw-c5267   IPv4          5432    10.42.0.75   32h
LAST SEEN   TYPE      REASON                 OBJECT            MESSAGE
9m3s        Warning   NodeNotReady           pod/pg-test-1     Node is not ready
4m3s        Normal    TaintManagerEviction   pod/pg-test-1     Marking for deletion Pod pg/pg-test-1
3m38s       Normal    FailingOver            cluster/pg-test   Current primary isn't healthy, initiating a failover from pg-test-1
3m38s       Normal    FailoverTarget         cluster/pg-test   Failing over from pg-test-1 to pg-test-2
```

| Time (UTC) | What happened |
|---|---|
| 07:45:32 | kube-2 stopped, writes stop |
| about 07:46:20 | kube-2 NotReady |
| 07:51:17 | pods evicted from kube-2 after the default 300 s ([taint based evictions](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/#taint-based-evictions)) |
| 07:51:18 | new plugin pod on kube-3 |
| 07:51:43.8 | operator: "Failing over", target pg-test-2 on kube-1 |

> **Finding:** about 6 min 15 s of write outage, all of it waiting for the plugin. Once the plugin was back, the operator needed under a second to start the promotion.

kube-2 back on at 07:58:31. At 08:00:54 the cluster was healthy again, `pg-test-1` a replica of the new primary.

> **Finding:** `pg-test-1` could only start on kube-2: "2 node(s) didn't match PersistentVolume's node affinity". local-path ties a volume to its node. For Postgres that's fine, the replicas hold the data. No failback, the new primary stays (as documented in [CNPG failure modes](https://github.com/cloudnative-pg/cloudnative-pg/blob/v1.31.0/docs/src/failure_modes.md)).

### Run 2: the plugin on two nodes

> **Decision:** 2 plugin replicas with required anti-affinity on the hostname. Live patch for the lab, production gets it in the manifest.

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.11 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n cnpg-system"
  S=$($K get deploy plugin-barman-cloud -o jsonpath="{.spec.selector.matchLabels}"); echo "$S"
  A="{\"podAntiAffinity\":{\"requiredDuringSchedulingIgnoredDuringExecution\":
  [{\"labelSelector\":{\"matchLabels\":$S},\"topologyKey\":\"kubernetes.io/hostname\"}]}}"
  $K patch deploy plugin-barman-cloud --type merge -p "{\"spec\":{\"replicas\":2,\"template\":{\"spec\":{\"affinity\":$A}}}}"
  $K rollout status deploy plugin-barman-cloud; $K get pods -o wide'
{"app.kubernetes.io/instance":"plugin-barman-cloud","app.kubernetes.io/name":"plugin-barman-cloud"}
deployment.apps/plugin-barman-cloud patched
...
deployment "plugin-barman-cloud" successfully rolled out
NAME                                   READY   STATUS    RESTARTS     AGE   IP            NODE
cnpg-cloudnative-pg-654d8b9fbb-7hzx2   1/1     Running   2 (8h ago)   32h   10.42.0.87    kube-1
plugin-barman-cloud-5d89b876bd-dcpxs   1/1     Running   0            12s   10.42.1.230   kube-2
plugin-barman-cloud-5d89b876bd-qdk9r   1/1     Running   0            12s   10.42.2.134   kube-3
```

The primary was now `pg-test-2` on kube-1, so kube-1 got stopped (08:04:50), the probe ran through kube-3 ([outputs/105](outputs/105-cnpg-failover-2.txt)).

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ cat outputs/105-cnpg-failover-2.txt
...
08:04:48 10.42.0.75
08:04:49 psql: error: could not translate host name "pg-test-rw.pg" to address: Temporary failure in name resolution
...
08:05:56 Is the server running on that host and accepting TCP/IP connections?
...
08:06:45 Is the server running on that host and accepting TCP/IP connections?
```

> **Finding:** no failover in 2 min 16 s, then kube-1 was started again and the old primary simply carried on. The operator itself was the next single pod: it ran on kube-1 and died with it. Without an operator nobody promotes until Kubernetes moves it, after the same 300 s.

### Run 3: operator and plugin on two nodes each

The same patch for the operator (`cnpg-cloudnative-pg`, 2 replicas, required anti-affinity). Only the leader works, the second takes over through its lease.

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.13 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n cnpg-system"; D=cnpg-cloudnative-pg
  S=$($K get deploy $D -o jsonpath="{.spec.selector.matchLabels}"); echo "$S"
  A="{\"podAntiAffinity\":{\"requiredDuringSchedulingIgnoredDuringExecution\":
  [{\"labelSelector\":{\"matchLabels\":$S},\"topologyKey\":\"kubernetes.io/hostname\"}]}}"
  $K patch deploy $D --type merge -p "{\"spec\":{\"replicas\":2,\"template\":{\"spec\":{\"affinity\":$A}}}}"
  $K rollout status deploy $D; $K get pods -o wide; $K get lease
  sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n kube-system get pods -o wide -l k8s-app=kube-dns'
{"app.kubernetes.io/instance":"cnpg","app.kubernetes.io/name":"cloudnative-pg"}
deployment.apps/cnpg-cloudnative-pg patched
...
deployment "cnpg-cloudnative-pg" successfully rolled out
NAME                                   READY   STATUS    RESTARTS   AGE     IP            NODE
cnpg-cloudnative-pg-5b9c4fb775-m4mbn   1/1     Running   0          15s     10.42.2.177   kube-3
cnpg-cloudnative-pg-5b9c4fb775-pprs6   1/1     Running   0          9s      10.42.1.14    kube-2
cnpg-cloudnative-pg-654d8b9fbb-7hzx2   0/1     Completed 3 (8h ago) 32h     10.42.0.251   kube-1
plugin-barman-cloud-5d89b876bd-dcpxs   1/1     Running   0          7m23s   10.42.1.230   kube-2
plugin-barman-cloud-5d89b876bd-qdk9r   1/1     Running   0          7m23s   10.42.2.134   kube-3
...
NAME                       READY   STATUS    RESTARTS   AGE   IP            NODE
coredns-7454dfff79-58w2v   1/1     Running   0          19m   10.42.2.249   kube-3
coredns-7454dfff79-hzmns   1/1     Running   1          8h    10.42.0.216   kube-1
tim@ctl-1:~$ ssh root@pve-3 'qm config 181 | grep -q "^name: kube-1" && qm stop 181 && date -u +%T'
08:12:08
```

Probe through kube-3 ([outputs/106](outputs/106-cnpg-failover-3.txt)):

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ cat outputs/106-cnpg-failover-3.txt
...
08:12:05 10.42.0.32
08:12:06 psql: error: could not translate host name "pg-test-rw.pg" to address: Temporary failure in name resolution
08:12:27 psql: error: could not translate host name "pg-test-rw.pg" to address: Temporary failure in name resolution
08:12:48 psql: error: could not translate host name "pg-test-rw.pg" to address: Name or service not known
08:13:00 Is the server running on that host and accepting TCP/IP connections?
...
08:13:25 Is the server running on that host and accepting TCP/IP connections?
08:13:26 10.42.1.65
08:13:27 10.42.1.65
```

> **Finding:** **81 s** of write outage, from the last write at 08:12:05 to the first on the new primary `pg-test-1` (kube-2) at 08:13:26. Most of it is Kubernetes noticing the node (40 to 50 s). Patroni on its own VMs did it in about 28 s.

> **Finding:** DNS was gone for about 54 s again, a CoreDNS pod sat on kube-1. It fell inside the failover window here, but every other app sees it too. [NodeLocal DNSCache](https://kubernetes.io/docs/tasks/administer-cluster/nodelocaldns/) keeps lookups on the node.

> **Decision:** production runs the CNPG operator and the Barman plugin with 2 replicas each and required anti-affinity, and CoreDNS with NodeLocal DNSCache or spread over every node.

### Point-in-time restore from Garage

Target 08:13:40 UTC, 14 s after the run 3 failover. The expected value first, and a WAL switch so the last segment gets archived:

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.13 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n pg"
  $K exec pg-test-1 -c postgres -- psql -d test -Atc "select count(*), max(ts) from probe where ts <= to_timestamp(1797495220)"
  $K exec pg-test-1 -c postgres -- psql -d test -Atc "select pg_switch_wal()"'
204|2026-12-17 08:13:39.120337+00
0/0B004DA8
```

A new cluster recovered from the ObjectStore. It has no `plugins` block, so it doesn't archive and can't write into pg-test's backup path ([CNPG recovery](https://github.com/cloudnative-pg/cloudnative-pg/blob/v1.31.0/docs/src/recovery.md)):

<sub>bash · ctl-1</sub>
```console
tim@ctl-1:~$ ssh tim@10.10.0.13 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n pg"
  echo "{apiVersion: postgresql.cnpg.io/v1, kind: Cluster, metadata: {name: pg-restore},
  spec: {instances: 1, storage: {size: 2Gi, storageClass: local-path},
  bootstrap: {recovery: {source: origin, database: test, owner: test,
  recoveryTarget: {targetTime: \"2026-12-17 08:13:40+00\"}}},
  externalClusters: [{name: origin, plugin: {name: barman-cloud.cloudnative-pg.io,
  parameters: {barmanObjectName: garage, serverName: pg-test}}}]}}" | $K apply -f -'
cluster.postgresql.cnpg.io/pg-restore created
tim@ctl-1:~$ ssh tim@10.10.0.13 'K="sudo kubectl --kubeconfig /etc/kubernetes/admin.conf -n pg"; date -u +%T
  $K get cluster pg-restore; $K get pods -o wide | grep restore
  $K exec pg-restore-1 -c postgres -- psql -d test -Atc "select count(*), max(ts) from probe"'
08:44:55
NAME         AGE     INSTANCES   READY   STATUS                     PRIMARY
pg-restore   5m32s   1           1       Cluster in healthy state   pg-restore-1
pg-restore-1   1/1     Running   0          4m32s   10.42.1.163   kube-2
204|2026-12-17 08:13:39.120337+00
```

> **Finding:** identical to the source, to the microsecond. The restore started from the 31 h old base backup and replayed the WAL across both failover timelines. About 1 min of recovery after the pod started.

> **Decision:** Barman to Garage replaces the pgBackRest proof for the CNPG path. `pg-restore` deleted afterwards.

### Still open: the minor upgrade

Kubernetes v1.38.0 is out, the CRI-O v1.38 packages are not yet (404 on 2026-12-17). The upgrade test (new image with 1.38 from the build box's registry, `kubeadm upgrade` node by node, then `bootc rollback` on one node) runs once they are.
