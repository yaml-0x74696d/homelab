# round 5 prep on each node: kubeadm round 3 out, k3s-selinux (el10, testing channel) in
# run as root, reboots at the end
set -u
kubeadm reset -f > /tmp/reset-r3.log 2>&1; echo "$(hostname) reset rc=$?"
rm -f /etc/cni/net.d/*
rm -rf /var/log/pods/* /var/log/containers/*
# k3s brings its own containerd + kubelet, two runtimes side by side would skew the ram numbers
systemctl disable --now kubelet containerd
f="firewall-cmd -q --permanent"
$f --zone=kube --remove-port=4240/tcp --remove-port=4244/tcp
$f --zone=kube --add-port=8472/udp   # flannel vxlan
firewall-cmd -q --reload
# k3s-selinux: el10 only in the testing channel, signed with rancher's testing key (c850f11b), not the stable one
# dnf skips gpgcheck for local files, so the check here is the only one: stop if it fails
rpm_url=https://github.com/k3s-io/k3s-selinux/releases/download/v1.7.testing.5/k3s-selinux-1.7-5.el10.noarch.rpm
curl -fsSLo /tmp/k3s-selinux.rpm "$rpm_url"
rpm --import https://rpm-testing.rancher.io/public.key
if ! rpm -K /tmp/k3s-selinux.rpm | grep -q "digests signatures OK"; then
  echo "$(hostname): k3s-selinux signature NOT OK, stopping"; exit 1
fi
dnf -y -q install /tmp/k3s-selinux.rpm && echo "$(hostname) $(rpm -q k3s-selinux)"
systemctl reboot
