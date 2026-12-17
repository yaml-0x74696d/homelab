#!/usr/bin/env bash
# step 2 on ctl-0: pg names survive reboots (cloud-init template), patroni talks to etcd by ip
set -euo pipefail
exec > >(tee ~/k8s-outputs/88-step2-hosts-fix.txt) 2>&1
for n in 1 2 3; do
  ssh "pg-$n" 'sudo bash -s' <<'NODE'
set -euo pipefail
for f in /etc/cloud/templates/hosts.redhat.tmpl /etc/hosts; do
  for i in 1 2 3; do grep -q "^10.10.0.1$((3 + i)) pg-$i\$" $f || echo "10.10.0.1$((3 + i)) pg-$i" >> $f; done
done
sed -i 's/^  hosts: \[pg-1:2379, pg-2:2379, pg-3:2379\]$/  hosts: [10.10.0.14:2379, 10.10.0.15:2379, 10.10.0.16:2379]/' /etc/patroni/patroni.yml
echo "$(hostname): $(getent hosts pg-1 pg-2 pg-3 | wc -l) names, template $(grep -c ' pg-' /etc/cloud/templates/hosts.redhat.tmpl), $(grep '^  hosts:' /etc/patroni/patroni.yml)"
NODE
done
p='sudo -u postgres patronictl -c /etc/patroni/patroni.yml'
# the etcd list is read at start: restart patroni on the replicas now, the leader picks it up at its next restart
L=$(for n in 1 2 3; do ssh "pg-$n" "curl -s -o /dev/null -w '%{http_code}' http://10.10.0.1$((3 + n)):8008/leader" | grep -q 200 && echo "pg-$n" || true; done)
for h in pg-1 pg-2 pg-3; do [ "$h" = "$L" ] || ssh "$h" 'sudo systemctl restart patroni'; done
sleep 20
ssh "$L" "$p list"
