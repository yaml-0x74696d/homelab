#!/usr/bin/env bash
# step 2 on ctl-0: pg_hba lines for patroni's localhost connection, applied with a reload (no restart, no failover)
set -euo pipefail
exec > >(tee -a ~/k8s-outputs/80-step2-socket.txt) 2>&1
for n in 1 2 3; do
  ssh "pg-$n" "sudo grep -q 'postgres 127.0.0.1/32' /etc/patroni/patroni.yml || sudo sed -i 's|^    - local all all peer\$|&\n    - host all postgres 127.0.0.1/32 scram-sha-256\n    - host all postgres ::1/128 scram-sha-256|' /etc/patroni/patroni.yml; sudo systemctl reload patroni; echo \"pg-$n: \$(sudo grep -c 'host all postgres' /etc/patroni/patroni.yml) loopback lines\""
done
sleep 15
ssh pg-1 "sudo -iu postgres psql -Atc \"select line_number, type, user_name, address, auth_method, error from pg_hba_file_rules where address like '127%' or address = '::1'\""
ssh pg-1 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list'
