#!/usr/bin/env bash
# step 1 prep on a fresh, upgraded alma 10 v2 node, before k3s. run as root
# base config, br_netfilter, k8s sysctls, firewalld zones as round 5, sudo path, k3s-selinux (testing, signature checked)
# needs in /tmp: node-files/, etc-modules-load.d-k8s.conf, etc-sysctl.d-99-k8s.conf
set -eu

# k3s-selinux has no stable el10 build, pinned testing build signed with rancher's testing key
RPM_URL=https://github.com/k3s-io/k3s-selinux/releases/download/v1.7.testing.5/k3s-selinux-1.7-5.el10.noarch.rpm
RPM_KEY=https://rpm-testing.rancher.io/public.key

bash /tmp/node-files/install.sh

# br_netfilter is in kernel-modules-extra on el10, the cloud image doesn't ship it
dnf -y -q install "kernel-modules-extra-$(uname -r)" firewalld
install -m 0644 /tmp/etc-modules-load.d-k8s.conf /etc/modules-load.d/k8s.conf
install -m 0644 /tmp/etc-sysctl.d-99-k8s.conf /etc/sysctl.d/99-k8s.conf
restorecon /etc/modules-load.d/k8s.conf /etc/sysctl.d/99-k8s.conf
modprobe -a overlay br_netfilter
sysctl -q --system

# same zones as round 5: kube = the node subnet, trusted = pods + services, public = api only
systemctl enable -q --now firewalld
f="firewall-cmd -q --permanent"
$f --new-zone=kube
$f --zone=kube --add-source=10.10.0.0/24
$f --zone=kube --add-service=ssh
$f --zone=kube --add-port={6443,2379-2380,10250,10257,10259}/tcp
# flannel vxlan between the nodes
$f --zone=kube --add-port=8472/udp
$f --zone=trusted --add-source=10.42.0.0/16 --add-source=10.43.0.0/16
$f --zone=public --add-port=6443/tcp
$f --zone=public --remove-service=cockpit --remove-service=dhcpv6-client
firewall-cmd -q --reload

# sudo k3s / crictl: /usr/local/bin into sudo's path, checked before it goes live
cat > /tmp/10-local-bin <<'EOF'
Defaults secure_path = /usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin
EOF
visudo -cqf /tmp/10-local-bin
install -m 0440 /tmp/10-local-bin /etc/sudoers.d/10-local-bin
restorecon /etc/sudoers.d/10-local-bin

# dnf skips gpgcheck for local files, so this check is the only one: stop if it fails
curl -fsSLo /tmp/k3s-selinux.rpm "$RPM_URL"
rpm --import "$RPM_KEY"
if ! rpm -K /tmp/k3s-selinux.rpm | grep -q "digests signatures OK"; then
  echo "$(hostname): k3s-selinux signature NOT OK, stopping"; exit 1
fi
dnf -y -q install /tmp/k3s-selinux.rpm

echo "$(hostname): prep done, $(rpm -q k3s-selinux), zones: $(firewall-cmd --get-active-zones | grep -v '^ ' | tr '\n' ' ')"
