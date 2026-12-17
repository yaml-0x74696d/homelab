# roadblock 4: the tigera-operator (container_t) reads calico-node's mtu file in /var/lib/calico
# container_file_t = readable by confined containers that mount it, nothing else changes
command -v semanage >/dev/null || dnf -y -q install policycoreutils-python-utils
echo "before: $(matchpathcon /var/lib/calico/mtu)"
semanage fcontext -a -t container_file_t "/var/lib/calico(/.*)?" 2>/dev/null \
  || semanage fcontext -m -t container_file_t "/var/lib/calico(/.*)?"
mkdir -p /var/lib/calico
restorecon -R /var/lib/calico
echo "after: $(matchpathcon /var/lib/calico/mtu) | $(ls -Z /var/lib/calico | tr '\n' ' ')"
