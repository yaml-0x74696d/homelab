#!/usr/bin/env bash
# on the sandbox as root: weekly full (sun 14:00) + diff mon-sat 14:00, german time (the vm logs in utc)
set -euo pipefail
for t in full diff; do
  cat > /etc/systemd/system/pgbackrest-$t.service <<UNIT
[Unit]
Description=pgBackRest $t backup of pg-lab

[Service]
Type=oneshot
User=pgbackrest
ExecStart=/usr/bin/pgbackrest --stanza=pg-lab --type=$t backup
UNIT
done
# persistent: a run missed while the sandbox was off happens at the next boot
cat > /etc/systemd/system/pgbackrest-full.timer <<'UNIT'
[Unit]
Description=weekly full backup of pg-lab

[Timer]
OnCalendar=Sun *-*-* 14:00:00 Europe/Berlin
Persistent=true

[Install]
WantedBy=timers.target
UNIT
cat > /etc/systemd/system/pgbackrest-diff.timer <<'UNIT'
[Unit]
Description=daily differential backup of pg-lab

[Timer]
OnCalendar=Mon..Sat *-*-* 14:00:00 Europe/Berlin
Persistent=true

[Install]
WantedBy=timers.target
UNIT
systemd-analyze verify /etc/systemd/system/pgbackrest-{full,diff}.{service,timer}
systemctl daemon-reload
systemctl enable -q --now pgbackrest-full.timer pgbackrest-diff.timer
systemctl list-timers 'pgbackrest-*' --no-pager
