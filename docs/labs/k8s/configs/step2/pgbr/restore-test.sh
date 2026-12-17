#!/usr/bin/env bash
# step 2 on ctl-0: pitr restore test on pg-3 (own dir, port 5433, localhost, no archiving), deleted at the end
# row 1 before the target time, row 2 after it: the restore must have row 1 and not row 2
set -euo pipefail
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/93-step2-restore-test.txt) 2>&1
S=sandbox
H=pg-3
D=/var/lib/pgsql/restore-test
PORT=5433

L=$(for n in 1 2 3; do ssh "pg-$n" "curl -s -o /dev/null -w '%{http_code}' http://10.10.0.1$((3 + n)):8008/leader" </dev/null | grep -q 200 && echo "pg-$n" || true; done)
sql() { ssh "$1" "sudo -iu postgres psql -Atc \"$2\"" </dev/null; }

echo "== markers on the leader $L"
sql "$L" "create table if not exists restore_check(id int primary key, note text, at timestamptz default clock_timestamp()); truncate restore_check; insert into restore_check(id, note) values (1, 'before the target')"
sleep 1
T=$(sql "$L" "select clock_timestamp()::text")
echo "target time: $T"
sleep 2
sql "$L" "insert into restore_check(id, note) values (2, 'after the target')"
sql "$L" "select id, note, at from restore_check order by id"
# check forces a wal switch and waits until it's in the repo, so both rows are archived
ssh "$S" 'sudo -u pgbackrest pgbackrest --stanza=pg-lab check' </dev/null && echo "wal with both rows archived"

echo "== restore on $H into $D"
ssh "$H" "sudo install -d -m 700 -o postgres -g postgres $D && sudo -u postgres pgbackrest --stanza=pg-lab --pg1-path=$D --type=time --target='$T' --target-action=promote --archive-mode=off --log-level-console=info restore" </dev/null | grep -vE 'restore file' | cut -c1-200
echo "-- restored config lines that matter for a second instance on this host:"
ssh "$H" "sudo grep -hE '^(port|listen_addresses|hba_file|ident_file|archive_mode|archive_command|restore_command|recovery_target)' $D/postgresql.conf $D/postgresql.auto.conf" </dev/null | cut -c1-160 || true

echo "== start it on $PORT, localhost only"
pgbin=$(ssh "$H" "dirname \$(rpm -ql postgresql18-server | grep -m1 '/bin/postgres\$')" </dev/null)
ssh "$H" "sudo -u postgres $pgbin/pg_ctl -D $D -o '-p $PORT -c listen_addresses=localhost' -l $D/startup.log -w -t 60 start" </dev/null
for i in $(seq 1 30); do
  r=$(ssh "$H" "sudo -iu postgres psql -p $PORT -Atc 'select pg_is_in_recovery()'" </dev/null 2>/dev/null || true)
  [ "$r" = f ] && break; sleep 2
done
echo "in recovery: $r (f = target reached and promoted)"
ssh "$H" "sudo -iu postgres psql -p $PORT -Atc \"select 'row ' || id || ': ' || note from restore_check order by id; select 'timeline ' || timeline_id from pg_control_checkpoint(); show archive_mode\"" </dev/null
# the glob has to expand as root, the dir is 0700 postgres
ssh "$H" "sudo bash -c 'grep -hiE \"recovery stopping|selected new timeline|archive recovery complete\" $D/log/*.log' | cut -c1-200 | tail -5" </dev/null || true

echo "== clean up"
ssh "$H" "sudo -u postgres $pgbin/pg_ctl -D $D -m fast -w stop && sudo rm -rf $D && echo removed $D" </dev/null
sql "$L" "drop table restore_check"
ssh "$H" 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list' </dev/null
