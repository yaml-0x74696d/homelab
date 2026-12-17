#!/usr/bin/env bash
# step 3 on ctl-0: everything after adguard in one run, a RAM snapshot after each item
#   bash rest.sh              all items in order
#   bash rest.sh vaultwarden  only the named items (rerun after a fix)
# secrets live in ~/lab-secrets (0600), get made once and are never printed
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/k8s-outputs
exec > >(tee -a ~/k8s-outputs/97-step3-rest.txt) 2>&1
export KUBECONFIG=$HOME/.kube/kubelab.conf
S=sandbox
LB=10.10.0.20
SEC=$HOME/lab-secrets

# ---- helpers
secret() { [ -s "$SEC/$1" ] || (umask 077; openssl rand -hex "${2:-24}" | tr -d '\n' > "$SEC/$1"); }
chart() {   # name repo-url chart version namespace [helm args]
  local name=$1 url=$2 ch=$3 ver=$4 ns=$5; shift 5
  # an interrupted or failed first install blocks upgrade --install, start that one over
  local st; st=$(helm -n "$ns" status "$name" -o json 2>/dev/null | grep -o '"status":"[^"]*"' | head -1 | cut -d'"' -f4 || true)
  case $st in pending-install|failed) helm -n "$ns" history "$name" -o json | grep -q '"status":"deployed"' || helm -n "$ns" uninstall "$name" --wait >/dev/null;; esac
  helm repo add "${ch%%/*}" "$url" >/dev/null 2>&1 || true
  helm repo update "${ch%%/*}" >/dev/null
  helm upgrade --install "$name" "$ch" --version "$ver" -n "$ns" --create-namespace --wait --timeout 10m "$@" >/dev/null
  echo "$name $ver: $(helm -n "$ns" status "$name" -o json | grep -o '"status":"[^"]*"' | head -1)"
  kubectl -n "$ns" get pods -o wide --no-headers | awk '{print "  " $1, $2, $3, $7}'
}
code() { curl -s -m 5 -o /dev/null -w '%{http_code}' -H "Host: $1" "http://$LB$2"; }
leader() { for n in 1 2 3; do ssh "pg-$n" "curl -s -o /dev/null -w '%{http_code}' http://10.10.0.1$((3 + n)):8008/leader" </dev/null | grep -q 200 && { echo "pg-$n"; return; }; done; }
garage_key() {   # bucket key -> prints "id secret" to the caller's pipe only
  ssh "$S" "sudo podman exec garage /garage bucket info $1 >/dev/null 2>&1 || sudo podman exec garage /garage bucket create $1 >/dev/null
            sudo podman exec garage /garage key info $2 >/dev/null 2>&1 || sudo podman exec garage /garage key create $2 >/dev/null
            sudo podman exec garage /garage bucket allow --read --write $1 --key $2 >/dev/null
            sudo podman exec garage /garage key info --show-secret $2" </dev/null 2>/dev/null |
    awk -F': *' '/^Key ID/ {id=$2} /^Secret key/ {s=$2} END {print id, s}'
}
install -d -m 700 "$SEC"
for s in authentik-db authentik-admin vw-db vw-sso vw-admin grafana-admin pgadmin-admin; do secret "$s"; done
secret authentik-key 50
[ -s "$SEC/vw-rsa.pem" ] || (umask 077; openssl genrsa -out "$SEC/vw-rsa.pem" 2048 2>/dev/null)

# ---- items
item_dbs() {   # role + db per app on the patroni leader, passwords from ~/lab-secrets over ssh stdin
  local L; L=$(leader)
  for a in authentik:authentik-db vaultwarden:vw-db; do
    local r=${a%%:*} pw; pw=$(cat "$SEC/${a#*:}")
    printf "DO \$\$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '%s') THEN CREATE ROLE %s LOGIN; END IF; END \$\$;\nALTER ROLE %s PASSWORD '%s';\nSELECT 'CREATE DATABASE %s OWNER %s' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '%s')\\\\gexec\n" "$r" "$r" "$r" "$pw" "$r" "$r" "$r"
  done | ssh "$L" 'sudo -iu postgres psql -q -v ON_ERROR_STOP=1'
  ssh "$L" "sudo -iu postgres psql -Atc \"select datname || ' owner ' || pg_get_userbyid(datdba) from pg_database where datname in ('authentik','vaultwarden')\"" </dev/null
}

item_authentik() {
  kubectl create ns authentik --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  local id sk; read -r id sk < <(garage_key authentik-media authentik)
  [ -n "$sk" ] || { echo "no garage secret for authentik"; return 1; }
  kubectl -n authentik create secret generic authentik-env --dry-run=client -o yaml \
    --from-file=AUTHENTIK_SECRET_KEY="$SEC/authentik-key" \
    --from-file=AUTHENTIK_POSTGRESQL__PASSWORD="$SEC/authentik-db" \
    --from-file=AUTHENTIK_BOOTSTRAP_PASSWORD="$SEC/authentik-admin" \
    --from-file=VW_SSO_SECRET="$SEC/vw-sso" \
    --from-file=AUTHENTIK_STORAGE__S3__ACCESS_KEY=<(printf %s "$id") \
    --from-file=AUTHENTIK_STORAGE__S3__SECRET_KEY=<(printf %s "$sk") | kubectl apply -f - >/dev/null
  kubectl apply -f authentik-blueprint.yaml >/dev/null
  chart authentik https://charts.goauthentik.io authentik/authentik 2026.11.0 authentik -f authentik-values.yaml
  # the worker applies the lab blueprint after its migrations: the vaultwarden oidc config shows up when it's done
  for i in $(seq 1 60); do [ "$(code auth.lab.internal /application/o/vaultwarden/.well-known/openid-configuration)" = 200 ] && break; sleep 5; done
  echo "auth.lab.internal ready: $(code auth.lab.internal /-/health/ready/), vaultwarden oidc: $(code auth.lab.internal /application/o/vaultwarden/.well-known/openid-configuration)"
}

item_forward_auth() {
  kubectl apply -f adguard.yaml -f forward-auth.yaml >/dev/null
  kubectl -n dns rollout status deploy/adguard --timeout=3m >/dev/null
  # no login yet = redirect to authentik
  echo "dns.lab.internal: $(curl -s -m 5 -o /dev/null -w '%{http_code} -> %{redirect_url}' -H 'Host: dns.lab.internal' http://$LB/)"
}

item_vaultwarden() {
  kubectl create ns vault --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  if [ ! -s "$SEC/vw-admin.argon2" ]; then
    # same argon2 settings as vaultwarden's own 'hash' (bitwarden preset), token in via stdin
    (umask 077; { cat "$SEC/vw-admin"; echo; } | kubectl -n vault run "argon2-$RANDOM" --rm -i --quiet --restart=Never --image=docker.io/alpine:3.23 -- \
      sh -c 'apk add -q argon2 >/dev/null; read -r t; printf %s "$t" | argon2 "$(head -c 32 /dev/urandom | base64)" -e -id -k 65540 -t 3 -p 4' | tr -d '\r\n' > "$SEC/vw-admin.argon2")
  fi
  grep -q '^\$argon2id\$' "$SEC/vw-admin.argon2" || { echo "argon2 hash missing"; rm -f "$SEC/vw-admin.argon2"; return 1; }
  kubectl -n vault create secret generic vaultwarden --dry-run=client -o yaml \
    --from-file=DATABASE_URL=<(printf 'postgresql://vaultwarden:%s@10.10.0.30:5432/vaultwarden' "$(cat "$SEC/vw-db")") \
    --from-file=ADMIN_TOKEN="$SEC/vw-admin.argon2" \
    --from-file=SSO_CLIENT_SECRET="$SEC/vw-sso" | kubectl apply -f - >/dev/null
  kubectl -n vault create secret generic vaultwarden-rsa --dry-run=client -o yaml --from-file=rsa_key.pem="$SEC/vw-rsa.pem" | kubectl apply -f - >/dev/null
  kubectl apply -f vaultwarden.yaml >/dev/null
  kubectl -n vault rollout status deploy/vaultwarden --timeout=3m >/dev/null
  kubectl -n vault get pods -o wide --no-headers | awk '{print "  " $1, $2, $3, $7}'
  echo "vault.lab.internal /alive: $(code vault.lab.internal /alive), /admin: $(curl -s -m 5 -o /dev/null -w '%{http_code} -> %{redirect_url}' -H 'Host: vault.lab.internal' http://$LB/admin)"
  echo "tables in vaultwarden db: $(ssh "$(leader)" "sudo -iu postgres psql -d vaultwarden -Atc \"select count(*) from pg_tables where schemaname = 'public'\"" </dev/null)"
  kubectl -n vault logs deploy/vaultwarden --tail=5
}

item_sandbox_tools() {
  # read-only kubeconfig for headlamp (cluster role view)
  kubectl create ns headlamp --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  kubectl -n headlamp create sa headlamp --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  kubectl create clusterrolebinding headlamp-view --clusterrole=view --serviceaccount=headlamp:headlamp --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  printf 'apiVersion: v1\nkind: Secret\nmetadata: {name: headlamp-token, namespace: headlamp, annotations: {kubernetes.io/service-account.name: headlamp}}\ntype: kubernetes.io/service-account-token\n' | kubectl apply -f - >/dev/null
  for i in $(seq 1 10); do kubectl -n headlamp get secret headlamp-token -o jsonpath='{.data.token}' | grep -q . && break; sleep 1; done
  local ca tok
  ca=$(kubectl config view --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
  tok=$(kubectl -n headlamp get secret headlamp-token -o jsonpath='{.data.token}' | base64 -d)
  printf 'apiVersion: v1\nkind: Config\nclusters: [{name: k8s-lab, cluster: {server: "https://10.10.0.10:6443", certificate-authority-data: %s}}]\nusers: [{name: headlamp, user: {token: %s}}]\ncontexts: [{name: k8s-lab, context: {cluster: k8s-lab, user: headlamp}}]\ncurrent-context: k8s-lab\n' "$ca" "$tok" |
    ssh "$S" 'sudo podman secret create --replace headlamp-kubeconfig - >/dev/null'
  for s in grafana-admin pgadmin-admin; do ssh "$S" "sudo podman secret create --replace $s - >/dev/null" < "$SEC/$s"; done
  ssh "$S" 'sudo bash -s' < sandbox-tools.sh
}

item_kube_state_metrics() { chart kube-state-metrics https://prometheus-community.github.io/helm-charts prometheus-community/kube-state-metrics 9.2.0 monitoring; }
item_node_exporter() { chart node-exporter https://prometheus-community.github.io/helm-charts prometheus-community/prometheus-node-exporter 6.0.0 monitoring; }
item_alloy() {
  chart alloy https://grafana.github.io/helm-charts grafana/alloy 1.16.1 monitoring -f alloy-values.yaml
  sleep 60   # a few scrape rounds
  echo "series in prometheus by job:"
  ssh "$S" "curl -s 'http://127.0.0.1:9090/api/v1/query' --data-urlencode 'query=count by (job) ({cluster=\"k8s-lab\"})'" </dev/null | grep -o '"job":"[^"]*"},"value":\[[^,]*,"[0-9]*"' | sed 's/"value":\[[^,]*,/ /; s/[{}"]//g'
}
item_flux() { chart flux https://fluxcd-community.github.io/helm-charts fluxcd-community/flux2 2.20.0 flux-system; }
item_kured() { chart kured https://kubereboot.github.io/charts kubereboot/kured 6.1.0 kube-system; }
item_descheduler() { chart descheduler https://kubernetes-sigs.github.io/descheduler/ descheduler/descheduler 0.37.0 kube-system; }
item_kyverno() { chart kyverno https://kyverno.github.io/kyverno/ kyverno/kyverno 3.9.2 kyverno; }
item_trivy() { chart trivy-operator https://aquasecurity.github.io/helm-charts/ aqua/trivy-operator 0.39.0 trivy-system; }
item_velero() {
  kubectl create ns velero --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  local id sk; read -r id sk < <(garage_key velero velero)
  [ -n "$sk" ] || { echo "no garage secret for velero"; return 1; }
  kubectl -n velero create secret generic velero-s3 --dry-run=client -o yaml \
    --from-file=cloud=<(printf '[default]\naws_access_key_id=%s\naws_secret_access_key=%s\n' "$id" "$sk") | kubectl apply -f - >/dev/null
  chart velero https://vmware-tanzu.github.io/helm-charts vmware-tanzu/velero 12.2.5 velero -f velero-values.yaml
  # test backup of the dns namespace into garage
  printf 'apiVersion: velero.io/v1\nkind: Backup\nmetadata: {name: lab-test-dns, namespace: velero}\nspec: {includedNamespaces: [dns], ttl: 72h0m0s}\n' | kubectl apply -f - >/dev/null
  for i in $(seq 1 30); do p=$(kubectl -n velero get backup lab-test-dns -o jsonpath='{.status.phase}'); case $p in Completed|Failed|PartiallyFailed) break;; esac; sleep 5; done
  echo "storage location: $(kubectl -n velero get backupstoragelocation default -o jsonpath='{.status.phase}'), test backup: $p, items: $(kubectl -n velero get backup lab-test-dns -o jsonpath='{.status.progress.itemsBackedUp}')"
}
item_kube_bench() {
  kubectl delete job kube-bench --ignore-not-found >/dev/null
  kubectl apply -f https://raw.githubusercontent.com/aquasecurity/kube-bench/v0.17.0/job.yaml >/dev/null
  kubectl wait --for=condition=complete job/kube-bench --timeout=5m >/dev/null || echo "kube-bench job didn't complete"
  kubectl logs job/kube-bench | grep -A6 '^== Summary total' || kubectl logs job/kube-bench | tail -15
}

# ---- run
all=(dbs authentik forward-auth vaultwarden sandbox-tools kube-state-metrics node-exporter alloy flux kured descheduler kyverno trivy velero kube-bench)
items=("$@"); [ ${#items[@]} -gt 0 ] || items=("${all[@]}")
for it in "${items[@]}"; do
  echo; echo "######## $it ($(date -u +%T) UTC)"
  "item_${it//-/_}"
  bash ./step3-ram.sh "$it" >/dev/null   # full snapshot goes to 94, one line per node here
  tail -n +2 ~/k8s-outputs/94-step3-ram.txt | grep -E '^kube-[123] ' | tail -3 | awk '{print "  ram " $1, $2, $3}'
done
echo; echo "######## done $(date -u +%T) UTC"
