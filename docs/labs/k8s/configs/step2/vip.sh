#!/usr/bin/env bash
# step 2 on ctl-0: vip-manager on pg-1..3, then who holds the vip
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/78-step2-vip.txt) 2>&1
for n in 1 2 3; do scp -q vip-node.sh "pg-$n:/tmp/"; ssh "pg-$n" "sudo bash /tmp/vip-node.sh $n"; done
sleep 5
for n in 1 2 3; do ssh "pg-$n" 'echo "$(hostname): $(ip -br -4 addr show | grep -c 10.10.0.30) x vip"'; done
ssh pg-1 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list'
ping -c 3 10.10.0.30
# answers on the vip: the leader, read-write
ssh pg-2 'pg_isready -h 10.10.0.30 -p 5432'
