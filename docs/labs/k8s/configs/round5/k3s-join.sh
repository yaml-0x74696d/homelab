# k3s server join on kube-2/3. stdin from kube-1: the cluster token (/var/lib/rancher/k3s/server/token)
# the token only lands in the 0600 config file, nothing is printed
umask 077
read -r token
ip=$(ip -4 -br addr show eth0 | awk '{print $3}' | cut -d/ -f1)
mkdir -p /etc/rancher/k3s /var/lib/rancher/k3s/agent/pod-manifests
sed -e "s|<token>|$token|" -e "s|<node-ip>|$ip|" /tmp/config-join.yaml > /etc/rancher/k3s/config.yaml
if grep -qE '<(token|node-ip)>' /etc/rancher/k3s/config.yaml; then echo "$(hostname): placeholder left, no join"; exit 1; fi
install -m 600 /tmp/kube-vip.yaml /var/lib/rancher/k3s/agent/pod-manifests/kube-vip.yaml
restorecon -R /etc/rancher /var/lib/rancher
# the installer skips its relabel when told to skip the selinux rpm (roadblock 6), so: install, relabel, then start
env INSTALL_K3S_VERSION=v1.37.3+k3s1 INSTALL_K3S_SKIP_SELINUX_RPM=true INSTALL_K3S_SKIP_START=true sh /tmp/k3s-install.sh > /tmp/k3s-install.log 2>&1
restorecon /usr/local/bin/k3s
systemctl start k3s; rc=$?
echo "$(hostname) ip=$ip k3s start rc=$rc $(date +%T) label=$(ls -Z /usr/local/bin/k3s | cut -d: -f3)"
