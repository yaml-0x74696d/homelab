#!/usr/bin/env bash
# step 2 core ha tests on ctl-0: bash ha-tests.sh <0-6>
# 0 setup (writer pod), 1 topology, 2 replication, 3 switchover, 4 hard kill, 5 rejoin, 6 watchdog
set -euo pipefail
t=$1
cd "$(dirname "$0")"
export KUBECONFIG=$HOME/.kube/kubelab.conf
names=(setup topology replication switchover hard-kill rejoin watchdog)
mkdir -p ~/k8s-outputs
exec > >(tee ~/k8s-outputs/$((81 + t))-step2-test$t-${names[$t]}.txt) 2>&1
declare -A vmid=([pg-1]=184 [pg-2]=185 [pg-3]=186)
p='sudo -u postgres patronictl -c /etc/patroni/patroni.yml'
sql() { ssh "$1" "sudo -iu postgres psql -Atc \"$2\""; }

# first node that answers, and who holds the leader key (patroni rest api, 200 = leader)
up() { for h in pg-1 pg-2 pg-3; do ssh -o ConnectTimeout=2 "$h" true 2>/dev/null && { echo "$h"; return; }; done; }
leader() {
  for n in 1 2 3; do
    ssh -o ConnectTimeout=2 "pg-$n" "curl -s -o /dev/null -w '%{http_code}' http://10.10.0.1$((3 + n)):8008/leader" 2>/dev/null | grep -q 200 && { echo "pg-$n"; return; }
  done
}
state() {
  echo "== $(date +%T) state"
  ssh "$(up)" "$p list"
  for h in pg-1 pg-2 pg-3; do ssh -o ConnectTimeout=2 "$h" 'echo "$(hostname): $(ip -br -4 addr | grep -c 10.10.0.30) x vip"' 2>/dev/null || echo "$h: down"; done
}
# writer log since the test started: failures, first/last, which server took the writes
writer() {
  echo "== writer since $start"
  log=$(kubectl -n demo logs writer --since-time="$start_iso")
  echo "rows ok: $(grep -c '^ok' <<<"$log" || true), FAIL: $(grep -c '^FAIL' <<<"$log" || true)"
  grep '^FAIL' <<<"$log" | sed -n '1p;$p' || true
  echo "writes went to: $(grep '^ok' <<<"$log" | awk -F'|' '{print $2}' | uniq | tr '\n' ' ')"
}
start=$(date +%T); start_iso=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "== test $t ${names[$t]}, start $start"

case $t in
0)
  L=$(leader)
  sql "$L" "create table if not exists ha_writer(ts timestamptz default clock_timestamp())"
  kubectl -n demo delete secret pglab --ignore-not-found
  # the superuser password goes file -> pipe -> secret, never on screen or argv
  printf %s "$(awk '/^superuser:/ {print $2}' ~/patroni-lab.pass)" | kubectl -n demo create secret generic pglab --from-file=password=/dev/stdin
  # args are immutable on a pod, so replace it
  kubectl -n demo delete pod writer --ignore-not-found
  kubectl apply -f writer.yaml
  kubectl -n demo wait --for=condition=Ready pod/writer --timeout=180s
  sleep 5
  kubectl -n demo logs writer --tail=4
  ;;
1)
  state
  ssh "$(up)" 'etcdctl --endpoints=pg-1:2379,pg-2:2379,pg-3:2379 member list -w table'
  ;;
2)
  L=$(leader)
  sql "$L" "create table if not exists ha_check(id int, note text); insert into ha_check values (1, 'written on $L at $start')"
  sleep 2
  for h in pg-1 pg-2 pg-3; do
    [ "$h" = "$L" ] && continue
    echo "$h reads: $(sql "$h" "select note from ha_check where id = 1")"
    echo "$h write: $(sql "$h" "insert into ha_check values (2, 'x')" 2>&1 | head -1)"
  done
  ;;
3)
  L=$(leader); C=pg-2; [ "$L" = pg-2 ] && C=pg-1
  echo "switchover $L -> $C"
  ssh "$L" "$p switchover pg-lab --leader $L --candidate $C --force"
  sleep 20; state; writer
  ;;
4)
  L=$(leader)
  echo "hard power off of the leader $L (vm ${vmid[$L]})"
  ssh pve-3 "qm stop ${vmid[$L]}"
  echo "$L off at $(date +%T)"
  sleep 45; state; writer
  echo "$L" > ~/k8s-outputs/.killed
  ;;
5)
  K=$(cat ~/k8s-outputs/.killed)
  echo "start $K again (vm ${vmid[$K]})"
  ssh pve-3 "qm start ${vmid[$K]}"
  sleep 60; state
  echo "== $K patroni journal: rewind or basebackup?"
  ssh "$K" "sudo journalctl -u patroni -b --no-pager | grep -iE 'rewind|basebackup|bootstrap from|following' | cut -c1-200 | tail -8"
  writer
  ;;
6)
  L=$(leader)
  echo "freeze patroni on the leader $L: the watchdog isn't fed, pve should reset the vm"
  # [b] keeps the pattern from matching the sudo/ssh command line itself
  ssh "$L" "sudo pkill -STOP -f '[b]in/patroni'"
  echo "frozen at $(date +%T)"
  sleep 50; state
  echo "== pve-3: $L"
  ssh pve-3 "qm status ${vmid[$L]}; grep -h 'watchdog\|${vmid[$L]}' /var/log/syslog 2>/dev/null | tail -3; journalctl --since '-2min' --no-pager | grep -i watchdog | tail -3"
  sleep 40; state; writer
  ;;
esac
