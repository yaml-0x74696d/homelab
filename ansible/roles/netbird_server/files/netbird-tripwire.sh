#!/usr/bin/env bash
# heartbeat of the o1 alert: one tcp syn to a port pve's lan drop on this vm catches (/etc/default/netbird-tripwire).
# the node logs the drop, the alert expects one every interval. a timeout is the good case
set -uo pipefail
# shellcheck source=/dev/null
. /etc/default/netbird-tripwire

# shellcheck disable=SC2016  # expands in the inner bash
timeout "$TIMEOUT" bash -c 'exec 3<>"/dev/tcp/$1/$2"' _ "$TARGET" "$PORT" 2>/dev/null
rc=$?

if [[ $rc -eq 124 ]]; then
  echo "probe to $TARGET:$PORT dropped"
  exit 0
fi
# an answer (connect, refused) means the drop rule is gone, anything else is our own network
echo "probe to $TARGET:$PORT not dropped or unreachable (rc $rc), check the vm's pve firewall"
exit 1
