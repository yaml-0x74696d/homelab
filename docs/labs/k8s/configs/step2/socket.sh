#!/usr/bin/env bash
# step 2 on ctl-0: patroni reaches its own postgres over the unix socket (localhost tcp has no pg_hba line)
set -euo pipefail
exec > >(tee -a ~/k8s-outputs/80-step2-socket.txt) 2>&1
for n in 1 2 3; do
  ssh "pg-$n" "sudo grep -q use_unix_socket /etc/patroni/patroni.yml || sudo sed -i 's/^  connect_address: 10.10.0.1$((3 + n)):5432\$/&\n  use_unix_socket: true/' /etc/patroni/patroni.yml; sudo systemctl reload patroni; echo \"pg-$n: \$(sudo grep -c use_unix_socket /etc/patroni/patroni.yml) x use_unix_socket\""
done
sleep 15
ssh pg-1 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list'
