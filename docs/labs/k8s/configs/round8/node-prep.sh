# round 8 prep on a fresh alma 10 v2 node (rke2 ram run). run as root after the upgrade reboot
# same base as rounds 1-6: banner + vm_base sysctl, br_netfilter, k8s sysctls, firewalld zones
set -eu
bash /tmp/node-files/install.sh
dnf -y -q install kernel-modules-extra-$(uname -r) firewalld
install -m 0644 /tmp/etc-modules-load.d-k8s.conf /etc/modules-load.d/k8s.conf
install -m 0644 /tmp/etc-sysctl.d-99-k8s.conf /etc/sysctl.d/99-k8s.conf
modprobe -a overlay br_netfilter
sysctl -q --system
install -m 0644 /tmp/rke2-canal.conf /etc/NetworkManager/conf.d/rke2-canal.conf
restorecon /etc/NetworkManager/conf.d/rke2-canal.conf /etc/modules-load.d/k8s.conf /etc/sysctl.d/99-k8s.conf
systemctl reload NetworkManager
# rhel's nm-cloud-setup adds a routing table that breaks canal (rke2 known issues), off if present
systemctl disable --now nm-cloud-setup.service nm-cloud-setup.timer 2>/dev/null || true
systemctl enable -q --now firewalld
f="firewall-cmd -q --permanent"
$f --new-zone=kube
$f --zone=kube --add-source=10.10.0.0/24
$f --zone=kube --add-service=ssh
# 9345 = rke2 supervisor (joins), 2381 = etcd metrics, 8472 = canal's flannel vxlan
$f --zone=kube --add-port={6443,9345,2379-2381,10250,10257,10259}/tcp
$f --zone=kube --add-port=8472/udp
$f --zone=trusted --add-source=10.42.0.0/16 --add-source=10.43.0.0/16
$f --zone=public --add-port=6443/tcp
$f --zone=public --remove-service=cockpit --remove-service=dhcpv6-client
firewall-cmd -q --reload
echo "$(hostname): prep done, zones: $(firewall-cmd --get-active-zones | grep -v '^ ' | tr '\n' ' ')"
