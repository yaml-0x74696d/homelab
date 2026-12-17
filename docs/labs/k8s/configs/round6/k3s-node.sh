# k3s server install on one node. $1 = version, $2 = first|join
# join reads the cluster token from stdin (piped from kube-1), it only lands in the 0600 config
set -u
ver=$1 role=$2
umask 077
ip=$(ip -4 -br addr show eth0 | awk '{print $3}' | cut -d/ -f1)
mkdir -p /etc/rancher/k3s /var/lib/rancher/k3s/agent/pod-manifests
if [ "$role" = first ]; then
  install -m 600 /tmp/config-kube-1.yaml /etc/rancher/k3s/config.yaml
else
  read -r token
  sed -e "s|<token>|$token|" -e "s|<node-ip>|$ip|" /tmp/config-join.yaml > /etc/rancher/k3s/config.yaml
fi
if grep -qE '<(token|node-ip)>' /etc/rancher/k3s/config.yaml; then echo "$(hostname): placeholder left, stop"; exit 1; fi
install -m 600 /tmp/kube-vip.yaml /var/lib/rancher/k3s/agent/pod-manifests/kube-vip.yaml
restorecon -R /etc/rancher /var/lib/rancher
# skip-rpm also skips the installer's chcon (roadblock 6): install without start, relabel, then start
env INSTALL_K3S_VERSION="$ver" INSTALL_K3S_SKIP_SELINUX_RPM=true INSTALL_K3S_SKIP_START=true sh /tmp/k3s-install.sh > /tmp/k3s-install.log 2>&1
restorecon /usr/local/bin/k3s
systemctl start k3s; rc=$?
echo "$(hostname) ip=$ip $ver start rc=$rc $(date +%T) label=$(ls -Z /usr/local/bin/k3s | cut -d: -f3)"
