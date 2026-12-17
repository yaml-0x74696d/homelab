#!/usr/bin/env bash
# step 2 on ctl-0: libpq fix on pg-1..3, patroni's half-made cluster out of etcd, then cluster.sh again
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/75-step2-libpq-fix.txt) 2>&1
for n in 1 2 3; do scp -q libpq-fix.sh "pg-$n:/tmp/"; ssh "pg-$n" 'sudo bash /tmp/libpq-fix.sh'; done
# the crashed bootstrap may have left an initialize key
ssh pg-1 'etcdctl --endpoints=pg-1:2379 del --prefix /service/pg-lab/'
