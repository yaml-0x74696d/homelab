# rke2 server install on one alma node, round 8. $1 = version, $2 = first|join
# join reads the cluster token from stdin (piped from kube-1), it only lands in the 0600 config
set -u
ver=$1 role=$2
umask 077
ip=$(ip -4 -br addr show eth0 | awk '{print $3}' | cut -d/ -f1)
mkdir -p /etc/rancher/rke2 /var/lib/rancher/rke2/agent/pod-manifests
if [ "$role" = first ]; then
  install -m 600 /tmp/config-kube-1.yaml /etc/rancher/rke2/config.yaml
else
  read -r token
  sed -e "s|<token>|$token|" -e "s|<node-ip>|$ip|" /tmp/config-join.yaml > /etc/rancher/rke2/config.yaml
fi
if grep -qE '<(token|node-ip)>' /etc/rancher/rke2/config.yaml; then echo "$(hostname): placeholder left, stop"; exit 1; fi
install -m 600 /tmp/kube-vip.yaml /var/lib/rancher/rke2/agent/pod-manifests/kube-vip.yaml
restorecon -R /etc/rancher /var/lib/rancher
# rpm method (the installer's default on el): rancher repo + rke2-server + rke2-selinux via dnf, gpg-checked
env INSTALL_RKE2_VERSION="$ver" sh /tmp/rke2-install.sh > /tmp/rke2-install.log 2>&1 || { echo "$(hostname): installer failed"; tail -5 /tmp/rke2-install.log; exit 1; }
systemctl enable -q --now rke2-server.service; rc=$?
echo "$(hostname) ip=$ip $ver start rc=$rc $(date +%T) $(rpm -q rke2-server rke2-selinux | tr '\n' ' ') label=$(ls -Z /usr/bin/rke2 | cut -d: -f3)"
