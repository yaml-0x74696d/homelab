# Decisions

What the lab decided, in the order it came up, and the three CNI and distribution matrices behind them. The numbers are in [README.md](README.md#results), the trail in [log.md](log.md).

## The rounds

The same 3 VMs and the same tests every round. Between rounds `kubeadm reset -f` (or `k3s-uninstall.sh`), the VMs stay. reset leaves things behind, so after it: `rm -f /etc/cni/net.d/*` (the old CNI config, the next CNI would pick it up), `sudo sh -c 'rm -rf /var/log/pods/*'` (root-only dir, the glob has to be expanded by root; identical static pod manifests get the same pod UID, the kubelet counts the old log files as restarts), then reboot (drops the CNI interfaces and kube-proxy's rules). Kept: OS, containerd, the kubeadm packages, firewalld, /etc/kubeadm/patches, /opt/local-path-provisioner with its label. A reboot from inside the guest doesn't apply pending Proxmox changes, `qm reboot` does.

| Round | CRI | CNI | Why this one |
|---|---|---|---|
| 1 | containerd | flannel | the baseline, closest to k3s |
| 2 | containerd | Calico | the common choice in companies, NetworkPolicies of its own |
| 3 | containerd | Cilium | eBPF, Hubble, policies up to HTTP, often in job ads |
| 4 | CRI-O | the winner of 1 to 3 | the runtime OpenShift uses. **Decided on paper, tested only if kubeadm wins**: the decision-relevant parts (update path via dnf, version coupling) don't need a round, RAM is likely noise. k3s ships its own containerd |
| 5 | k3s (containerd + flannel inside) | | the comparison with the packaged distribution |
| 6 | the winner | | one `kubeadm upgrade` (or k3s upgrade), as on the CKA. **Done with k3s**: reinstalled on v1.36.7+k3s1, upgraded by hand to v1.37.3+k3s1 node by node, minor upgrade like production's yearly one |
| 7 | the winner on Debian 13 | | the OS comparison: idle RAM and effort vs AlmaLinux, decides the production OS |

## Decisions taken

**Node OS: AlmaLinux 10 (x86_64_v2 build) for the lab, production OS decided by measurement** (2026-12-12). The production nodes have to run on pve-1 and pve-2, and their CPUs only reach x86-64-v2. Rocky 10 and RHEL 10 need x86-64-v3, so they don't boot there. Rocky 9 runs, but its active support ends on 31 May 2027 (security fixes until 2032), so a cluster built in 2027 would start on an OS in maintenance mode. That leaves AlmaLinux 10, which ships an extra x86_64_v2 build with security updates for its full life, and Debian 13, which runs on v2 anyway. The lab runs on AlmaLinux 10 v2: Kubernetes with SELinux enforcing and firewalld is the harder path and the one OpenShift and Red Hat jobs expect. A last round puts the winning setup on Debian 13 (template 9002) and measures the idle RAM next to Alma. Production then gets Debian 13 if the RAM saving on the 8 GB nodes is worth leaving the Red Hat path, otherwise AlmaLinux 10 v2 (a third distro next to Debian and Rocky). The lab was first cloned from the Rocky 9 template and moved to Alma before the first upgrade.

**No workers.** Every node runs the control plane and apps, kubeadm's control plane taint gets removed. Same shape as k3s servers and as production will be. Careful: `taints: []` in the InitConfiguration only covers the init node. The joining control plane nodes need it in a JoinConfiguration, or the taint removed afterwards (`kubectl taint nodes kube-2 kube-3 node-role.kubernetes.io/control-plane:NoSchedule-`). The lab missed this at first, so every app pod ran on kube-1 until Part 6. From round 2 on the joins use `configs/node/join.yaml` (JoinConfiguration with `taints: []`, filled on the node by `configs/node/join-node.sh` from a token + certificate key piped from kube-1), tested in round 2: no taint, no hand fix.

**Traefik with 3 replicas, one per node** (2026-12-12). Traefik is the way in for every app, so one replica makes its node a single point of failure for the whole Ingress. 2 replicas already survive any single node loss (3 nodes only survive one anyway, etcd quorum), but 3, one per node, means the VIP's node always has a local Traefik (no extra hop through the overlay) and keeps `externalTrafficPolicy: Local` possible, which is what shows the real client IP instead of a node IP (access logs, allowlists, crowdsec later). Cost: two more pods, about 40-60 MB each, in every round alike. Deployment with a spread constraint rather than a DaemonSet, the same pattern as whoami. The spread is hard (`DoNotSchedule`), counts only the current rollout's pods (`matchLabelKeys: [pod-template-hash]`) and ignores tainted nodes (`nodeTaintsPolicy: Honor`), decided after a soft `ScheduleAnyway` rule left kube-1 empty on a rollout restart: the soft rule counted the old pods being replaced and lost against the scheduler's preference for less loaded nodes. `externalTrafficPolicy` stays `Cluster` for now.

**Test app: whoami in every round, the real workload once** (2026-12-12). `traefik/whoami` with 3 replicas is the same in every round, so differences in the numbers come only from the runtime and the CNI, and it answers with its pod name and IP, so load balancing and failover are visible with curl. nginx was out (every replica answers the same), podinfo too (more RAM noise), and the real workload per round too (noise from caches and databases, six times the effort, secrets and a second DNS server in the lab). The real workload runs once on the winner in Part 9.

**kubeadm first, k3s as the comparison.** kubeadm is what the CKA tests and closer to OpenShift, k3s is the packaged option. Both get measured on the same VMs.

**SELinux stays enforcing, host plumbing runs as `spc_t`** (2026-12-12). The control plane static pods, kube-vip and the CNI agent get `spc_t` (kubeadm patches, manifest securityContext), app pods stay `container_t`, nothing goes permissive. Same idea as OpenShift. Own confined types per component, the way RKE2 does it, come later as a learning step. See roadblocks 1 and 2.

**local-path storage the k3s way** (2026-12-12). The base dir carries the label container-selinux already defines (`container_file_t`), the helper pod stays `container_t` with the full category range `s0-s0:c0.c1023`, so volume dirs are usable by any pod and can be cleaned up. See roadblock 3.

**Kubelet serving certs from the cluster CA** (2026-12-12). `serverTLSBootstrap: true`, the CSRs get checked and approved by hand, metrics-server verifies the kubelets. Not `--kubelet-insecure-tls`. Cost: approve again at every renewal (yearly), or add an approver later.

**Traefik gets its own LoadBalancer IP, set by hand** (2026-12-12). kube-vip runs in services mode as well and announces `10.10.0.20` for Traefik's `type: LoadBalancer` Service, set with the `kube-vip.io/loadbalancerIPs` annotation. The API (VIP `10.10.0.10`) and the apps stay on separate IPs, like production should. Not hostPort on the control plane VIP: that mixes API and app traffic on one IP. Not kube-vip-cloud-provider with an IP range: one more component in the RAM numbers for a single IP, and DNS wants a fixed IP anyway. Revisit when more than two or three LoadBalancers exist. Known either way: the IP sits in the lab /24 (LAN devices without a client route hit the redirect hairpin), and with `externalTrafficPolicy: Cluster` Traefik sees node IPs instead of client IPs.

**Calico in round 2: Tigera operator, VXLANCrossSubnet, nftables dataplane** (2026-12-12). Rule: configure each CNI the way that's best for it, not the way closest to flannel, because the winner goes to production as tested. Operator: Calico's documented default, upgrades through one version bump. VXLANCrossSubnet: Calico's own default, plain routing on one L2, a tunnel only across subnets, no BGP (BGP gets its look in the Cilium round). nftables: native on Alma 10 like firewalld, GA since Calico 3.31. kube-proxy goes to nftables mode as well (`KubeProxyConfiguration mode: nftables` in cluster.yaml), so one framework on the node. Not eBPF here: enterprises take eBPF mostly through Cilium, so round 2 tests Calico as it's mostly run and round 3 tests eBPF as it's mostly run. Full matrix with scores: decisions/round2-calico.md.

**firewalld node-to-pod policy, for now** (2026-12-12). A firewalld policy `node-to-pod` (ingress zone kube → egress ANY, accept only destination 10.42.0.0/16) lets the nodes reach pods on other nodes when the CNI routes without a tunnel (roadblock 5). Not cali+ in zone kube (works, but hard to see why), not VXLAN always (undoes the CrossSubnet decision), not firewalld off (node protection gone until CNI host policies exist). **Revisit once the production stack is picked**: firewalld next to the CNI, or the CNI's own host policies.

**No trimmed-Cilium run, no k3s + Cilium round** (2026-12-13). After round 5, k3s + flannel used 3478 MB with enforced NetworkPolicies vs kubeadm + Cilium 4888 MB. Trimming Cilium (Hubble off, Envoy back into the agent, 1 operator replica) saves about 150 MB, still about 1.2 GB over k3s, so the run can't change the verdict. k3s + Cilium (k3s with `flannel-backend: none`, Cilium as CNI) dropped too: two update paths (k3s binary + Cilium chart), estimated ~+400 MB over k3s + flannel. CV value comes from the documented study and the CKA, not from the production stack.

**Superseded 2026-12-16, see below.** ~~**Production: k3s on AlmaLinux 10 v2 with k3s-selinux from the testing channel** (2026-12-13). Measured in rounds 5-7: k3s is the lightest stack that enforces NetworkPolicies, upgrades are one binary per node. Alma over Debian (−130 MB/node on Debian) for the Red Hat path and SELinux enforcing. The testing-channel policy is the known cost: pinned RPM, signature check against Rancher's testing key, every new build tried in the lab first, relabel step on install and upgrade (roadblock 6). The issue tracker has two user reports of el10 working (k3s-selinux #78), no stable date from Rancher. **Later, with v3-capable hardware:** kubeadm + Cilium on Rocky 10, the learning path towards the CKA and enterprise setups.~~
**Rollout order**: fresh Alma 10 VMs on pve-3 → the Patroni setup → the live services → check everything works and the RAM fits → convert to IaC → work out moving things around → deploy across all 3 nodes. First: finish the RKE2 RAM run (round 8) and write the docs for the study.

**Production: kubeadm + CRI-O + Cilium on AlmaLinux 10 v2 bootc nodes, Postgres on CloudNativePG** (2026-12-16/17). The kit run (round 9) came within ~0.3 GB of k3s for the same apps, so the RAM argument for k3s is gone. No testing-channel SELinux policy, every binary from signed dnf repos into the bootc image, upgrades as a new image plus `kubeadm upgrade`, and the upstream path (CKA, CRI-O is OpenShift's runtime). CloudNativePG over Patroni VMs: no extra VMs or second etcd on the 8 GB hosts, failover 81 s and an exact point-in-time restore in the lab. The rollout order stays, with CNPG in place of the Patroni step.

## decision matrix: Calico in round 2

2026-12-12. Calico v3.33.1 on the round 1 setup (kubeadm 1.37.4, containerd 2.4.3, AlmaLinux 10.3 with SELinux enforcing + firewalld, kube-vip for the API VIP and LoadBalancer IPs, Traefik ×3). Tim's rule for this round: pick what's best for Calico, not what's closest to flannel, because if Calico wins, production takes the best method. Scores: ++ strong, + fine, o neutral, - weak, -- bad.

### install method

| | Tigera operator | plain manifest (calico.yaml) |
|---|---|---|
| upstream recommendation | ++ the documented default | - "legacy" path in the docs |
| upgrades | ++ change the operator version, it rolls Calico | o re-apply a big manifest by hand |
| config | + one `Installation` object, validated by CRDs | o env vars in a DaemonSet |
| RAM | - one more pod (the operator) | + nothing extra |
| learning | ++ the operator pattern again (CNPG, cert-manager later) | o |

**Decided: operator.**

### encapsulation (how pod packets cross between nodes)

| | VXLANCrossSubnet | none + BGP | VXLAN always | IPIP |
|---|---|---|---|---|
| speed on one L2 | ++ plain routing, no wrapping | ++ plain routing | - wraps every packet | - wraps every packet |
| nodes in different subnets | ++ wraps only there | -- breaks | ++ | + |
| extra parts | ++ none, Felix programs the routes | - BIRD daemon, port 179 | ++ none | o BIRD |
| firewalld | + 4789/udp only across subnets | o 179/tcp | o 4789/udp | o protocol 4 |
| upstream | ++ Calico's own default (sample Installation) | + classic data centre setup, peering with real routers | o | - older |

**Decided: VXLANCrossSubnet.** BGP gets its turn in the Cilium round.

### dataplane (who programs the packet rules)

| | iptables | nftables | eBPF |
|---|---|---|---|
| fit with Alma 10 + firewalld | o iptables-nft compatibility layer | ++ native, same framework as firewalld (own tables) | - bypasses iptables/nftables, so also firewalld, for pod traffic |
| kube-proxy | o stays (iptables mode) | + stays, switched to nftables mode (one line in cluster.yaml) | ++ replaced, the operator turns it off (`kubeProxyManagement: Enabled`) |
| client source IP at Traefik | - lost with `externalTrafficPolicy: Cluster` | - same | ++ kept (Calico eBPF NAT) |
| performance | o fine at our size | + | ++ best, lowest CPU per packet |
| debugging | ++ iptables-save, every tutorial | + nft list ruleset, fewer tutorials | - bpftool / calico-bpf, few people know it |
| maturity | ++ the oldest, default | o GA since v3.31 | + production use for years, Tigera's push |
| comparison with round 3 (Cilium) | - different dataplane | - different | ++ eBPF vs eBPF, like for like |
| enterprise pattern | "don't rock the boat", most existing clusters | nobody standard yet | new platforms, cloud direction |

### what eBPF costs

- **RAM:** kube-proxy goes away (about 20-30 MB per node), calico-node gets BPF maps instead (conntrack, NAT, routes), charged to its cgroup. Expected roughly a wash, measured in this round
- **operations:** no iptables rules to read. Debugging needs `bpftool` or Calico's BPF tooling, and most forum answers assume iptables
- **firewalld:** pod traffic no longer passes the iptables/nftables hooks where firewalld lives. Node firewalling in that model is Calico's job (host endpoints + GlobalNetworkPolicy). If firewalld and Calico clash, that's roadblock 4 and a production data point: firewalld or CNI policies on the nodes
- **API access:** without kube-proxy, Calico must reach the API server directly. `bpfNetworkBootstrap: Enabled` lets the operator find it through the kubernetes Service endpoints
- **kernel coupling:** eBPF features follow the kernel. Alma 10's 6.12 is far above Calico's minimum, but a kernel update is now also a dataplane update
- **feature gaps:** a few features behave differently in eBPF mode, see Calico's eBPF limitations page before production
- **reversible:** the dataplane can be switched later (the operator re-renders Calico), so it isn't a one-way door

### the enterprise view

- installed base: iptables, routed with BGP and often peered with the data centre routers (Calico's classic strength)
- direction: eBPF (GKE and AKS run eBPF via Cilium, Tigera pushes eBPF)
- node firewalling in Kubernetes shops is usually the CNI's job, not firewalld (Calico's and k3s's docs both ask to disable firewalld, OpenShift nodes don't run it). firewalld on the nodes is a Red Hat server habit, not a Kubernetes pattern

### who adopts eBPF

Enterprises adopt eBPF mostly **through Cilium** (GKE Dataplane V2, AKS powered by Cilium, CNCF graduated), not through Calico's eBPF mode: most Calico installations stay on the classic dataplane. Calico's market strength is mature classic networking (iptables/nftables, BGP, policies). So round 2 tests Calico the way it's run, and round 3 tests eBPF the way it's run (Cilium): two worlds, classic vs eBPF.

**Decided: nftables** for Calico, eBPF in the Cilium round. kube-proxy goes to nftables mode as well, so node, firewalld, kube-proxy and Calico all use one framework. The client-IP question moves to round 3.

### sources

- Calico v3.33.1 manifests: `operator-crds.yaml` (field docs for linuxDataplane, bpfNetworkBootstrap, kubeProxyManagement, clusterRoutingMode), `custom-resources.yaml` (the sample Installation): https://github.com/projectcalico/calico/tree/v3.33.1/manifests
- [Calico system requirements](https://docs.tigera.io/calico/latest/getting-started/kubernetes/requirements) (ports, firewalld note)
- [Calico: about eBPF](https://docs.tigera.io/calico/latest/about/about-ebpf), [Enabling the eBPF data plane](https://docs.tigera.io/calico/latest/operations/ebpf/enabling-ebpf), [Install in eBPF mode](https://docs.tigera.io/calico/latest/operations/ebpf/install)
- [What's new in Calico v3.31: eBPF, NFTables and more](https://www.tigera.io/?p=64384) (nftables GA, kubeProxyManagement, bpfNetworkBootstrap)
- [Calico troubleshooting: NetworkManager](https://docs.tigera.io/calico/latest/operations/troubleshoot/troubleshooting#configure-networkmanager)
- RAM figures for kube-proxy and the BPF maps are estimates, the round measures them

## decision matrix: Cilium in round 3

2026-12-12. Cilium v1.20.5 (cilium CLI v0.20.3) on the same base as rounds 1 and 2: kubeadm 1.37.4, containerd 2.4.3, AlmaLinux 10.3 v2 with SELinux enforcing and firewalld, kube-vip for the API VIP. Tim's rule from round 2 still holds: configure Cilium the way that's best for Cilium. Round 3 is the eBPF round (Calico stayed classic on nftables). Scores: ++ strong, + fine, o neutral, - weak, -- bad.

Facts from the v1.20.5 Helm chart (values.yaml): the agent runs **not privileged but with `seLinuxOptions.type: spc_t`** and a capability list by default (so roadblock 2 shouldn't happen), `kubeProxyReplacement: "false"`, `routingMode` default tunnel (VXLAN 8472/udp), `ipam.mode: cluster-pool` with `10.0.0.0/8` (has to change to our 10.42.0.0/16), `l2announcements`, `bgpControlPlane` and `hostFirewall` off.

### 1. install method

| | Helm chart + values file | cilium CLI install |
|---|---|---|
| repeatable | ++ one values file in configs/, like Traefik | + flags, it runs Helm underneath |
| GitOps later (Flux) | ++ the same chart and values | - has to be translated |
| status + tests | o | ++ `cilium status`, `cilium connectivity test` |

suggested: **install with Helm, use the CLI for status and the connectivity test** (both on ctl-0).

### 2. kube-proxy replacement

| | full replacement (eBPF) | keep kube-proxy |
|---|---|---|
| point of the round | ++ eBPF does services, the thing being tested | -- eBPF only for pods, half the test |
| client IP at Traefik | + possible, but **measured: not by default** (1 in 3 requests, only when the local Traefik answers). Needs DSR or `externalTrafficPolicy: Local` | - lost with Cluster |
| install | o `kubeadm init --skip-phases=addon/kube-proxy`, Cilium needs `k8sServiceHost: 10.10.0.10` + port | ++ nothing changes |
| firewalld | - service traffic no longer passes netfilter, firewalld sees less | + same as before |
| CKA | o the exam assumes kube-proxy exists, but the concept is the same | + |

suggested: **full replacement**.

### 3. routing between nodes

| | native routing + autoDirectNodeRoutes | tunnel (VXLAN, Cilium's default) |
|---|---|---|
| speed on one L2 | ++ no wrapping (like Calico's CrossSubnet in round 2) | o wraps every packet |
| nodes in different subnets | - needs routes or BGP | ++ works anywhere |
| firewalld | ? node → remote pod without a tunnel is what hit roadblock 5. With eBPF host routing it may bypass netfilter, to be seen | + 8472/udp only |
| comparable with round 2 | ++ Calico also routed natively | - |

suggested: **native routing** (`routingMode: native`, `ipv4NativeRoutingCIDR: 10.42.0.0/16`, `autoDirectNodeRoutes: true`).

### 4. LoadBalancer IPs (Traefik's .20) and BGP

| | kube-vip services mode (as rounds 1-2) | Cilium LB IPAM + L2 announcements | Cilium BGP control plane |
|---|---|---|---|
| how .20 gets announced | ARP from the kube-vip leader | ARP from a Cilium agent (lease per service) | BGP route to a peer router |
| components | kube-vip stays for API + services | kube-vip only for the API VIP, Cilium does the rest | same, plus a BGP peer |
| peer needed | no | no | **yes**: the home router can't speak BGP, the lab would need FRR (on pve-3 or a VM) as the peer, and the LAN still learns .20 only through that |
| comparable with rounds 1-2 | ++ same | o one variable more | - two more |
| real-world value | o | + the usual homelab/bare-metal answer | ++ the data centre answer, CV, but lab-only here |

suggested: **L2 announcements** for .20 (Cilium's own way, kube-vip keeps only the API VIP), BGP as a separate experiment at the end of the round if Tim wants it (FRR peer on pve-3), not part of the measured setup.

### 5. IPAM

| | cluster-pool (Cilium default) | kubernetes (kubeadm's podCIDR per node) |
|---|---|---|
| default | ++ | o |
| pod range | own CRD (CiliumNode), set to 10.42.0.0/16, /24 per node | from kubeadm's podSubnet, like flannel |

suggested: **cluster-pool** with `clusterPoolIPv4PodCIDRList: [10.42.0.0/16]`, mask 24.

### 6. Hubble

On (relay + UI): the counterpart to Calico's Goldmane + Whisker, which were measured in round 2. Without it the RAM comparison favours Cilium unfairly.

### 7. firewalld after Calico

- 5473/tcp (Typha) out, 8472/udp only if tunnel mode, 4240/tcp (health checks between agents) + 4244/tcp (Hubble relay → agents) in
- the `node-to-pod` policy (roadblock 5): **remove for the round**, so the data shows whether Cilium hits the same wall or bypasses it. Put back if needed
- Cilium's own `hostFirewall` (replaces firewalld with eBPF host policies): off, firewalld stays the node firewall for comparability (the revisit after the lab covers it)
- left in place, harmless: the NetworkManager drop-in for cali* interfaces, the /var/lib/calico label rule

### sources

- Cilium v1.20.5 Helm values: https://github.com/cilium/cilium/blob/v1.20.5/install/kubernetes/cilium/values.yaml
- [kube-proxy replacement](https://docs.cilium.io/en/stable/network/kubernetes/kubeproxy-free/)
- [routing (native vs encapsulation)](https://docs.cilium.io/en/stable/network/concepts/routing/)
- [L2 announcements](https://docs.cilium.io/en/stable/network/l2-announcements/), [LB IPAM](https://docs.cilium.io/en/stable/network/lb-ipam/)
- [BGP control plane](https://docs.cilium.io/en/stable/network/bgp-control-plane/bgp-control-plane/)
- [system requirements (ports)](https://docs.cilium.io/en/stable/operations/system_requirements/)

**Decided:** see the log.

## decision matrix: k3s in round 5

2026-12-12. k3s on the same three AlmaLinux 10.3 v2 VMs (SELinux enforcing, firewalld), after rounds 1-3 with kubeadm. Round 4 (CRI-O) is decided on paper and only tested if kubeadm wins. Rule as before: configure k3s the way that's best for k3s, but keep the apps (Traefik ×3, whoami ×3) the same so the numbers compare.

Facts (GitHub API, 2026-12-12):
- k3s stable is **v1.37.3+k3s1**, v1.37.4 exists only as rc3. One patch behind kubeadm's 1.37.4, same minor
- **k3s-selinux for EL10 is only in the testing channel**: k3s-selinux-1.7-5.el10 (release v1.7.testing.5, 2026-10-28). The stable channel (v1.6.stable.1, 2024) has el7/8/9 only
- k3s ships: containerd, flannel (VXLAN), kube-router's network policy controller, CoreDNS, Traefik, servicelb (klipper), local-path, metrics-server, embedded etcd for HA

### 1. SELinux

| | k3s-selinux 1.7 from the testing channel (el10) | the el9 RPM on el10 | no k3s-selinux |
|---|---|---|---|
| fits EL10 | ++ built for it | - built against el9's container-selinux, may not install or may mislabel | -- |
| support | o "testing" | - | -- |
| what happens | k3s's paths get proper labels (k3s_data_t etc.), k3s runs with `selinux: true` | unknown | k3s with `selinux: true` fails or runs mislabelled, the only clean way would be permissive, which the lab rules out |

suggested: **testing el10 RPM**, installed by hand before k3s (install script with `INSTALL_K3S_SKIP_SELINUX_RPM=true`, so it doesn't try the stable repo). A real data point: "k3s on EL10 with SELinux = testing-channel policy today".

### 2. install method

| | install script (get.k3s.io) + /etc/rancher/k3s/config.yaml | binary by hand + own systemd unit |
|---|---|---|
| upstream way | ++ documented default | o |
| declarative | + every flag in config.yaml | + |
| pinned version | + `INSTALL_K3S_VERSION=v1.37.3+k3s1` | + |
| what it adds | binary, systemd unit, k3s-uninstall.sh, kubectl/crictl symlinks | nothing extra |

suggested: **install script, pinned version, settings in config.yaml** (no flags on the command line).

### 3. bundled parts

| part | keep | replace | suggested |
|---|---|---|---|
| containerd | k3s's own (updated with k3s) | - | keep. System containerd + kubelet get **stopped and disabled** for the round, else two runtimes run side by side and the RAM number is wrong |
| flannel + kube-router policies | the default (VXLAN) | - | keep: this is the point of the round, flannel with enforced policies |
| Traefik | k3s's chart (configured through HelmChartConfig) | our Helm chart 43.2.0 + values | **replace** (`disable: traefik`): same chart, version and values as rounds 1-3, numbers compare |
| servicelb (klipper) | DaemonSet with hostPort per LB service | kube-vip services mode, like round 1 | **replace** (`disable: servicelb`): klipper binds 80/443 on every node, not one IP; kube-vip is what production plans |
| local-path | k3s's own (already the "k3s way" for SELinux) | our manifest | **keep**: the k3s way is exactly what we copied in roadblock 3 |
| metrics-server | k3s's own | ours | **keep** |
| CoreDNS | k3s's own | - | keep |

### 4. HA and the VIP

- embedded etcd: kube-1 `cluster-init: true`, kube-2/3 `server: https://10.10.0.10:6443` + the shared token
- `tls-san: [10.10.0.10]` so the API cert covers the VIP
- kube-vip as a static pod from `/var/lib/rancher/k3s/agent/pod-manifests/` (k3s's static pod dir), same manifest as round 1 but with k3s's kubeconfig path (`/etc/rancher/k3s/k3s.yaml`). svc_enable stays on for .20 (servicelb is off)
- no spc_t patches needed for the control plane: in k3s, the API server, scheduler, controller-manager and etcd run inside the k3s process (`k3s_t`/`container_runtime_t` domain from k3s-selinux), not as pods. kube-vip still needs spc_t (as in round 1)
- the join token goes node to node like the kubeadm ones, never through chat

### 5. node prep

- stop + disable `kubelet` and `containerd` (kept installed for the CRI-O / kubeadm fallback)
- firewalld zone kube: 8472/udp back in (flannel VXLAN), 4240/4244 out. 6443, 2379-2380, 10250 stay. Pod + service CIDRs are already in the trusted zone (k3s's docs ask for exactly that if firewalld stays on)
- teardown of round 3 as usual (reset, CNI config, /var/log/pods, reboot clears the Cilium BPF programs and interfaces)

### sources

- k3s releases: https://github.com/k3s-io/k3s/releases
- k3s-selinux releases: https://github.com/k3s-io/k3s-selinux/releases
- [k3s SELinux support](https://docs.k3s.io/advanced#selinux-support)
- [k3s requirements (firewalld)](https://docs.k3s.io/installation/requirements)
- [k3s configuration file](https://docs.k3s.io/installation/configuration#configuration-file)
- [k3s HA embedded etcd](https://docs.k3s.io/datastore/ha-embedded)
- [k3s packaged components / disabling](https://docs.k3s.io/installation/packaged-components)
- [k3s network options (flannel, network policy)](https://docs.k3s.io/networking/basic-network-options)
- [kube-vip on k3s](https://kube-vip.io/docs/usage/k3s/)

**Decided:** see the log.
