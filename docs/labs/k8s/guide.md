# Guide: the Kubernetes lab, step by step

How to rebuild the lab from bare Proxmox to a measured cluster. Decisions and their reasons are in [decisions.md](decisions.md), what broke in [roadblocks.md](roadblocks.md), every command with its output in [log.md](log.md).

## The goal
Decide with measured numbers how Kubernetes runs in the homelab, and learn it well enough to run it for real.

At the end there is:
- a choice for production: kubeadm or k3s, which container runtime (CRI), which pod network (CNI), backed by the numbers from this lab. It goes into an ADR that supersedes ADR 0033 ("No Kubernetes")
- an answer to "does it fit": a Kubernetes node in a 4 GB VM on the 8 GB nodes pve-1 and pve-2, with tier 0/1 (DNS, ingress, Authentik, Vaultwarden) on top
- the skills for the CKA and the Red Hat path (RHEL + OpenShift): every part built once by hand
- a portfolio piece: the guide, the comparison and the decision, all in the public repo

## Why a lab first
- By hand, no tofu, no ansible: every piece is typed once, so it's understood before it's automated
- Throwaway: `kubeadm reset` or a fresh clone, then the next round. Breaking things is part of it
- Its own subnet: kube-vip, DNS and NetworkPolicies can be tried without touching the LAN
- Same VMs for every round, so the numbers compare

## What we want to know
| Question | Measured how |
|---|---|
| RAM per node, idle | `free -m` used, `kubepods.slice`, the control plane processes, 15 min after the last install |
| Does it fit in 4 GB with tier 0/1 on top | idle RAM + the expected apps (design-1: about 1.5 to 2.4 GB) |
| Setup effort | minutes from bare VMs to a working cluster, steps that went wrong |
| Failover | seconds until a pod runs again after its node is stopped |
| NetworkPolicy | a deny-all and an allow rule work as written |
| Upgrade effort | one minor upgrade, steps and downtime |
| Debugging | how fast a broken pod or node is understood (notes, not a number) |

## Layout
C4 style, two levels. Lab only, not in the repo's LikeC4 model yet (that comes with the production decision).

**Context: who talks to the lab**
```
[admin]──ssh, kubectl──▶[ctl-0 / ctl-1]──route 10.10.0.0/24 via pve-3──▶[kubelab cluster]
                                                                         │ SNAT via pve-3
                                                                         ▼
                                                          [internet: registry.k8s.io, ghcr.io,
                                                           pkgs.k8s.io, github, Alma mirrors]
[router]: fallback static route to 10.10.0.0/24 for other LAN devices
```

**Containers: inside the cluster** (same on kube-1, kube-2, kube-3)
```
pve-3 ── SDN zone k8slab, vnet k8s, 10.10.0.0/24, gw 10.10.0.1
 │
 ├─ kube-1 10.10.0.11 ┐
 ├─ kube-2 10.10.0.12 ├─ AlmaLinux 10 v2 VM, 2 vCPU, 4 GB, SELinux enforcing, firewalld
 └─ kube-3 10.10.0.13 ┘
      │
      ├─ systemd
      │   ├─ containerd 2.4 (container_runtime_t) ── runc ── containers (container_t)
      │   └─ kubelet 1.37 ── talks CRI to containerd, starts the static pods below
      │
      ├─ static pods (/etc/kubernetes/manifests)
      │   ├─ kube-vip ────────── holds VIP 10.10.0.10 on one node (ARP, leader election)
      │   ├─ kube-apiserver ──── :6443, the only one that talks to etcd
      │   ├─ etcd ────────────── :2379 clients, :2380 peers (raft between the 3 nodes)
      │   ├─ kube-controller-manager, kube-scheduler ── watch the API, act on it
      │
      └─ cluster pods (later parts): CNI (round), coredns, kube-proxy, metrics-server,
                                     local-path, Traefik, test apps

kubectl ──▶ 10.10.0.10:6443 (VIP) ──▶ apiserver on the leader node ──▶ etcd (all 3)
pods 10.42.0.0/16, services 10.43.0.0/16 (cluster DNS 10.43.0.10)
```

- VMs: linked clones of the lab template 9003 (`alma10v2-tmpl`, AlmaLinux 10 x86_64_v2), 2 vCPU, 4 GB fixed (`balloon 0` in round 1, which also removed Proxmox's view of the real guest usage, see log), 30 GB disk, CPU `x86-64-v2-AES` like pve-1/2
- Pods 10.42.0.0/16, services 10.43.0.0/16 (the k3s ranges, so manifests carry over between rounds)
- No workers: every node runs the control plane and apps, like production will. kubeadm's control plane taint gets removed

## The steps
Each part ends with "done when", so it's clear when to move on.

### Part 0: the subnet

- Do: SDN simple zone `k8slab` on pve-3 only, vnet `k8s`, subnet 10.10.0.0/24 with gateway and SNAT, apply. Then the static route on the router
- Learn: Proxmox SDN (zones, vnets, subnets, apply), routing vs NAT, how SNAT and conntrack let replies back in, why the router needs a route for the LAN to reach in
- Done when: a test VM on `k8s` reaches the internet, and ctl-0 reaches the test VM by its 10.10.0.x address

### Part 1: the VMs

- Do: build template 9003 from the AlmaLinux 10 v2 cloud image, then three linked clones of it, cloud-init IPs on `k8s`, start, ssh names on ctl-0 and ctl-1
- Learn: linked clones vs full clones, cloud-init per clone
- Done when: `ssh kube-1 hostname` works for all three

### Part 2: preparing the nodes (once, all rounds use it)

- Do: swap off, kernel modules `overlay` and `br_netfilter`, the sysctls for bridged traffic and forwarding, firewalld ports for the API, etcd, kubelet and the CNI, SELinux stays enforcing
- Learn: what the kubelet needs from the OS and why: bridged packets through iptables, why swap was a problem, which ports the control plane uses
- Done when: the preflight check of `kubeadm init --dry-run` passes

### Part 3: runtime and kubeadm (rounds 1 to 3: containerd, round 4: CRI-O)

- Do: install the runtime with the systemd cgroup driver, then kubeadm, kubelet and kubectl from the Kubernetes repo, pinned to one minor version
- Learn: what the CRI is, why the cgroup driver has to match the kubelet's, the pause container, `crictl` to look at containers without Kubernetes
- Done when: `crictl info` answers on all three nodes

### Part 4: the control plane

- Do: kube-vip as a static pod for the VIP 10.10.0.10, `kubeadm init --config cluster.yaml` on kube-1 (control plane endpoint = the VIP, stacked etcd, no taint), join kube-2 and kube-3 as control plane nodes, kubeconfig to ctl-0
- Learn: the control plane parts (API server, scheduler, controller manager, etcd) as static pods, the PKI in `/etc/kubernetes/pki`, join tokens and the certificate key, etcd quorum with 3 members, why the endpoint must be set before the first init
- Done when: `kubectl get nodes` shows three nodes (NotReady is right until the CNI is in), `etcdctl member list` shows three members

### Part 5: the pod network

- Do: the round's CNI (flannel, Calico or Cilium) with the pod range 10.42.0.0/16
- Learn: why nodes stay NotReady without a CNI, overlay (VXLAN) vs routed, how a pod on kube-1 reaches a pod on kube-3, where NetworkPolicies are enforced
- Done when: all nodes Ready, a pod pings a pod on another node

### Part 6: the basics every cluster needs

- Do: kubelet serving certs from the cluster CA, metrics-server, local-path-provisioner, kube-vip services mode, Traefik with Helm on its own LoadBalancer IP 10.10.0.20
- Learn: Helm, IngressClass and Ingress, StorageClass and PVCs, why `kubectl top` needs metrics-server
- Done when: `kubectl top nodes` shows numbers, a PVC binds and gets cleaned up, `http://10.10.0.20` answers through Traefik (404 without routes)

### Part 7: the tests (every round, the same)

1. A demo app with 3 replicas, a Service and an Ingress
2. NetworkPolicy: deny all in the namespace, then allow only the ingress controller
3. Node failure: stop the VM running a pod, time until it runs elsewhere (default about 5 minutes, then with tuned tolerations)
4. Drain and uncordon one node
5. etcd snapshot, then a restore into a scratch dir
6. Measure: RAM per node, 15 min after the last install

- Learn: scheduling, readiness, eviction timing, how policies behave, what an etcd backup contains
- Done when: the round's row in `results.csv` is filled

### Part 8: the upgrade (round 6)

- Do: one minor upgrade on the winner, node by node (`kubeadm upgrade plan/apply`, then kubelet), or the k3s binary swap
- Learn: version skew rules, drain before upgrade, what the upgrade renews (certificates)
- Done when: all nodes on the new minor, the test app never down

### Part 9: the production stack (after the rounds, on the winner)

The pieces the real deploy needs (compare.md decisions), built and tested here first:
- cert-manager with Cloudflare DNS-01
- AdGuard ×2 as the DNS, config from git
- Flux: the cluster pulls its manifests from a git repo
- SOPS + age for secrets in git
- CloudNativePG: 3 instances, failover and backup, the same tests as the Patroni lab, so the two compare
- kube-vip for a service VIP (DNS)
- Learn: GitOps, operators, secrets in git done right, Postgres HA the Kubernetes way vs by hand

## Admin commands
The commands that proved useful in the lab. `kc` = `kubectl --kubeconfig ~/.kube/kubelab.conf` on ctl-0, or plain `kubectl` on a node as tim. `crictl` and `ctr` live in /usr/local/bin, sudo's secure_path doesn't have it, so call them with the full path under sudo.

**Cluster state**
```
kubectl get nodes -o wide                      # nodes, versions, IPs, runtime
kubectl get pods -A -o wide                    # every pod, every namespace, which node
kubectl describe node kube-1                   # conditions, taints, allocatable, what runs there
kubectl get events -A --sort-by=.lastTimestamp # what just happened, newest last
kubectl top nodes / kubectl top pods -A        # RAM + CPU (needs metrics-server, part 6)
```

**Why is a pod not running**
```
kubectl -n <ns> describe pod <pod>             # events at the bottom: scheduling, image pull, probes
kubectl -n <ns> logs <pod> [-c <container>] [--previous]   # --previous = the crashed run before
sudo /usr/local/bin/crictl ps -a               # on the node, also exited containers, works without the API
sudo /usr/local/bin/crictl logs <container-id> # same, when the API server itself is down
sudo journalctl -u kubelet --since -10min      # why the kubelet can't start something
```

**SELinux**
```
ps -eZ | grep <process>                        # which domain a process runs in (container_t, spc_t ...)
ls -Z <path>                                   # the label a file has
matchpathcon <path>                            # the label the policy wants
sudo grep "avc:  denied" /var/log/audit/audit.log | tail   # what got blocked, scontext → tcontext
sudo semodule -DB                              # policy without dontaudit: denials that are normally hidden get logged too
sudo semodule -B                               # back to normal. both rebuild the policy (~1.5 min on 4 GB). in between:
sudo tail -n 50000 /var/log/audit/audit.log | grep 'comm="<process>"'   # grep the tail, not ausearch: with dontaudit off the log floods and ausearch crawls
sudo semanage fcontext -a -t container_file_t "/var/lib/calico(/.*)?"   # persistent label rule (-m if one exists), needs policycoreutils-python-utils
sudo restorecon -Rv <path>                     # apply the policy's labels (chcon alone is lost at the next relabel)
sudo sh -c "ls -Z /var/log/pods/<glob>*"       # globs in root-only dirs: let root's shell expand them
```

**firewalld**
```
sudo firewall-cmd --get-active-zones           # which zone each source / interface lands in
sudo firewall-cmd --zone=kube --list-all       # what a zone allows
sudo firewall-cmd --info-policy=node-to-pod    # a policy = traffic between zones (zones only cover traffic into them)
sudo firewall-cmd --set-log-denied=unicast     # log every reject to the kernel log, chain names like filter_FWD_kube_REJECT
sudo journalctl -k --since -1min | grep _REJECT   # read them: IN/OUT interface, SRC, DST, port
sudo firewall-cmd --set-log-denied=off         # back off (not permanent anyway)
```

**Control plane + etcd**
```
kubectl -n kube-system exec etcd-kube-1 -- etcdctl --endpoints=https://127.0.0.1:2379 \
  --cacert=/etc/kubernetes/pki/etcd/ca.crt --cert=/etc/kubernetes/pki/etcd/server.crt \
  --key=/etc/kubernetes/pki/etcd/server.key member list -w table      # etcd members (endpoint health, endpoint status work the same)
kubectl -n kube-system get lease               # who leads right now: kube-controller-manager, kube-scheduler, plndr-cp-lock (kube-vip, holds the VIPs)
kubectl -n kube-system exec etcd-kube-1 -- etcdctl ... endpoint status -w table --cluster   # IS LEADER column = etcd's raft leader
sudo kubeadm certs check-expiration            # all certs + CAs and when they run out
kubeadm config print init-defaults             # what kubeadm would use without a config file
sudo kubeadm token create --print-join-command # fresh join line (token valid 24 h)
sudo kubeadm init phase upload-certs --upload-certs   # fresh certificate key for control plane joins (2 h)
sudo kubeadm reset -f                          # undo init/join on a node (manifests, pki, etcd data)
```

**Rollouts**
```
kubectl -n <ns> rollout restart deploy/<name>  # new pods one by one, e.g. to re-spread replicas
kubectl -n <ns> rollout status ds/<name>       # wait until a rollout is done (deploy/ds/sts)
kubectl apply -f <file>                        # create or update, changes only what differs
kubectl get nodes -o custom-columns=NODE:.metadata.name,PODCIDR:.spec.podCIDR   # each node's pod range
```

**Certificate requests (CSRs)**
```
kubectl get csr                                # Pending = waits for a human
kubectl get csr <name> -o jsonpath='{.spec.request}' | base64 -d | openssl req -noout -text | grep -E "Subject:|DNS:|IP Address"   # what it asks for, check before approving
kubectl certificate approve <name>             # cluster CA signs it (kube-controller-manager)
kubectl get csr -o name --field-selector spec.signerName=kubernetes.io/kubelet-serving | xargs kubectl certificate approve   # all serving CSRs at once, after the check
```

**Calico (operator)**
```
kubectl get tigerastatus                       # one line per component, DEGRADED + MESSAGE say why
kubectl create -f operator-crds.yaml           # create, not apply: 3.5 MB of CRDs, apply's annotation caps at 256 KB
kubectl wait --for=condition=Available tigerastatus --all --timeout=300s   # only finds objects that exist, give the operator a few seconds first
kubectl -n tigera-operator rollout restart deploy/tigera-operator   # make it reconcile (re-read files, re-check status) now
kubectl -n kube-system get cm kube-proxy -o jsonpath='{.data.config\.conf}' | grep ^mode   # kube-proxy's mode (iptables / nftables)
```

**Node maintenance**
```
kubectl drain kube-2 --ignore-daemonsets --delete-emptydir-data   # move the pods away before work, all at once unless a PodDisruptionBudget limits it
kubectl uncordon kube-2                        # let pods schedule there again
kubectl get nodes -o custom-columns=NODE:.metadata.name,TAINTS:.spec.taints   # taints per node
kubectl taint nodes kube-2 kube-3 node-role.kubernetes.io/control-plane:NoSchedule-   # remove a taint (trailing -)
kubectl -n <ns> get events --sort-by=.lastTimestamp   # FailedScheduling says why a pod can't be placed
kubectl cordon kube-1                          # no new pods there, the running ones stay
ip -4 -br addr show eth0                       # on a node: the kube-vip leader shows the VIPs as extra /32s
```

**Runtime (containerd)**
```
sudo /usr/local/bin/crictl info                # runtime + network ready, cgroup driver, selinux
sudo /usr/local/bin/crictl images              # pulled images
sudo /usr/local/bin/ctr -n k8s.io containers ls   # containerd's own view (k8s.io = the namespace the CRI uses)
```

**k3s**
```
sudo /usr/local/bin/k3s kubectl get nodes         # kubectl built into the binary; full path, /usr/local/bin isn't in sudo's secure_path
sudo cat /etc/rancher/k3s/k3s.yaml                # admin kubeconfig, server is 127.0.0.1: swap it for the VIP before copying out
sudo cat /var/lib/rancher/k3s/server/token        # cluster join token, pipe it node to node, never into chat
journalctl -u k3s -f                              # control plane, kubelet, flannel, policy controller all log here
ls -Z /usr/local/bin/k3s                          # has to be container_runtime_exec_t, else systemd can't exec it
sudo restorecon -v /usr/local/bin/k3s             # after every install/upgrade with INSTALL_K3S_SKIP_SELINUX_RPM (roadblock 6)
env INSTALL_K3S_VERSION=v1.37.3+k3s1 INSTALL_K3S_SKIP_SELINUX_RPM=true INSTALL_K3S_SKIP_START=true sh k3s-install.sh   # install/upgrade without starting, relabel, then start
sudo /usr/local/bin/k3s-uninstall.sh              # removes k3s AND the k3s-selinux rpm, keeps /etc/rancher/node
```

## Out of scope
- tier 2 apps (they stay on pod-3 until the decision says otherwise)
- Longhorn (local-path first, decision 6)
- NetBird routing peers on the cluster (that's the real deploy)

## Sources
SELinux and the control plane (roadblock 1):
- [kubeadm issue #107](https://www.github.com/kubernetes/kubeadm/issues/107)
- [kubeadm issue #269](https://github.com/kubernetes/kubeadm/issues/269)
- [Red Hat bug 1546160: kubeadm fails on Fedora Atomic with SELinux enforcing](https://bugzilla.redhat.com/show_bug.cgi?id=1546160)
- [Red Hat Developers: My advice on SELinux container labeling](https://developers.redhat.com/articles/2025/04/11/my-advice-selinux-container-labeling)
- [Red Hat solution 4712431: Super Privileged Container SELinux type in OpenShift](https://access.redhat.com/solutions/4712431)
- [Red Hat blog: How to use the --privileged flag with container engines](https://www.redhat.com/en/blog/privileged-flag-container-engines)
- [Red Hat blog: Generate SELinux policies for containers with Udica](https://www.redhat.com/en/blog/generate-selinux-policies-containers-with-udica)
- [RHEL 8 Using SELinux: Creating SELinux policies for containers](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/8/epub/using_selinux/creating-and-using-an-selinux-policy-for-a-custom-container_creating-selinux-policies-for-containers)
- [RKE2 SELinux](https://docs.rke2.io/security/selinux) ([SUSE mirror](https://documentation.suse.com/cloudnative/rke2/latest/en/security/selinux.html))
- [Kubernetes blog: SELinux volume label changes (v1.37)](https://kubernetes.io/blog/2026/04/22/breaking-changes-in-selinux-volume-labeling/)

local-path volumes and SELinux (roadblock 3):
- [container-selinux container.fc: /opt/local-path-provisioner → container_file_t](https://github.com/containers/container-selinux/blob/main/container.fc)
- [Red Hat bug 2192323: label the local-path-provisioner dirs by default](https://bugzilla.redhat.com/show_bug.cgi?id=2192323)
- [k3s issue #10130: SELinux prevents local-path PV dirs from being cleaned up (MCS)](https://github.com/k3s-io/k3s/issues/10130)
- [k3s local-storage.yaml: helper pod level s0-s0:c0.c1023](https://github.com/k3s-io/k3s/blob/master/manifests/local-storage.yaml)
- [k3s-selinux file contexts: k3s storage → container_file_t](https://github.com/k3s-io/k3s-selinux/blob/master/policy/centos9/k3s.fc)
- [OpenShift Virtualization: SELinux for the hostpath provisioner on RHCOS](https://docs.redhat.com/zh-cn/documentation/openshift_container_platform/4.7/html/openshift_virtualization/virt-configuring-selinux-hpp-on-rhcos8_virt-configuring-local-storage-for-vms)

Node OS:
- [Rocky Linux releases](https://docs.rockylinux.org/10/releases/)
- [Rocky Linux 10.0 release notes (x86-64-v3 baseline)](https://docs.rockylinux.org/release_notes/10_0/)
- [AlmaLinux 10 announcement (x86-64-v2 build)](https://almalinux.org/blog/2025-05-27-welcoming-almalinux-10/)

Proxmox SDN:
- [PVE docs: Software-Defined Network](https://pve.proxmox.com/pve-docs/chapter-pvesdn.html)
