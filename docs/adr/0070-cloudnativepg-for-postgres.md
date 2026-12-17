# 70. CloudNativePG for Postgres in the cluster

Status: Proposed

Touches: none

## Context

- Authentik and Vaultwarden need Postgres that survives a dead node ([0069](0069-kubeadm-cri-o-and-cilium-on-bootc-nodes.md))
- The lab tested Patroni on 3 VMs (pgBackRest, ~28 s failover on a hard power-off) and CloudNativePG 1.31.0 on the kubeadm cluster (Barman Cloud plugin to Garage)
- pve-1 and pve-2 have 8 GB, a 6 GB node VM leaves little room for another VM
- PGDG builds Postgres and pgBackRest for x86-64-v3 only, the v2 nodes needed self-built packages for Patroni

- Alternatives:
  - Patroni VMs (why not: 3 more VMs and OSes, a second etcd, ~1.85 GB RAM, the v2 package workarounds)
  - Patroni as host services on the nodes (why not: Postgres in the node image, every minor update a node reboot, no RAM limit next to the kubelet)
  - Zalando operator (why not: WAL-G instead of a tested tool, older image base)
  - Crunchy PGO (why not: the image license is unclear for this use)
  - One Postgres without HA (why not: a dead node stops every app until the restore)
- Why: no extra VMs on the 8 GB hosts, and the lab proved both failover and restore

## Decision

The setup:
- CloudNativePG operator, 3 instances per cluster, required anti-affinity, one per node, local-path volumes
- Backups: Barman Cloud plugin to Garage, WAL archived continuously, base backups on a schedule, point-in-time restore into a new cluster
- The operator and the Barman plugin run 2 replicas each with required anti-affinity on the hostname

How a failure runs:
1. Kubernetes marks the node NotReady (~40-50 s)
2. The operator promotes the most current replica, `-rw` follows it
3. The old primary rejoins as a replica when its node is back, no failback

- Enforced by: the anti-affinity rules, the operator refuses to reconcile without its plugin

## Consequences

- Easier: no Postgres VMs or OSes to patch, the instances get RAM limits like every pod
- Easier: PgBouncer, metrics and TLS between instances come with the operator

- Harder: Postgres is down when the Kubernetes API is badly broken
- Harder: Barman instead of pgBackRest, the restore drill has to be repeated with it

- Accepted: 81 s write outage on a hard node loss in the lab, Patroni VMs managed ~28 s
- Accepted: async replication, the last commits before a hard primary crash can be lost

- Later: shared cluster vs one per app, sync replication, the leader on kube-3

- Related: [0013](0013-pbs-file-level-backups.md) (backups), [0069](0069-kubeadm-cri-o-and-cilium-on-bootc-nodes.md) (the cluster)
