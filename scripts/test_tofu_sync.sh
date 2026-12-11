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
# curl: a syncthing with the peers in FAKE_PEERS (default one, PEER), all offline. FAKE_ONLINE = the connected ones,
# FAKE_BEHIND = online but not at 100%, FAKE_WRITER = who wrote the synced state, FAKE_DOWN = the api doesn't answer. a url with a space or newline fails, like curl
cat >"$t/bin/curl" <<'CURL'
#!/usr/bin/env bash
url=${!#}
[ -z "${FAKE_DOWN:-}" ] || { echo "curl: (7) Failed to connect" >&2; exit 7; }
[[ $url != *[[:space:]]* ]] || { echo "curl: (3) URL rejected: Malformed input" >&2; exit 3; }
peers=${FAKE_PEERS:-PEER}
has() { [[ " $1 " == *" $2 "* ]]; }
case $url in
  */system/status) echo '{"myID":"ME"}' ;;
  */config/folders/*)
    d='{"deviceID":"ME"}'
    for p in $peers; do d="$d,{\"deviceID\":\"$p\"}"; done
    echo "{\"devices\":[$d]}" ;;
  */config/devices/*) p=${url##*/}; echo "{\"name\":\"name-$p\"}" ;;
  */system/connections)
    c=""
    for p in $peers; do
      on=false; has "${FAKE_ONLINE:-}" "$p" && on=true
      c="$c${c:+,}\"$p\":{\"connected\":$on}"
    done
    echo "{\"connections\":{$c}}" ;;
  */db/file*) echo "{\"global\":{\"modifiedBy\":\"${FAKE_WRITER:-}\"}}" ;;
  */db/status*) echo '{"needTotalItems":0,"state":"idle"}' ;;
  */db/completion*)
    p=${url##*device=}
    if has "${FAKE_BEHIND:-}" "$p"; then echo '{"completion":50}'; else echo '{"completion":100}'; fi ;;
  */db/scan*) echo '{}' ;;
esac
CURL
chmod +x "$t/bin/gpg" "$t/bin/curl"
echo '<configuration><gui><apikey>k</apikey></gui></configuration>' >"$t/state/syncthing/config.xml"

export PATH="$t/bin:$PATH" TOFU_SYNC_DIR="$t/sync" XDG_STATE_HOME="$t/state" TOFU_SYNC_NO_WAIT=1 TOFU_SYNC_TIMEOUT=2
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

expect_not() {   # expect_not <text not in output> <command...>, rc 0
  local text=$1 out rc=0
  shift
  out=$("$@" 2>&1) || rc=$?
  if [ "$rc" != 0 ] || [[ $out == *"$text"* ]]; then
    echo "FAIL: $* -> rc $rc, wanted 0 without '$text'. output: $out"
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
expect 0 "name-PEER is offline" "$s" pull
expect 0 "up to date" env FAKE_ONLINE=PEER "$s" pull
echo '{"serial":7,"lineage":"a"}' >"$st"
expect 0 "keep this one running" "$s" push
echo '{"serial":8,"lineage":"a"}' >"$st"
expect 0 "state pushed (serial 8)" env FAKE_ONLINE=PEER "$s" push

# three controllers: two peers seen from the hub
export FAKE_PEERS="P0 PB"
expect 0 "up to date" env FAKE_ONLINE="P0 PB" "$s" pull
expect_not "offline" env FAKE_ONLINE="P0 PB" "$s" pull
echo '{"serial":9,"lineage":"a"}' >"$st"
expect 0 "state pushed (serial 9)" env FAKE_ONLINE="P0 PB" "$s" push
expect_not "confirmed" env FAKE_ONLINE="P0 PB" "$s" push
# one of two behind: push waits, then warns
echo '{"serial":10,"lineage":"a"}' >"$st"
expect 0 "not every peer confirmed" env FAKE_ONLINE="P0 PB" FAKE_BEHIND=PB "$s" push
# one online, the other off: named, and still in sync with the one that's on
expect 0 "name-P0 is offline: its last apply" env FAKE_ONLINE=PB "$s" pull
echo '{"serial":11,"lineage":"a"}' >"$st"
expect 0 "name-PB is offline: it gets this state" env FAKE_ONLINE=P0 "$s" push
# the one that wrote the last state is off: the louder warning, the other peer being on doesn't hide it
expect 0 "name-P0 wrote the last state and is offline" env FAKE_ONLINE=PB FAKE_WRITER=P0 "$s" pull
expect_not "name-P0 wrote" env FAKE_ONLINE="P0 PB" FAKE_WRITER=P0 "$s" pull
unset FAKE_PEERS
# real ids, and syncthing's modifiedBy is only the short id (the first group): the prefix has to match
export FAKE_PEERS="AAAAAAA-BBBBBBB-CCCCCCC DDDDDDD-EEEEEEE-FFFFFFF"
expect 0 "name-AAAAAAA-BBBBBBB-CCCCCCC wrote the last state and is offline" env FAKE_ONLINE=DDDDDDD-EEEEEEE-FFFFFFF FAKE_WRITER=AAAAAAA "$s" pull
expect 0 "name-DDDDDDD-EEEEEEE-FFFFFFF is offline: its last apply" env FAKE_WRITER=AAAAAAA "$s" pull
unset FAKE_PEERS
# syncthing's api down: stop, don't carry on as if nobody were there
expect 1 "not reachable" env FAKE_DOWN=1 "$s" pull
echo '{"serial":12,"lineage":"a"}' >"$st"
expect 1 "not reachable" env FAKE_DOWN=1 "$s" push
expect 1 "usage" "$s" nope

if [ "$fails" != 0 ]; then
  echo "tofu-sync: $fails failed"
  exit 1
fi
echo "tofu-sync: all tests passed"
