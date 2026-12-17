# k3s server install on one debian node, round 7. $1 = version, $2 = first|join
# same as round6/k3s-node.sh minus the selinux steps: no policy rpm, no relabel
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
env INSTALL_K3S_VERSION="$ver" sh /tmp/k3s-install.sh > /tmp/k3s-install.log 2>&1; rc=$?
echo "$(hostname) ip=$ip $ver install rc=$rc $(date +%T) active=$(systemctl is-active k3s)"
