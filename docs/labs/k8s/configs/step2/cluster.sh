#!/usr/bin/env bash
# step 2 on ctl-0: etcd on pg-1..3, then patroni (pg-1 first, it bootstraps), then the state
# usage: bash cluster.sh   (etcd-node.sh + patroni-node.sh next to it)
set -euo pipefail
cd "$(dirname "$0")"
# full output for the docs as well as on screen
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/76-step2-cluster.txt) 2>&1
PASS=$HOME/patroni-lab.pass

for n in 1 2 3; do scp -q etcd-node.sh patroni-node.sh "pg-$n:/tmp/"; done

for n in 1 2 3; do ssh "pg-$n" "sudo bash /tmp/etcd-node.sh $n"; done
echo "waiting for etcd quorum"
for t in $(seq 1 30); do
  ssh pg-1 'etcdctl --endpoints=pg-1:2379,pg-2:2379,pg-3:2379 endpoint health' >/dev/null 2>&1 && break
  sleep 2
done
ssh pg-1 'etcdctl --endpoints=pg-1:2379,pg-2:2379,pg-3:2379 endpoint status -w table'

# lab passwords: made once, kept on ctl-0 only (0600), never printed
if [ ! -f "$PASS" ]; then
  (umask 077; for u in superuser replicator rewind; do echo "$u: $(openssl rand -hex 24)"; done > "$PASS")
fi

ssh pg-1 'sudo bash /tmp/patroni-node.sh 1' < "$PASS"
echo "waiting for pg-1 to become leader"
for t in $(seq 1 30); do
  ssh pg-1 'curl -s -o /dev/null -w "%{http_code}" http://10.10.0.14:8008/leader' 2>/dev/null | grep -q 200 && break
  sleep 3
done
for n in 2 3; do ssh "pg-$n" "sudo bash /tmp/patroni-node.sh $n" < "$PASS"; done
echo "waiting for the replicas"
sleep 30
ssh pg-1 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list'
