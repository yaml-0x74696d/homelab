# Roadblocks

Six things stopped the lab. Five of them are SELinux or firewalld on an EL10 node, the sixth is the k3s installer on the same. Each one with the symptom, the cause and the fix the lab took. The full trail is in [log.md](log.md).

## 1. kubeadm vs SELinux enforcing

The control plane pods run as `container_t` and SELinux keeps them away from /etc/kubernetes and /var/lib/etcd, by design. Upstream kubeadm has no answer besides "permissive" ([kubeadm #107](https://www.github.com/kubernetes/kubeadm/issues/107), [#269](https://github.com/kubernetes/kubeadm/issues/269), [RH bug 1546160](https://bugzilla.redhat.com/show_bug.cgi?id=1546160)). Two documented ways out: run the control plane as `spc_t`, as OpenShift did ([Red Hat solution 4712431](https://access.redhat.com/solutions/4712431), [Red Hat Developers on spc_t](https://developers.redhat.com/articles/2025/04/11/my-advice-selinux-container-labeling)), or give it its own confined types, as RKE2 does to avoid spc_t ([RKE2 SELinux](https://docs.rke2.io/security/selinux)). The lab takes spc_t now (kubeadm patches + the kube-vip manifest), workloads stay `container_t`. Own types RKE2-style come later as a learning step.

## 2. The CNI's node agent vs SELinux

flannel's init container copies its CNI binary into /opt/cni/bin (`bin_t`) as `container_t` and gets denied. A CNI agent is host plumbing, so it runs as `spc_t` like the control plane (one securityContext block in the manifest). Calico and Cilium ship that setting themselves.

## 3. local-path volumes vs SELinux

The helper pod (`container_t`) can't create volume dirs in /opt/local-path-provisioner, which the kubelet created as `usr_t`. container-selinux already knows the path as `container_file_t`, it only needed a `restorecon`. Second layer, MCS: a dir made by one pod carries that pod's category pair and locks out the next. The fix follows k3s: the helper pod stays `container_t` with the full range `s0-s0:c0.c1023`, so new dirs get plain `s0` and teardown can delete any pod's files ([k3s #10130](https://github.com/k3s-io/k3s/issues/10130)).

## 4. The Calico operator vs SELinux

The tigera-operator runs unprivileged (`container_t`, user 10001) and mounts /var/lib/calico read-only to read the MTU calico-node wrote. calico-node is privileged (`spc_t`), its files get `container_var_lib_t` through a type transition, container_t may not read that. The denial is a `dontaudit` rule, so nothing in the audit log until `semodule -DB`. tigerastatus calico stays Degraded, networking works. Fix: `semanage fcontext` /var/lib/calico → `container_file_t` + restorecon on every node (`configs/node/calico-selinux.sh`), new files inherit it (checked on kube-2/3). Tigera ships a calico-selinux RPM for Calico Enterprise on RHEL 8/9, nothing found for open source on EL10.

## 5. A routed CNI vs firewalld

With VXLANCrossSubnet a node reaches a pod on another node without a tunnel, source = the node's own IP. The receiving node puts it in zone kube and has to forward it into a cali* interface (no zone → default zone public), and firewalld rejects forwarding between zones (`filter_FWD_kube_REJECT`). Pod → pod is fine (pod sources are in the trusted zone), so it shows up as metrics-server: APIService True but `Metrics API not available` (only the API server on the pod's node gets through). flannel never hit it: its host traffic left through flannel.1 with a 10.42 source. Fix for now: the firewalld policy `node-to-pod` (`configs/node/firewalld-node-to-pod.sh`), revisit with the production stack. Cilium (round 3) hit the same wall with its default legacy host routing (`OUT=cilium_host`), and got past it without a firewalld rule by turning on `bpf.masquerade: true`, which switches on eBPF host routing: the packet reaches the pod before netfilter's forward hook. Flip side: firewalld then doesn't filter traffic into pods at all.

## 6. The k3s installer vs SELinux on EL10

The k3s-selinux policy for EL10 only exists in Rancher's testing channel, so it gets installed by hand and the installer runs with `INSTALL_K3S_SKIP_SELINUX_RPM=true`. In install.sh that flag returns from `setup_selinux()` before the `chcon -t container_runtime_exec_t` on the binary, so `/usr/local/bin/k3s` keeps the `user_tmp_t` label from the download dir and systemd can't exec it (`Permission denied`, `Failed at step EXEC`). Fix: `INSTALL_K3S_SKIP_START=true`, `restorecon /usr/local/bin/k3s`, then start. Applies to every install and every upgrade (configs/round6/k3s-node.sh, k3s-upgrade.sh). Also: `k3s-uninstall.sh` removes k3s-selinux, and the installer would pick the el9 RPM on EL10.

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
