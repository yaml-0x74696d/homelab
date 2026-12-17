# Kubernetes study: which Kubernetes fits on 8 GB nodes

Lab on pve-3, December 2026. Status: production pick made (ADRs 0069 and 0070 proposed), one test left: the minor upgrade by image switch.

## The question

ADR 0033 said "no Kubernetes" because k3s asks for 2 GB per node, and pve-1 and pve-2 only have 8 GB each. Does a 3-node cluster fit in 4 GB VMs, with DNS, ingress, Authentik and Vaultwarden on top? And if so, which one: kubeadm with which pod network, k3s, or RKE2?

## The answer

- It fits. k3s idles at about 1.0 to 1.4 GB per node including the OS, with NetworkPolicies enforced, three Traefik replicas and the test app running
- k3s was the first pick: the lightest stack that enforces NetworkPolicies. Its price is SELinux on EL10, the k3s-selinux policy only exists in Rancher's testing channel and every install and upgrade needs a relabel step
- A second run with the real app set turned it around: kubeadm + CRI-O + Cilium on bootc nodes came within about 0.3 GB of k3s, so the RAM lead was gone. That stack goes to production, with every binary from signed dnf repos in one image and upgrades as a new image
- Postgres runs in the cluster on CloudNativePG: 81 s failover on a hard node loss, and a point-in-time restore that matched to the row. It needed the operator and its backup plugin on two nodes each, with one pod each the failover took over 6 minutes or never came

## Setup

- 3 VMs, 2 vCPU and 4 GB each, no ballooning, on their own subnet (10.10.0.0/24, Proxmox SDN) behind pve-3
- AlmaLinux 10.3 (x86_64_v2 build, the CPUs of pve-1/2 stop at v2), SELinux enforcing, firewalld on
- Every node is control plane and worker, as in production. API VIP and the Traefik IP from kube-vip
- Same workload every round: Traefik x3, whoami x3, metrics-server, local-path storage
- Same tests every round: RAM 15 min idle, a node stopped hard, a deny-all + allow NetworkPolicy
- Built by hand, no Ansible or Tofu, so every piece is typed once before it's automated

```mermaid
flowchart LR
  ctl["ctl-0<br/>kubectl, ssh"] -- "route 10.10.0.0/24 via .103" --> pve["pve-3<br/>SDN zone k8slab<br/>gateway 10.10.0.1, SNAT"]
  pve --> k1["kube-1<br/>10.10.0.11"]
  pve --> k2["kube-2<br/>10.10.0.12"]
  pve --> k3["kube-3<br/>10.10.0.13"]
  k1 & k2 & k3 -.- vip(["API VIP 10.10.0.10<br/>Traefik 10.10.0.20<br/>kube-vip, ARP"])
```

## Results

RAM is `free -m` used, the sum of all three nodes, 15 minutes after the last install. The bare OS alone is 1198 MB.

| Round | Stack | RAM, 3 nodes | Setup | NetworkPolicy |
|---|---|---|---|---|
| 1 | kubeadm + containerd + flannel | 4026 MB | 10 min | not enforced |
| 2 | kubeadm + containerd + Calico | 5298 MB | 32 min | yes |
| 3 | kubeadm + containerd + Cilium | 4888 MB | 5 min | yes |
| 5 | **k3s** (flannel + kube-router) | **3478 MB** | 4.5 min | yes |
| 7 | k3s on Debian 13 | 3095 MB | 10 min | yes |
| 8 | RKE2 (Canal) | 5150 MB | ~6 min | not tested |

```mermaid
%%{init: {"xyChart": {"width": 800}}}%%
xychart-beta
  title "Idle RAM, 3 nodes (MB)"
  x-axis ["bare OS", "flannel", "Calico", "Cilium", "k3s", "k3s Debian", "RKE2"]
  y-axis "MB" 0 --> 6000
  bar [1198, 4026, 5298, 4888, 3478, 3095, 5150]
```

- Round 4 (CRI-O) was skipped on paper at first, round 9 ran it with the real apps
- Round 6 was the upgrade: k3s v1.36.7 to v1.37.3 by hand, node by node, about 28 s per node, 2 of 176 requests lost to the drain, none when the VIPs moved
- Failover was about 350 s in every round: Kubernetes waits 5 minutes by default before it moves pods off a dead node ([taint based evictions](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/#taint-based-evictions)). That's a setting, not a stack difference
- Setup times include the roadblocks below. Calico's 32 min are mostly roadblock 4

## Steps 1-4: the k3s path with the real services

After round 8, k3s was the pick, so the lab built what production would run: fresh k3s nodes, Postgres HA next to them, every planned service with fake data, then 24 hours of RAM data.

- **Step 1:** k3s v1.37.3 on three fresh AlmaLinux 10 v2 VMs, Traefik and whoami, 15 min for the whole step
- **Step 2:** Patroni on three small VMs (pg-1..3, 1.5 GB each): Postgres 18, etcd, vip-manager for the VIP. PGDG builds Postgres, libpq and pgBackRest for x86-64-v3 only, so the v2 nodes took AlmaLinux's own Postgres and a pgBackRest rebuilt from the PGDG source package. Failover on a hard power-off of the leader: about 28 s. pgBackRest over SSH (ML-KEM key exchange) with an encrypted repo, a point-in-time restore matched to the row
- **Step 3:** every service planned for production with fake data: AdGuard, Authentik, Vaultwarden on Patroni, Alloy to Prometheus, Flux, Kyverno, Trivy, Velero to Garage. Right after the install: 2687 / 2680 / 2345 MB used per node
- **Step 4:** 24 hours idle, average 3161 / 3009 / 2331 MB per node, 8.5 GB together

| Patroni test | Result | Write outage |
|---|---|---|
| Switchover | clean, new timeline | about 1.6 s |
| Hard power-off of the leader | replica promoted | about 28 s |
| Old leader back | `pg_rewind`, rejoined as replica | none |
| Watchdog (Patroni frozen) | VM reset after about 25 s | about 18 s |

- The apps fit in 4 GB nodes. The small hosts don't: pve-2 carries about 2.6 GB of its own plus the NetBird VM, a 4 GB node VM on top is over its 7.76 GB, and a Patroni VM next to it doesn't fit on pve-1 either
- That pushed Postgres into the cluster (CloudNativePG, below) and the node RAM question into round 9

## Round 9: kubeadm + CRI-O + Cilium on bootc nodes, with the real apps

Built with the [k8s-bootc](https://github.com/yaml-0x74696d/k8s-bootc) kit: an AlmaLinux 10 v2 bootc image with kubeadm v1.37.4 and CRI-O 1.37.5, three clones from a Proxmox template, then Ansible. On top the app set of the earlier steps: Authentik, Vaultwarden, AdGuard, Traefik, cert-manager, Velero, Flux, Trivy, Alloy and a three-instance CloudNativePG cluster.

| Node | Used, 24 h average | Peak |
|---|---|---|
| kube-1 | 2966 MB | 3271 MB |
| kube-2 | 2652 MB | 2755 MB |
| kube-3 | 3172 MB | 3428 MB |

- 22 h 35 min idle, no restarts, no OOM kills ([outputs/103](outputs/103-kit1-24h.txt))
- Same total as k3s with the same apps (step 4: 8.5 GB over three nodes), within about 0.3 GB
- kube-apiserver alone takes about 2.3 GB over the three nodes: every CRD (Cilium, CNPG, cert-manager, Flux, Trivy, Velero) adds to its watch cache. With 4 GB, kube-3 kept about 450 MB free, so kube-3, the big side on pve-3, gets 6 GB. kube-1 and kube-2 stay at 4 GB, the 8 GB hosts have no more room
- kube-bench runs the real kubeadm benchmark here: 62 pass, 13 fail, 56 warn ([outputs/101](outputs/101-kit1-apps.txt))
- A hard stop of kube-3: the API VIP was back after 16 s, Postgres kept serving

## Postgres: CloudNativePG failover and restore

Three CNPG instances, one per node, WAL and base backups to Garage through the Barman Cloud plugin. The test: one write per second through the `-rw` service, then a hard power-off of the primary's node.

| Run | Operator / plugin pods | Write outage |
|---|---|---|
| 1 | 1 / 1, the plugin on the dead node | about 6 min 15 s |
| 2 | 1 / 2, the operator on the dead node | no failover, the node came back after 2 min |
| 3 | 2 / 2, spread over the nodes | **81 s** |

- The operator stops all work, failover included, while it can't reach its backup plugin. Kubernetes only moves a pod off a dead node after 5 minutes, so one plugin pod in the wrong place costs those 5 minutes ([CNPG failover](https://github.com/cloudnative-pg/cloudnative-pg/blob/v1.31.0/docs/src/failover.md), [taint based evictions](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/#taint-based-evictions))
- With both spread, the 81 s are mostly Kubernetes noticing the node (40 to 50 s), the promotion itself takes under a second. Patroni on its own VMs did it in about 28 s
- DNS failed for 30 to 60 s whenever a CoreDNS pod sat on the dead node: the resolver waits 5 s per try and per search domain. NodeLocal DNSCache fixes that ([NodeLocal DNSCache](https://kubernetes.io/docs/tasks/administer-cluster/nodelocaldns/))
- The old primary came back as a replica about 2.5 min after its VM started
- Restore: a new cluster from Garage to a point 14 s after the run 3 failover. 204 rows, the last at 08:13:39.120337, identical to the source, across two timeline switches from a 31 h old base backup

## Roadblocks

Six things stopped the lab, five of them SELinux or firewalld. Details in [roadblocks.md](roadblocks.md).

1. kubeadm's control plane can't read its own files under SELinux enforcing: runs as `spc_t`, like OpenShift did ([kubeadm #107](https://github.com/kubernetes/kubeadm/issues/107), [Red Hat solution 4712431](https://access.redhat.com/solutions/4712431), [RKE2 SELinux](https://docs.rke2.io/security/selinux))
2. flannel's agent can't install its CNI binary: host plumbing gets `spc_t` too
3. local-path volumes: wrong label on the base dir, and MCS categories lock the next pod out. Fixed the way k3s does it ([container-selinux container.fc](https://github.com/containers/container-selinux/blob/main/container.fc), [k3s #10130](https://github.com/k3s-io/k3s/issues/10130))
4. The Calico operator can't read a file calico-node wrote, silently (`dontaudit`, only visible after `semodule -DB`): a file context for /var/lib/calico
5. A routed CNI vs firewalld: node to pod traffic on another node gets rejected between zones. A firewalld policy, or Cilium's eBPF host routing ([firewalld policies](https://firewalld.org/documentation/man-pages/firewalld.policies.html), [Cilium routing](https://docs.cilium.io/en/stable/network/concepts/routing/))
6. The k3s installer skips the SELinux label when the policy RPM is installed by hand: the binary can't start. Relabel before the first start, on every install and upgrade ([k3s SELinux support](https://docs.k3s.io/advanced#selinux-support), [k3s-selinux releases](https://github.com/k3s-io/k3s-selinux/releases))

## Decided on paper, and why

Full matrices in [decisions.md](decisions.md).

- **CRI-O without its own round:** the parts that matter (updates through dnf, version coupling) didn't need a measurement. Round 9 then ran it anyway, as part of the production stack
- **No trimmed Cilium:** turning off Hubble and Envoy saves about 150 MB, still 1.2 GB over k3s
- **No k3s + Cilium:** two update paths for an estimated 400 MB more
- **AlmaLinux over Debian:** Debian saves about 130 MB per node, AlmaLinux keeps SELinux enforcing and the Red Hat path
- **Later, on v3 hardware:** the same stack on Rocky 10 once it has a bootc base

## What it means for the homelab

ADR 0033 gets superseded by 0069: kubeadm + CRI-O + Cilium on AlmaLinux 10 v2 bootc nodes for tier 0 and 1. ADR 0070 puts Postgres on CloudNativePG. Rolled out in steps: fresh VMs, CNPG, the live services, IaC, then one node per PVE host. Before that: kube-3 at 6 GB (kube-1/2 stay at 4 GB), the CNPG operator and its backup plugin on two nodes each, NodeLocal DNSCache, and the minor upgrade by image switch tested once CRI-O 1.38 is out.

## Files

- [guide.md](guide.md): rebuild the lab step by step
- [log.md](log.md): every command and its output, in order
- [roadblocks.md](roadblocks.md), [decisions.md](decisions.md)
- [results.csv](results.csv): the raw numbers per node and round
- [configs/](configs/): the files the guide uses

## Sources

- [Proxmox VE: Software-Defined Network](https://pve.proxmox.com/pve-docs/chapter-pvesdn.html)
- [k3s: HA with embedded etcd](https://docs.k3s.io/datastore/ha-embedded), [requirements](https://docs.k3s.io/installation/requirements), [network options](https://docs.k3s.io/networking/basic-network-options)
- [kube-vip on k3s](https://kube-vip.io/docs/usage/k3s/)
- [Calico requirements](https://docs.tigera.io/calico/latest/getting-started/kubernetes/requirements), [Cilium kube-proxy replacement](https://docs.cilium.io/en/stable/network/kubernetes/kubeproxy-free/), [Cilium L2 announcements](https://docs.cilium.io/en/stable/network/l2-announcements/)
- [AlmaLinux 10 (x86-64-v2 build)](https://almalinux.org/blog/2025-05-27-welcoming-almalinux-10/), [Rocky Linux 10 release notes (x86-64-v3 baseline)](https://docs.rockylinux.org/release_notes/10_0/)
