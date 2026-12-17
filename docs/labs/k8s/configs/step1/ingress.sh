#!/usr/bin/env bash
# step 1 on ctl-0: traefik (3 replicas, .20 from kube-vip) + whoami, then curl through .20
# run from the dir with traefik-values.yaml + whoami.yaml: bash ingress.sh
set -euo pipefail
cd "$(dirname "$0")"
export KUBECONFIG=$HOME/.kube/kubelab.conf
TRAEFIK_CHART=43.2.0
LB_IP=10.10.0.20

helm repo add traefik https://traefik.github.io/charts >/dev/null 2>&1 || true
helm repo update traefik >/dev/null
helm upgrade --install traefik traefik/traefik --version "$TRAEFIK_CHART" -n traefik --create-namespace -f traefik-values.yaml --wait --timeout 5m
kubectl apply -f whoami.yaml
kubectl -n demo rollout status deploy/whoami --timeout=3m
kubectl -n traefik get pods -o wide
kubectl -n demo get pods -o wide
kubectl -n traefik get svc traefik

# traefik picks up the ingress a few seconds after it exists (round 6): wait for a 200, not for the rollout
for i in $(seq 1 30); do
  [ "$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://$LB_IP/")" = 200 ] && break
  sleep 2
done
echo "6 requests to $LB_IP:"
for i in 1 2 3 4 5 6; do curl -s -m 2 "http://$LB_IP/" | awk '/^Hostname:/ {h=$2} END {print h}'; done
