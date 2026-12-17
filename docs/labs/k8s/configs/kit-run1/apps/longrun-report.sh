#!/usr/bin/env bash
# kit run 1, 24 h report from prometheus on the sandbox (alloy pushes there), same tables as step 4 + cpu, restarts, disk
# bash longrun-report.sh [end time, default now]  → over the 24 h before it
set -euo pipefail
END=${1:-$(date -u +%FT%TZ)}
WIN=${WIN:-24h}   # WIN=10m for a dry run of the queries
STEP=5m    # subquery resolution
C='cluster="k8s-kubeadm"'
mkdir -p ~/k8s-outputs
q() {   # promql label divisor unit → "label value" lines
  ssh sandbox "curl -s http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=$1' --data-urlencode 'time=$END'" </dev/null |
    grep -oE "\"$2\":\"[^\"]*\"[^}]*\},\"value\":\[[^,]*,\"[0-9.e+-]*\"" | sed -E "s/\"$2\":\"([^\"]*)\".*,\"([0-9.e+-]*)\"/\1 \2/" |
    awk -v d="$3" -v u="$4" '{printf "  %-40s %8.0f %s\n", $1, $2 / d, u}' | sort || true   # no match = empty block, not an error
}
mem_node="node_memory_MemTotal_bytes{$C} - node_memory_MemAvailable_bytes{$C}"
mem_ns="sum by (namespace) (container_memory_working_set_bytes{container!=\"\",$C})"
cpu_node="sum by (node) (rate(node_cpu_seconds_total{mode!=\"idle\",$C}[5m]))"
cpu_ns="sum by (namespace) (rate(container_cpu_usage_seconds_total{container!=\"\",$C}[5m]))"
var_used="max by (node) (node_filesystem_size_bytes{mountpoint=~\"(/host/root)?/var\",$C} - node_filesystem_avail_bytes{mountpoint=~\"(/host/root)?/var\",$C})"
{
  echo "== $WIN before $END ($C)"
  for f in avg max; do
    echo "node used ($f): MemTotal - MemAvailable"
    q "${f}_over_time(($mem_node)[$WIN:$STEP])" node 1048576 MB
    echo "per namespace ($f): container working set"
    q "${f}_over_time(($mem_ns)[$WIN:$STEP])" namespace 1048576 MB
    echo "node cpu ($f)"
    q "${f}_over_time(($cpu_node)[$WIN:$STEP])" node 0.001 m
    echo "per namespace cpu ($f)"
    q "${f}_over_time(($cpu_ns)[$WIN:$STEP])" namespace 0.001 m
  done
  echo "restarts in the window (pods with > 0)"
  q "sum by (pod) (increase(kube_pod_container_status_restarts_total{$C}[$WIN])) > 0" pod 1 x
  echo "oom killed in the window (last terminated reason)"
  q "max by (pod) (max_over_time(kube_pod_container_status_last_terminated_reason{reason=\"OOMKilled\",$C}[$WIN])) > 0" pod 1 x
  echo "/var used: start of window, end"
  q "last_over_time(($var_used)[$STEP:] offset $WIN)" node 1048576 MB   # offset only fits a selector or subquery
  q "$var_used" node 1048576 MB
} | tee ~/k8s-outputs/103-kit1-24h.txt
