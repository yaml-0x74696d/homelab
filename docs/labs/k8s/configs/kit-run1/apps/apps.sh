#!/usr/bin/env bash
# kit run 1 on ctl-0: the step 3 workload on the kubeadm cluster, with tim's placement rules
#   bash apps.sh              all items in order
#   bash apps.sh vaultwarden  only the named items (rerun after a fix)
# placement: pairs = 1 on kube-3 + 1 on kube-1/2 (hard), kube-3 stuff = preferred (soft), small stuff anywhere
# secrets live in ~/lab-secrets (0600), made once in step 3, never printed
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ~/k8s-outputs
exec > >(tee -a ~/k8s-outputs/101-kit1-apps.txt) 2>&1
export KUBECONFIG=$HOME/.kube/kubelab.conf
S=sandbox
LB=10.10.0.20
SEC=$HOME/lab-secrets
BIG=kube-3
SMALL="kube-1 kube-2"
SIDE=homelab/side
ROUTE_TRIES=15   # traefik picks up new ingresses async
ROUTE_DELAY=2    # seconds

# ---- helpers
secret() { [ -s "$SEC/$1" ] || (umask 077; openssl rand -hex "${2:-24}" | tr -d '\n' > "$SEC/$1"); }
ns() {   # name [psa level], warn always at restricted
  kubectl create ns "$1" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  kubectl label ns "$1" --overwrite pod-security.kubernetes.io/enforce="${2:-baseline}" pod-security.kubernetes.io/warn=restricted >/dev/null
}
chart() {   # name repo-url chart version namespace [helm args]; repo-url "" for oci
  local name=$1 url=$2 ch=$3 ver=$4 ns=$5; shift 5
  # an interrupted or failed first install blocks upgrade --install, start that one over
  local st; st=$(helm -n "$ns" status "$name" -o json 2>/dev/null | grep -o '"status":"[^"]*"' | head -1 | cut -d'"' -f4 || true)
  case $st in pending-install|failed) helm -n "$ns" history "$name" -o json | grep -q '"status":"deployed"' || helm -n "$ns" uninstall "$name" --wait >/dev/null;; esac
  if [ -n "$url" ]; then helm repo add "${ch%%/*}" "$url" >/dev/null 2>&1 || true
    helm repo update "${ch%%/*}" >/dev/null; fi
  helm upgrade --install "$name" "$ch" --version "$ver" -n "$ns" --wait --timeout 10m "$@" >/dev/null
  echo "$name $ver: $(helm -n "$ns" status "$name" -o json | grep -o '"status":"[^"]*"' | head -1)"
}
pods() { kubectl -n "$1" get pods --no-headers -o custom-columns=N:.metadata.name,S:.status.phase,NODE:.spec.nodeName | sed 's/^/  /'; }
pair() {   # ns deployment: 2 replicas, never on one node, one per side. helm upgrades drop this patch
  local sel; sel=$(kubectl -n "$1" get deploy "$2" -o jsonpath='{.spec.selector.matchLabels}')
  kubectl -n "$1" patch deploy "$2" --type=merge -p "{\"spec\":{\"replicas\":2,\"template\":{\"spec\":{
    \"affinity\":{\"podAntiAffinity\":{\"requiredDuringSchedulingIgnoredDuringExecution\":[{\"labelSelector\":{\"matchLabels\":$sel},\"topologyKey\":\"kubernetes.io/hostname\"}]}},
    \"topologySpreadConstraints\":[{\"labelSelector\":{\"matchLabels\":$sel},\"topologyKey\":\"$SIDE\",\"maxSkew\":1,\"whenUnsatisfiable\":\"DoNotSchedule\",\"nodeTaintsPolicy\":\"Honor\",\"matchLabelKeys\":[\"pod-template-hash\"]}]}}}}" >/dev/null
  kubectl -n "$1" rollout status deploy "$2" --timeout=5m >/dev/null
}
prefer_big() {   # ns [deployment...]: preferred on kube-3, runs elsewhere while it's down
  local d ds=("${@:2}")
  [ ${#ds[@]} -gt 0 ] || mapfile -t ds < <(kubectl -n "$1" get deploy -o name | cut -d/ -f2)
  for d in "${ds[@]}"; do
    kubectl -n "$1" patch deploy "$d" --type=merge -p "{\"spec\":{\"template\":{\"spec\":{\"affinity\":{\"nodeAffinity\":{\"preferredDuringSchedulingIgnoredDuringExecution\":[{\"weight\":100,\"preference\":{\"matchExpressions\":[{\"key\":\"$SIDE\",\"operator\":\"In\",\"values\":[\"big\"]}]}}]}}}}}}" >/dev/null
  done
  for d in "${ds[@]}"; do kubectl -n "$1" rollout status deploy "$d" --timeout=5m >/dev/null; done
}
code() { curl -s -m 5 -o /dev/null -w '%{http_code}' -H "Host: $1" "http://$LB$2"; }
# retry until the route answers with the wanted code (or give up and print the last)
wait_code() { local c; for _ in $(seq "$ROUTE_TRIES"); do c=$(code "$1" "$2"); [ "$c" = "$3" ] && break; sleep "$ROUTE_DELAY"; done; echo "$c"; }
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
item_labels() {
  kubectl label node "$BIG" "$SIDE=big" --overwrite >/dev/null
  for n in $SMALL; do kubectl label node "$n" "$SIDE=small" --overwrite >/dev/null; done
  kubectl get nodes -L "$SIDE" --no-headers | awk '{print "  " $1, $NF}'
  ns traefik   # the kit made it, psa labels only
}

item_system() {   # kubeadm + kit pieces: coredns + cilium-operator as pairs, hubble on kube-3
  pair kube-system coredns
  pair kube-system cilium-operator
  prefer_big kube-system hubble-relay hubble-ui
  pods kube-system | grep -E 'coredns|cilium-operator|hubble'
}

item_dbs() {   # role + db per app on the patroni leader, passwords from ~/lab-secrets over ssh stdin
  local L; L=$(leader)
  for a in authentik:authentik-db vaultwarden:vw-db; do
    local r=${a%%:*} pw; pw=$(cat "$SEC/${a#*:}")
    printf "DO \$\$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '%s') THEN CREATE ROLE %s LOGIN; END IF; END \$\$;\nALTER ROLE %s PASSWORD '%s';\nSELECT 'CREATE DATABASE %s OWNER %s' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '%s')\\\\gexec\n" "$r" "$r" "$r" "$pw" "$r" "$r" "$r"
  done | ssh "$L" 'sudo -iu postgres psql -q -v ON_ERROR_STOP=1'
  ssh "$L" "sudo -iu postgres psql -Atc \"select datname || ' owner ' || pg_get_userbyid(datdba) from pg_database where datname in ('authentik','vaultwarden')\"" </dev/null
}

item_authentik() {
  ns authentik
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
  local d; for d in $(kubectl -n authentik get deploy -o name | cut -d/ -f2); do pair authentik "$d"; done
  pods authentik
  # the worker applies the lab blueprint after its migrations: the vaultwarden oidc config shows up when it's done
  for i in $(seq 1 60); do [ "$(code auth.lab.internal /application/o/vaultwarden/.well-known/openid-configuration)" = 200 ] && break; sleep 5; done
  echo "auth.lab.internal ready: $(code auth.lab.internal /-/health/ready/), vaultwarden oidc: $(code auth.lab.internal /application/o/vaultwarden/.well-known/openid-configuration)"
}

item_adguard() {
  ns dns
  kubectl apply -f adguard.yaml >/dev/null
  kubectl -n dns rollout status deploy/adguard --timeout=3m >/dev/null
  pods dns
  echo "svc: $(kubectl -n dns get svc adguard -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
  # the blocklist loads a few seconds after start
  for i in $(seq 1 30); do [ "$(dig +short +time=2 +tries=1 @10.10.0.21 doubleclick.net)" = 0.0.0.0 ] && break; sleep 2; done
  echo "example.com udp: $(dig +short +time=2 @10.10.0.21 example.com | head -1), tcp: $(dig +short +tcp +time=2 @10.10.0.21 example.com | head -1)"
  echo "doubleclick.net: $(dig +short +time=2 @10.10.0.21 doubleclick.net), vault.lab.internal: $(dig +short +time=2 @10.10.0.21 vault.lab.internal)"
}

item_forward_auth() {
  kubectl apply -f forward-auth.yaml >/dev/null
  # no login yet = redirect to authentik
  wait_code dns.lab.internal / 302 >/dev/null
  echo "dns.lab.internal: $(curl -s -m 5 -o /dev/null -w '%{http_code} -> %{redirect_url}' -H 'Host: dns.lab.internal' http://$LB/)"
}

item_vaultwarden() {
  ns vault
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
  pods vault
  echo "vault.lab.internal /alive: $(wait_code vault.lab.internal /alive 200), /admin: $(curl -s -m 5 -o /dev/null -w '%{http_code} -> %{redirect_url}' -H 'Host: vault.lab.internal' http://$LB/admin)"
  echo "tables in vaultwarden db: $(ssh "$(leader)" "sudo -iu postgres psql -d vaultwarden -Atc \"select count(*) from pg_tables where schemaname = 'public'\"" </dev/null)"
}

item_sandbox_tools() {
  # read-only kubeconfig for headlamp (cluster role view), new cluster = new ca + token
  ns headlamp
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

item_kube_state_metrics() { ns monitoring privileged; chart kube-state-metrics https://prometheus-community.github.io/helm-charts prometheus-community/kube-state-metrics 9.2.0 monitoring; pods monitoring; }
item_node_exporter() { ns monitoring privileged; chart node-exporter https://prometheus-community.github.io/helm-charts prometheus-community/prometheus-node-exporter 6.0.0 monitoring; }
item_alloy() {
  ns monitoring privileged
  chart alloy https://grafana.github.io/helm-charts grafana/alloy 1.16.1 monitoring -f alloy-values.yaml
  pods monitoring
  sleep 60   # a few scrape rounds
  echo "series in prometheus by job:"
  ssh "$S" "curl -s 'http://127.0.0.1:9090/api/v1/query' --data-urlencode 'query=count by (job) ({cluster=\"k8s-kubeadm\"})'" </dev/null | grep -o '"job":"[^"]*"},"value":\[[^,]*,"[0-9]*"' | sed 's/"value":\[[^,]*,/ /; s/[{}"]//g'
}
item_flux() { ns flux-system; chart flux https://fluxcd-community.github.io/helm-charts fluxcd-community/flux2 2.20.0 flux-system; prefer_big flux-system; pods flux-system; }
item_descheduler() { chart descheduler https://kubernetes-sigs.github.io/descheduler/ descheduler/descheduler 0.37.0 kube-system -f descheduler-values.yaml; }
item_trivy() { ns trivy-system privileged; chart trivy-operator https://aquasecurity.github.io/helm-charts/ aqua/trivy-operator 0.39.0 trivy-system -f trivy-values.yaml; prefer_big trivy-system; pods trivy-system; }
item_velero() {
  ns velero
  local id sk; read -r id sk < <(garage_key velero velero)
  [ -n "$sk" ] || { echo "no garage secret for velero"; return 1; }
  kubectl -n velero create secret generic velero-s3 --dry-run=client -o yaml \
    --from-file=cloud=<(printf '[default]\naws_access_key_id=%s\naws_secret_access_key=%s\n' "$id" "$sk") | kubectl apply -f - >/dev/null
  chart velero https://vmware-tanzu.github.io/helm-charts vmware-tanzu/velero 12.2.5 velero -f velero-values.yaml
  prefer_big velero
  pods velero
  # test backup of the dns namespace into garage (same bucket as the k3s run, so its own name)
  printf 'apiVersion: velero.io/v1\nkind: Backup\nmetadata: {name: kit1-test-dns, namespace: velero}\nspec: {includedNamespaces: [dns], ttl: 72h0m0s}\n' | kubectl apply -f - >/dev/null
  local p; for i in $(seq 1 30); do p=$(kubectl -n velero get backup kit1-test-dns -o jsonpath='{.status.phase}'); case $p in Completed|Failed|PartiallyFailed) break;; esac; sleep 5; done
  echo "storage location: $(kubectl -n velero get backupstoragelocation default -o jsonpath='{.status.phase}'), test backup: $p, items: $(kubectl -n velero get backup kit1-test-dns -o jsonpath='{.status.progress.itemsBackedUp}')"
}

item_cnpg() {   # cert-manager + cnpg operator + barman cloud plugin, then the pg-test cluster with backups to garage
  ns cert-manager
  chart cert-manager "" oci://quay.io/jetstack/charts/cert-manager v1.21.3 cert-manager --set crds.enabled=true
  ns cnpg-system
  chart cnpg https://cloudnative-pg.github.io/charts cnpg/cloudnative-pg 0.30.0 cnpg-system
  chart plugin-barman-cloud https://cloudnative-pg.github.io/charts cnpg/plugin-barman-cloud 0.9.0 cnpg-system
  ns pg
  local id sk; read -r id sk < <(garage_key cnpg cnpg)
  [ -n "$sk" ] || { echo "no garage secret for cnpg"; return 1; }
  kubectl -n pg create secret generic cnpg-s3 --dry-run=client -o yaml --from-literal=REGION=garage \
    --from-file=ACCESS_KEY_ID=<(printf %s "$id") --from-file=ACCESS_SECRET_KEY=<(printf %s "$sk") | kubectl apply -f - >/dev/null
  kubectl apply -f cnpg.yaml >/dev/null
  kubectl -n pg wait cluster/pg-test --for=condition=Ready --timeout=10m >/dev/null || echo "pg-test not ready after 10m"
  pods pg
  echo "primary: $(kubectl -n pg get cluster pg-test -o jsonpath='{.status.currentPrimary}'), archiving: $(kubectl -n pg get cluster pg-test -o jsonpath='{.status.conditions[?(@.type=="ContinuousArchiving")].status}')"
  # first base backup, the restore test needs one
  printf 'apiVersion: postgresql.cnpg.io/v1\nkind: Backup\nmetadata: {name: kit1-base, namespace: pg}\nspec:\n  cluster: {name: pg-test}\n  method: plugin\n  pluginConfiguration: {name: barman-cloud.cloudnative-pg.io}\n' | kubectl apply -f - >/dev/null
  local p; for _ in $(seq 1 60); do p=$(kubectl -n pg get backup kit1-base -o jsonpath='{.status.phase}'); case $p in completed|failed) break;; esac; sleep 5; done
  echo "base backup: $p"
  pods cert-manager; pods cnpg-system
}

item_kube_bench() {   # one job per node, full logs into the output
  local n
  for n in $BIG $SMALL; do
    kubectl delete job "kube-bench-$n" --ignore-not-found >/dev/null
    curl -fsS https://raw.githubusercontent.com/aquasecurity/kube-bench/v0.17.0/job.yaml |
      sed "s/^  name: kube-bench$/  name: kube-bench-$n/; s/^    spec:$/    spec:\n      nodeName: $n/" | kubectl apply -f - >/dev/null
  done
  for n in $BIG $SMALL; do
    kubectl wait --for=condition=complete "job/kube-bench-$n" --timeout=5m >/dev/null || echo "kube-bench on $n didn't complete"
    echo "== kube-bench $n"; kubectl logs "job/kube-bench-$n"
  done
}
item_placement() {   # who runs where, per node
  kubectl get pods -A --no-headers --field-selector=status.phase=Running -o custom-columns=NODE:.spec.nodeName,P:.metadata.namespace,N:.metadata.name |
    awk '{print $1, $2 "/" $3}' | sort | awk '$1 != n {n = $1; print n} {print "  " $2}'
}

# ---- run
all=(labels system dbs adguard authentik forward-auth vaultwarden sandbox-tools kube-state-metrics node-exporter alloy flux descheduler trivy velero cnpg kube-bench placement)
items=("$@"); [ ${#items[@]} -gt 0 ] || items=("${all[@]}")
for it in "${items[@]}"; do
  echo; echo "######## $it ($(date -u +%T) UTC)"
  "item_${it//-/_}"
done
echo; echo "######## done $(date -u +%T) UTC"
