#!/usr/bin/env bash
# nightly: reboot when a package update needs it, but only inside the window (/etc/default/netbird-reboot)
set -euo pipefail
# shellcheck source=/dev/null
. /etc/default/netbird-reboot

# exit 0 = nothing to restart, 1 = reboot needed
if needs-restarting -r >/dev/null; then
  exit 0
fi

now=$(date +%H:%M)
if [[ "$now" < "$LOWER" || "$now" > "$UPPER" ]]; then
  echo "reboot needed, $now is outside $LOWER-$UPPER, next night"
  exit 0
fi

logger -t netbird-reboot "rebooting, an update needs it"
systemctl reboot
