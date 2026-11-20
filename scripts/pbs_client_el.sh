#!/usr/bin/env bash
# proxmox-backup-client for el10: upstream ships no rpm, so build it in a throwaway el10 container.
# writes the binary, its sha256 and the linked libs to <out-dir>, roles/pbs installs it on the el vms.
#   pbs_client_el.sh <out-dir>
# dials (env): PBS_CLIENT_REF, PBS_CLIENT_REPO, PBS_CLIENT_IMAGE, CONTAINER_CLI
set -euo pipefail

out=${1:?usage: pbs_client_el.sh <out-dir>}
ref=${PBS_CLIENT_REF:-v4.1.8}                 # tag to build, match the pbs server's major version
repo=${PBS_CLIENT_REPO:-https://git.proxmox.com/git/proxmox-backup.git}   # the github mirror stopped at 3.2
image=${PBS_CLIENT_IMAGE:-docker.io/library/almalinux:10}
cli=${CONTAINER_CLI:-podman}

mkdir -p "$out"
out=$(cd "$out" && pwd)

# crb has most of the -devel packages. the repo's .cargo/config points cargo at debian's packaged crates, so it goes
"$cli" run --rm -i -v "$out:/out:Z" -e REF="$ref" -e REPO="$repo" "$image" bash -euo pipefail -s <<'EOS'
dnf -y -q install dnf-plugins-core
dnf config-manager --set-enabled crb
dnf -y -q install git gcc make clang pkgconf-pkg-config rust cargo \
    openssl-devel libacl-devel fuse3-devel libuuid-devel systemd-devel zlib-devel libzstd-devel
rustc --version
git clone -q --depth 1 --branch "$REF" "$REPO" /src
cd /src
rm -rf .cargo Cargo.lock
cargo build --release -p proxmox-backup-client
install -m 0755 target/release/proxmox-backup-client /out/proxmox-backup-client
ldd /out/proxmox-backup-client > /out/ldd.txt
/out/proxmox-backup-client --version
EOS

(cd "$out" && sha256sum proxmox-backup-client > proxmox-backup-client.sha256)
echo "built $ref -> $out/proxmox-backup-client"
cat "$out/proxmox-backup-client.sha256"
echo "libs it needs on the guest (ldd.txt):"
cat "$out/ldd.txt"
