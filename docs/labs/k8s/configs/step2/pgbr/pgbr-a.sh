#!/usr/bin/env bash
# step 2 on ctl-0, pgbackrest part a: repo host + ca on the sandbox, certs for all four hosts,
# configs, tls servers, then a ping each way (aliveness only, auth comes with stanza-create in part b)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/90-step2-pgbackrest-a.txt) 2>&1
S=sandbox

scp -q repo.sh keys.sh unit.sh "$S:/tmp/"
for n in 1 2 3; do scp -q keys.sh db.sh unit.sh "pg-$n:/tmp/"; done
ssh "$S" 'sudo bash /tmp/repo.sh setup'

# keys + csrs on each host, signed by the ca on the sandbox, only csrs and certs travel
cert() {
  local h=$1 owner=$2 cn=$3
  ssh "$h" "sudo bash /tmp/keys.sh $owner $cn"
  for k in server client; do
    ssh "$h" "sudo cat /etc/pgbackrest/cert/$k.csr" | ssh "$S" "sudo bash /tmp/repo.sh sign $k $cn" | ssh "$h" "sudo tee /etc/pgbackrest/cert/$k.crt >/dev/null"
  done
  # read the ca from the ca dir, never from the file being written (on the sandbox both are the same
  # file, tee truncated it before cat read it and every host got an empty ca.crt)
  ssh "$S" 'sudo cat /etc/pgbackrest-ca/ca.crt' | ssh "$h" "sudo tee /etc/pgbackrest/cert/ca.crt >/dev/null && sudo chown -R $owner:$owner /etc/pgbackrest/cert"
  ssh "$h" "sudo bash -c 'cd /etc/pgbackrest/cert && openssl verify -CAfile ca.crt server.crt client.crt' | tr '\n' ' '; echo"
}
cert "$S" pgbackrest sandbox
for n in 1 2 3; do cert "pg-$n" postgres "pg-$n"; done

# the cipher pass goes sandbox -> pipe -> pg config, never on screen
for n in 1 2 3; do ssh "$S" 'sudo bash /tmp/repo.sh cipher' | ssh "pg-$n" "sudo bash /tmp/db.sh $n"; done

ssh "$S" 'sudo bash /tmp/unit.sh pgbackrest'
for n in 1 2 3; do ssh "pg-$n" 'sudo bash /tmp/unit.sh postgres'; done

for n in 1 2 3; do ssh "$S" "sudo -u pgbackrest pgbackrest server-ping pg-$n && echo 'sandbox -> pg-$n: ok'"; done
for n in 1 2 3; do ssh "pg-$n" "sudo -u postgres pgbackrest server-ping sandbox && echo 'pg-$n -> sandbox: ok'"; done
