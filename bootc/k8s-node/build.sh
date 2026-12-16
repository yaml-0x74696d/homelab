#!/usr/bin/env bash
set -euo pipefail

image_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
output_dir="$image_dir/../../dist/bootc"
alma_repository=quay.io/almalinuxorg/almalinux-bootc
digest_pattern='sha256:[a-f0-9]{64}'
podman=(sudo '--preserve-env=http_proxy,https_proxy,no_proxy,HTTP_PROXY,HTTPS_PROXY,NO_PROXY' podman)

die() {
  printf '%s\n' "$*" >&2
  exit 1
}

registry_settings() {
  local proxy_exclusions=${no_proxy:-${NO_PROXY:-}}
  registry_url=$1
  [[ $registry_url =~ ^https?://([a-zA-Z0-9.-]+)(:[0-9]+)?/[a-z0-9._/-]+$ ]] \
    || die 'set the registry as http(s)://host[:port]/repository'
  registry_host=${BASH_REMATCH[1]}
  repository=${registry_url#*://}
  repo_path=${repository#*/}
  registry_origin=${registry_url%/"$repo_path"}
  tls_verify=true
  if [[ $registry_url == http://* ]]; then
    tls_verify=false
  fi
  export no_proxy="${proxy_exclusions:+$proxy_exclusions,}$registry_host"
  export NO_PROXY=$no_proxy
}

check_tag_available() {
  local status
  status=$(curl --silent --show-error --noproxy "$registry_host" \
    --header 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.docker.distribution.manifest.list.v2+json' \
    --output "$work_dir/registry.json" --write-out '%{http_code}' \
    "$registry_origin/v2/$repo_path/manifests/$tag")
  if [[ $status == 200 ]]; then
    die "registry tag already exists: $repository:$tag"
  fi
  if [[ $status != 404 ]] || ! jq -e 'any(.errors[]; .code == "MANIFEST_UNKNOWN" or .code == "NAME_UNKNOWN")' \
    "$work_dir/registry.json" >/dev/null; then
    die "could not verify tag availability (HTTP $status)"
  fi
}

check_lab_values() {
  local image_id=$1 values_file=$2 result=0
  # scan the built filesystem without putting private values in the build context or logs
  # shellcheck disable=SC2016
  "${podman[@]}" run --rm --interactive --network=none --no-hosts --no-hostname --dns=none --image-volume=ignore \
    --read-only --read-only-tmpfs=false --entrypoint /bin/sh "$image_id" -ec '
      for directory in /etc /usr /var /boot /opt /root /home; do
        if [ -d "$directory" ]; then set -- "$@" "$directory"; fi
      done
      test "$#" -gt 0 || exit 2
      exec grep -ralFf /dev/stdin "$@" >/dev/null
    ' < "$values_file" || result=$?
  case $result in
    1) return 0 ;;
    0) die 'the image contains a lab-specific value' ;;
    *) die "could not scan the image for lab-specific values (exit $result)" ;;
  esac
}

publish() {
  [[ $# == 5 ]] || die 'usage: build.sh publish BASE_DIGEST K8S_MINOR REVISION REGISTRY_URL LAB_VALUES_FILE'
  local base_digest=$1 minor=$2 revision=$3 values_file=$5
  [[ $base_digest =~ ^${digest_pattern}$ ]] || die 'use the AlmaLinux 10 v2 manifest digest (sha256:...)'
  [[ $minor =~ ^v1\.[0-9]+$ ]] || die 'use a Kubernetes minor such as v1.37'
  [[ $revision =~ ^[1-9][0-9]*$ ]] || die 'use a positive build revision'
  registry_settings "$4"
  [[ -f $values_file && -r $values_file && -s $values_file ]] || die 'provide a file of lab-specific values to scan for'
  if grep -q '^[[:space:]]*$' "$values_file"; then
    die 'the lab values file must contain one literal per line, without blank lines'
  fi

  tag="$minor-$(date -u +%Y%m%d).$revision"
  local release_dir="$output_dir/$tag" base_image="$alma_repository@$base_digest"
  local image_id published_digest
  local lock_dir="${XDG_CACHE_HOME:-$HOME/.cache}/homelab-bootc"
  mkdir -p -- "$lock_dir" "$output_dir"
  exec 9>"$lock_dir/publish.lock"
  flock 9
  [[ ! -e $release_dir ]] || die "release output already exists: $release_dir"
  check_tag_available

  "${podman[@]}" build --network=host --pull=always --no-cache \
    --iidfile "$work_dir/image-id" \
    --build-arg "BASE_IMAGE=$base_image" --build-arg "K8S_MINOR=$minor" "$image_dir"
  image_id=$(<"$work_dir/image-id")
  check_lab_values "$image_id" "$values_file"
  "${podman[@]}" run --rm --entrypoint rpm "$image_id" \
    -q --qf '%{NAME}\t%{VERSION}\t%{RELEASE}\t%{ARCH}\n' kubeadm kubelet kubectl cri-o \
    | jq -Rn '[inputs | split("\t") | {name: .[0], version: .[1], release: .[2], arch: .[3]}]' \
    > "$work_dir/packages.json"
  jq -e --arg minor "${minor#v}" '
    length == 4 and all(.[]; .version | startswith($minor + ".")) and
    ([.[] | select(.name != "cri-o") | .version] | unique | length == 1)
  ' "$work_dir/packages.json" >/dev/null || die 'Kubernetes and CRI-O packages do not match the requested versions'

  check_tag_available
  "${podman[@]}" push --tls-verify="$tls_verify" --digestfile "$work_dir/published-digest" \
    "$image_id" "docker://$repository:$tag"
  published_digest=$(<"$work_dir/published-digest")
  [[ $published_digest =~ ^${digest_pattern}$ ]] || die 'registry push did not return a valid digest'
  jq -n --arg base_image "$base_image" --arg minor "$minor" --arg tag "$tag" \
    --arg registry "$registry_url" --arg image "$repository@$published_digest" \
    --slurpfile packages "$work_dir/packages.json" \
    '{base_image: $base_image, kubernetes_minor: $minor, tag: $tag, registry: $registry, image: $image, packages: $packages[0]}' \
    > "$work_dir/release.json"
  mkdir -- "$release_dir"
  mv -- "$work_dir/release.json" "$release_dir/release.json"
  cat -- "$release_dir/release.json"
  printf 'Release record: %s\n' "$release_dir/release.json"
}

qcow2() {
  [[ $# == 3 ]] || die 'usage: build.sh qcow2 RELEASE_JSON BUILDER_IMAGE INSTALL_CONFIG'
  local release=$1 builder=$2 config image output staging
  config=$(realpath -e -- "$3")
  [[ -f $config ]] || die 'provide the bootc-image-builder TOML config for the test VM'
  registry_settings "$(jq -er '.registry' "$release")"
  image=$(jq -er '.image' "$release")
  [[ $image == "$repository@"* && ${image##*@} =~ ^${digest_pattern}$ ]] \
    || die 'release image must use a digest from the recorded registry repository'
  output=$(cd -- "$(dirname -- "$release")" && pwd)
  exec 8>"$output/.qcow2.lock"
  flock 8
  [[ ! -e $output/qcow2 ]] || die "disk image output already exists: $output/qcow2"
  staging=$(mktemp -d "$output/.qcow2.XXXXXX")

  "${podman[@]}" pull --tls-verify="$tls_verify" "$image"
  "${podman[@]}" run --rm --network=host --privileged --pull=missing \
    --volume "$config:/config.toml:ro" --volume "$staging:/output" \
    --volume /var/lib/containers/storage:/var/lib/containers/storage \
    "$builder" --type qcow2 --config /config.toml --output /output --chown "$(id -u):$(id -g)" "$image"
  test -s "$staging/qcow2/disk.qcow2"
  mv -T -- "$staging/qcow2" "$output/qcow2"
  rmdir -- "$staging"
  printf 'Disk image: %s\n' "$output/qcow2/disk.qcow2"
}

work_dir=$(mktemp -d)
trap 'rm -rf -- "$work_dir"' EXIT
case ${1:-} in
  publish) shift; publish "$@" ;;
  qcow2) shift; qcow2 "$@" ;;
  *) die 'usage: build.sh {publish|qcow2} ...' ;;
esac
