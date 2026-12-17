# 69. Kubernetes with kubeadm, CRI-O and Cilium on bootc nodes

Status: Proposed

Touches: host:build

## Context

- [0033](0033-no-kubernetes.md) said no Kubernetes: a k3s server needs 2 GB and the 8 GB nodes had ~0.5 GB free
- The HA redesign wants tier 0 and 1 to keep running when one PVE node dies, Podman quadlets on fixed hosts can't do that
- A lab on pve-3 (December 2026, 3 VMs with 2 vCPU and 4 GB each, AlmaLinux 10 v2, SELinux enforcing) measured kubeadm with flannel, Calico and Cilium, k3s on AlmaLinux and Debian, and RKE2. Study: `docs/labs/k8s/`
- k3s won the first pick on RAM. A second run with kubeadm + CRI-O + Cilium on bootc nodes and the full app set (Authentik, Vaultwarden, AdGuard, Traefik, CNPG, observability) came within ~0.3 GB of k3s for the same apps, the 24 h idle total was the same
- pve-1 and pve-2 stop at x86-64-v2, so the nodes run the AlmaLinux 10 v2 build

- Alternatives:
  - k3s on AlmaLinux 10 (why not: on EL10 its SELinux policy only exists in Rancher's testing channel, and every install and upgrade needs a relabel step)
  - RKE2 (why not: ~5.2 GB idle for three nodes, the heaviest stack measured)
  - kubeadm with Calico (why not: heaviest kubeadm option, and its operator needed an extra SELinux file context)
  - kubeadm with flannel (why not: doesn't enforce NetworkPolicies)
  - Keep [0033](0033-no-kubernetes.md) (why not: a dead node keeps its apps down until a PBS restore)
- Why: same RAM as k3s, every binary from signed dnf repos into one image, upgrades as a new image, and it's the upstream path (CKA, CRI-O is OpenShift's runtime)

## Decision

The setup:
- Three nodes, one per PVE node, every node control plane and worker (no taint)
- kubeadm with stacked etcd, CRI-O, Cilium as CNI and kube-proxy replacement, kube-vip for the API VIP
- Node OS: an own bootc image on AlmaLinux 10 v2 (`bootc/k8s-node/`), packages and static hardening in the image, the base roles only write `/etc`
- SELinux enforcing, host plumbing (control plane static pods, kube-vip, the CNI agent) runs as `spc_t`
- firewalld stays on, the cluster ports sit in their own zone for the node subnet
- Inventory group `k8s_nodes`, the nodes skip the `update` and `node_reboot` roles

How it runs:
1. build builds the image and pushes it to its lab registry
2. A new node boots the image from a qcow2, tofu and cloud-init give it its address
3. Ansible joins it with kubeadm and runs the base roles
4. Upgrades: a new image per Kubernetes minor, one node at a time, control plane first, `kubeadm upgrade` before the new kubelet boots, `bootc rollback` if it goes wrong

- Enforced by: the image is the only way packages reach a node (`/usr` is read-only)

## Consequences

- Easier: apps move off a dead node by themselves
- Easier: one image carries OS, runtime and Kubernetes, rollback is a reboot

- Harder: an image build per Kubernetes minor, and CRI-O ships its minor some days after Kubernetes
- Harder: the CNPG operator, its Barman plugin and CoreDNS need replicas spread over the nodes, the lab showed a single pod on a dead node blocks the failover

- Accepted: ~3 GB per node for the platform and apps. kube-1 and kube-2 stay at 4 GB on the 8 GB hosts, kube-3 on pve-3 gets 6 GB and the heavy single pods
- Accepted: a dead node is noticed after ~40-50 s, failover isn't instant

- Later: the same stack on v3 hardware, Rocky 10 once it has a bootc base

- Related: [0021](0021-podman-quadlets.md) (tier 2 stays on quadlets), [0033](0033-no-kubernetes.md) (superseded once this is built), [0068](0068-build-box-as-a-nixos-vm.md) (image builds), [0070](0070-cloudnativepg-for-postgres.md) (Postgres)
