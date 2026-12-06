#!/usr/bin/env bash
# tests for tofu-sync.sh in a temp dir: fake gpg (plain copies), fake syncthing api (curl).
# run: bash scripts/test_tofu_sync.sh (pre-commit and ci do)
set -euo pipefail

src=$(cd "$(dirname "$0")" && pwd)/tofu-sync.sh
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
mkdir -p "$t/bin" "$t/repo/scripts" "$t/repo/tofu" "$t/sync" "$t/state/syncthing"
cp "$src" "$t/repo/scripts/"

# gpg: --decrypt f prints f, everything else copies the last arg to -o
cat >"$t/bin/gpg" <<'GPG'
#!/usr/bin/env bash
out=""; prev=""
for a in "$@"; do [ "$prev" = -o ] && out=$a; prev=$a; done
if [[ " $* " == *" --decrypt "* ]]; then cat "${!#}"; else cp "${!#}" "$out"; fi
GPG
# curl: a syncthing whose only peer is offline, FAKE_ONLINE=1 makes it connected and in sync
cat >"$t/bin/curl" <<'CURL'
#!/usr/bin/env bash
url=${!#}
case $url in
  */system/status) echo '{"myID":"ME"}' ;;
  */config/folders/*) echo '{"devices":[{"deviceID":"ME"},{"deviceID":"PEER"}]}' ;;
  */system/connections) c=false; [ -n "${FAKE_ONLINE:-}" ] && c=true; echo "{\"connections\":{\"PEER\":{\"connected\":$c}}}" ;;
  */db/status*) echo '{"needTotalItems":0,"state":"idle"}' ;;
  */db/completion*) echo '{"completion":100}' ;;
  */db/scan*) echo '{}' ;;
esac
CURL
chmod +x "$t/bin/gpg" "$t/bin/curl"
echo '<configuration><gui><apikey>k</apikey></gui></configuration>' >"$t/state/syncthing/config.xml"

export PATH="$t/bin:$PATH" TOFU_SYNC_DIR="$t/sync" XDG_STATE_HOME="$t/state" TOFU_SYNC_NO_WAIT=1
s="$t/repo/scripts/tofu-sync.sh"
st="$t/repo/tofu/terraform.tfstate"
vars="$t/repo/tofu/terraform.tfvars"
fails=0
expect() {   # expect <rc> <text in output> <command...>
  local want=$1 text=$2 out rc=0
  shift 2
  out=$("$@" 2>&1) || rc=$?
  if [ "$rc" != "$want" ] || [[ $out != *"$text"* ]]; then
    echo "FAIL: $* -> rc $rc, wanted $want with '$text'. output: $out"
    fails=$((fails + 1))
  fi
}

echo '{"serial":5,"lineage":"a"}' >"$st"
echo 'x=1' >"$vars"
expect 0 "state pushed (serial 5)" "$s" push
expect 0 "already synced" "$s" push
expect 0 "up to date" "$s" pull

echo '{"serial":6,"lineage":"a"}' >"$st"
expect 1 "push first" "$s" pull
expect 0 "state pushed (serial 6)" "$s" push

rm "$st" "$vars"
expect 0 "state pulled (serial 6)" "$s" pull
expect 0 "" grep -q '"serial":6' "$st"
expect 0 "" grep -qx 'x=1' "$vars"

echo '{"serial":6,"lineage":"a","x":1}' >"$st"
expect 1 "conflict" "$s" push
echo '{"serial":4,"lineage":"a"}' >"$st"
expect 1 "pull first" "$s" push
echo '{"serial":9,"lineage":"b"}' >"$st"
expect 1 "lineage differs" "$s" pull
echo '{"serial":6,"lineage":"a"}' >"$st"
echo 'x=2' >"$vars"
expect 1 "tfvars differ" "$s" pull

# the syncthing checks
echo 'x=1' >"$vars"
unset TOFU_SYNC_NO_WAIT
expect 0 "offline" "$s" pull
expect 0 "up to date" env FAKE_ONLINE=1 "$s" pull
echo '{"serial":7,"lineage":"a"}' >"$st"
expect 0 "keep this one running" "$s" push
echo '{"serial":8,"lineage":"a"}' >"$st"
expect 0 "state pushed (serial 8)" env FAKE_ONLINE=1 "$s" push
expect 1 "usage" "$s" nope

if [ "$fails" != 0 ]; then
  echo "tofu-sync: $fails failed"
  exit 1
fi
echo "tofu-sync: all tests passed"
