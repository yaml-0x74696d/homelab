# control plane join of kube-2/3 with join.yaml (round 2 on)
# stdin from kube-1: line 1 = kubeadm token create --print-join-command, line 2 = the certificate key
# the filled file only lives for the join and is 0600, nothing secret is printed
umask 077
read -r cmd
read -r key
arg() { echo "$cmd" | awk -v f="$1" '{for (i = 1; i < NF; i++) if ($i == f) print $(i + 1)}'; }
token=$(arg --token)
hash=$(arg --discovery-token-ca-cert-hash)
ip=$(ip -4 -br addr show eth0 | awk '{print $3}' | cut -d/ -f1)
sed -e "s|<token>|$token|" -e "s|sha256:<ca-hash>|$hash|" \
    -e "s|<certificate-key>|$key|" -e "s|<node-ip>|$ip|" /tmp/join.yaml > /tmp/join-filled.yaml
if grep -qE '<(token|ca-hash|certificate-key|node-ip)>' /tmp/join-filled.yaml; then
  echo "$(hostname): placeholder left, no join"; rm -f /tmp/join-filled.yaml; exit 1
fi
install -m 600 /tmp/kube-vip.yaml /etc/kubernetes/manifests/kube-vip.yaml
restorecon /etc/kubernetes/manifests/kube-vip.yaml
kubeadm join --config /tmp/join-filled.yaml > /tmp/join.log 2>&1
rc=$?
rm -f /tmp/join-filled.yaml
echo "$(hostname) ip=$ip join rc=$rc $(date +%T)"
