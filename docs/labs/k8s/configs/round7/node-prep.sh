# round 7 prep on a debian 13 node, after node-files-debian/install.sh. run as root
# k8s modules + sysctls (same files as alma), nftables ruleset
set -eu
install -m 0644 /tmp/etc-modules-load.d-k8s.conf /etc/modules-load.d/k8s.conf
install -m 0644 /tmp/etc-sysctl.d-99-k8s.conf /etc/sysctl.d/99-k8s.conf
modprobe -a overlay br_netfilter
sysctl -q --system
DEBIAN_FRONTEND=noninteractive apt-get -qq -y install nftables >/dev/null
# check before it goes live, a broken ruleset with policy drop could lock ssh out
nft -c -f /tmp/nftables.conf
install -m 0755 /tmp/nftables.conf /etc/nftables.conf
systemctl enable -q --now nftables
systemctl restart nftables
echo "$(hostname): fwd=$(sysctl -n net.ipv4.ip_forward) bridge-nf=$(sysctl -n net.bridge.bridge-nf-call-iptables) nft=$(nft list tables | tr '\n' ' ')"
