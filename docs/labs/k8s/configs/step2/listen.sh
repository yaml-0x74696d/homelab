#!/usr/bin/env bash
# step 2 on ctl-0: postgres listens on all addresses (the vip), restart where pending, check the vip
set -euo pipefail
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/79-step2-listen.txt) 2>&1
for n in 1 2 3; do
  ssh "pg-$n" "sudo sed -i 's/^  listen: 10.10.0.1$((3 + n)):5432\$/  listen: 0.0.0.0:5432/' /etc/patroni/patroni.yml && sudo systemctl reload patroni && echo \"pg-$n: \$(sudo grep -A1 '^postgresql:' /etc/patroni/patroni.yml | tail -1)\""
done
sleep 12
p='sudo -u postgres patronictl -c /etc/patroni/patroni.yml'
# listen_addresses needs a postgres restart, patroni marks it pending
ssh pg-1 "$p list"
ssh pg-1 "$p restart pg-lab --pending --force"
sleep 15
ssh pg-1 "$p list"
ssh pg-2 'pg_isready -h 10.10.0.30 -p 5432'
