#!/usr/bin/env bash
# step 2 on ctl-0, pgbackrest part b: wal archiving through patroni, stanza, check, first full backup
set -euo pipefail
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/91-step2-pgbackrest-b.txt) 2>&1
S=sandbox
p='sudo -u postgres patronictl -c /etc/patroni/patroni.yml'
br='sudo -u pgbackrest pgbackrest --stanza=pg-lab'

echo "== why the sandbox server failed at 23:08 (first ca.crt run)"
ssh "$S" "sudo journalctl -u pgbackrest --since '2026-12-13 23:08:30' --until '2026-12-13 23:09:30' --no-pager | grep -v 'Started\|Starting' | cut -c1-200 | tail -6"

echo "== archiving: the dynamic config lives in etcd now, so edit-config, not the yml"
ssh pg-1 "$p edit-config --force -p archive_mode=on -p 'archive_command=pgbackrest --stanza=pg-lab archive-push %p'"
sleep 12
# archive_mode only changes with a restart, patroni marks it pending
ssh pg-1 "$p restart pg-lab --pending --force"
sleep 15
ssh pg-1 "$p list"

echo "== stanza + check (check forces a wal switch and waits for it in the repo)"
ssh "$S" "$br stanza-create --log-level-console=info" | cut -c1-200
ssh "$S" "$br check --log-level-console=info" | cut -c1-200

echo "== first full backup, from a standby"
ssh "$S" "$br --type=full backup --log-level-console=info" | grep -vE 'backup file|match file' | cut -c1-200
ssh "$S" "$br info"

echo "== archiver on the leader, selinux denials on the pg nodes"
for n in 1 2 3; do
  ssh "pg-$n" "echo \"pg-$n: \$(sudo -iu postgres psql -Atc \"select case when pg_is_in_recovery() then 'replica' else 'leader: archived ' || archived_count || ', failed ' || failed_count || ', last ' || coalesce(last_archived_wal, '-') end from pg_stat_archiver\"), avc: \$(sudo ausearch --input-logs -m avc -ts recent 2>/dev/null | grep -c denied || true)\""
done
