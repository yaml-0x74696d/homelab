#!/usr/bin/env bash
# on the sandbox as root: garage v2.6.0 single node as a podman quadlet, s3 on :3900 for the lan
# secrets are made here and stay in the 0600 toml, nothing is printed
set -euo pipefail
GARAGE_TAG=v2.6.0
# debian 13 ships podman 5.4 (quadlets since 4.4), the sandbox had none
command -v podman >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q podman >/dev/null
podman --version
install -d -m 700 /var/lib/garage/meta /var/lib/garage/data
if [ ! -f /etc/garage.toml ]; then
  umask 077
  cat > /etc/garage.toml <<TOML
metadata_dir = "/var/lib/garage/meta"
data_dir = "/var/lib/garage/data"
db_engine = "sqlite"
replication_factor = 1

# one node: rpc stays on loopback
rpc_bind_addr = "127.0.0.1:3901"
rpc_public_addr = "127.0.0.1:3901"
rpc_secret = "$(openssl rand -hex 32)"

[s3_api]
s3_region = "garage"
api_bind_addr = "[::]:3900"
root_domain = ".s3.garage.lab"

# admin api + metrics only from the box itself
[admin]
api_bind_addr = "127.0.0.1:3903"
admin_token = "$(openssl rand -base64 32)"
metrics_token = "$(openssl rand -base64 32)"
TOML
fi
install -d /etc/containers/systemd
cat > /etc/containers/systemd/garage.container <<UNIT
[Unit]
Description=garage s3 (k8s lab)

[Container]
Image=docker.io/dxflrs/garage:$GARAGE_TAG
ContainerName=garage
Network=host
Volume=/etc/garage.toml:/etc/garage.toml:ro
Volume=/var/lib/garage:/var/lib/garage
# --single-node sets the layout up on the first start
Exec=/garage server --single-node

[Service]
Restart=always

[Install]
WantedBy=multi-user.target
UNIT
# quadlet syntax check before systemd sees it
gen=/usr/lib/systemd/system-generators/podman-system-generator
[ -x "$gen" ] && "$gen" --dryrun >/dev/null
systemctl daemon-reload
systemctl start garage
for i in $(seq 1 30); do podman exec garage /garage status >/dev/null 2>&1 && break; sleep 2; done
podman exec garage /garage status
# one bucket + key per app, authentik's media first
podman exec garage /garage bucket info authentik-media >/dev/null 2>&1 || podman exec garage /garage bucket create authentik-media
podman exec garage /garage key info authentik >/dev/null 2>&1 || podman exec garage /garage key create authentik | grep -vi secret
podman exec garage /garage bucket allow --read --write authentik-media --key authentik
podman exec garage /garage bucket info authentik-media | grep -vi secret
ss -ltnp | grep -E ':390[0-3]'
