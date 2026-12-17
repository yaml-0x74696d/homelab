# k3s upgrade on one node, run as root after `kubectl drain`. $1 = new version
# config.yaml and the token stay, the installer only swaps the binary and the unit
set -u
ver=$1
old=$(/usr/local/bin/k3s --version | head -1 | awk '{print $3}')
# no auto start: the new binary arrives as user_tmp_t (roadblock 6), relabel first
env INSTALL_K3S_VERSION="$ver" INSTALL_K3S_SKIP_SELINUX_RPM=true INSTALL_K3S_SKIP_START=true sh /tmp/k3s-install.sh > /tmp/k3s-upgrade.log 2>&1 || { echo "$(hostname): installer failed, see /tmp/k3s-upgrade.log"; exit 1; }
restorecon /usr/local/bin/k3s
systemctl restart k3s; rc=$?
echo "$(hostname) $old -> $(/usr/local/bin/k3s --version | head -1 | awk '{print $3}') restart rc=$rc $(date +%T) label=$(ls -Z /usr/local/bin/k3s | cut -d: -f3)"
exit $rc
