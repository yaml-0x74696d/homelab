#!/usr/bin/env bash
# step 2 on ctl-0: patroni can't reach postgres, so it doesn't rewrite pg_hba.conf on reload either.
# put the loopback lines into the live pg_hba.conf by hand and reload postgres over the socket (peer).
# patroni writes the same lines from the yml later, so nothing drifts
set -euo pipefail
exec > >(tee -a ~/k8s-outputs/80-step2-socket.txt) 2>&1
for n in 1 2 3; do
  ssh "pg-$n" 'f=/var/lib/pgsql/18/data/pg_hba.conf
    sudo grep -q "postgres 127.0.0.1/32" $f || sudo sed -i "0,/^local /s|^local .*|&\nhost all postgres 127.0.0.1/32 scram-sha-256\nhost all postgres ::1/128 scram-sha-256|" $f
    sudo -iu postgres psql -Atc "select pg_reload_conf()" >/dev/null
    echo "$(hostname): $(sudo -iu postgres psql -Atc "select count(*) from pg_hba_file_rules where user_name = '"'"'{postgres}'"'"' and error is null")"'
done
sleep 15
ssh pg-1 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list'
