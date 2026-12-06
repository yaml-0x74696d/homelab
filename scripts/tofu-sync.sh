#!/usr/bin/env bash
# tofu state + tfvars between the two controllers (ADR 0061): gpg -c copies in a syncthing folder.
#   pull  before a plan: the synced state if it's newer, the tfvars if they're missing here
#   push  after an apply or a tfvars edit: both back into the folder
# TOFU_SYNC_DIR is the synced folder. one passphrase on both sides, gpg-agent caches it.
# no lock: two applies from the same serial end in "conflict" here, sort it out by hand.
# syncthing: pull waits until the folder caught up with the other controller, push until it got there.
# the other one offline is a warning, not an error. TOFU_SYNC_NO_WAIT=1 skips it (tests)
set -euo pipefail

dir=${TOFU_SYNC_DIR:?set TOFU_SYNC_DIR to the synced folder}
tofu_dir=$(cd "$(dirname "$0")/../tofu" && pwd)
state=$tofu_dir/terraform.tfstate
vars=$tofu_dir/terraform.tfvars
state_gpg=$dir/terraform.tfstate.gpg
vars_gpg=$dir/terraform.tfvars.gpg

die() { echo "!! $*" >&2; exit 1; }
warn() { echo "!! $*" >&2; }
field() { jq -r ".$1 // empty"; }
dec() { gpg --quiet --decrypt "$1" || die "cannot decrypt $(basename "$1"): wrong passphrase, or it was pushed with another one"; }
enc() { gpg --quiet --yes --symmetric --cipher-algo AES256 -o "$2.tmp" "$1" && mv "$2.tmp" "$2"; }
# on ctl-1 the files are links into /run/user/<uid>, gone after a reboot. an existing dir keeps its mode
link_dir() {
  local d
  d=$(dirname "$(readlink -m "$1")")
  [ -d "$d" ] || (umask 077 && mkdir -p "$d")
}

api=${TOFU_SYNC_API:-http://127.0.0.1:8384/rest}
folder=${TOFU_SYNC_FOLDER:-homelab-tofu}
timeout=${TOFU_SYNC_TIMEOUT:-60}

st() { curl -fsS -H "X-API-Key: $key" "${@:2}" "$api/$1"; }
api_key() {
  local c
  for c in "${XDG_STATE_HOME:-$HOME/.local/state}/syncthing/config.xml" "${XDG_CONFIG_HOME:-$HOME/.config}/syncthing/config.xml"; do
    [ -r "$c" ] && sed -n 's:.*<apikey>\(.*\)</apikey>.*:\1:p' "$c" && return
  done
}
# the other controller's device id, empty when it isn't connected
peer_online() {
  local me
  me=$(st system/status | jq -r .myID)
  st "config/folders/$folder" | jq -r --arg me "$me" '.devices[].deviceID | select(. != $me)' | while read -r p; do
    if [ "$(st system/connections | jq -r --arg p "$p" '.connections[$p].connected // false')" = true ]; then echo "$p"; fi
  done
}
# $1 = pull: this side has everything the other announced. push: the other side has this side's files
wait_sync() {
  [ -z "${TOFU_SYNC_NO_WAIT:-}" ] || return 0
  key=$(api_key)
  [ -n "$key" ] || { warn "no syncthing config found, the sync isn't checked"; return 0; }
  [ "$1" = pull ] || st "db/scan?folder=$folder" -X POST >/dev/null
  peers=$(peer_online)
  if [ -z "$peers" ]; then
    if [ "$1" = pull ]; then warn "the other controller is offline: its last apply may not be here yet"
    else warn "the other controller is offline: it gets this state when both are on, keep this one running till then"; fi
    return 0
  fi
  for _ in $(seq "$timeout"); do
    if [ "$1" = pull ]; then
      st "db/status?folder=$folder" | jq -e '.needTotalItems == 0 and .state == "idle"' >/dev/null && return 0
    else
      st "db/completion?folder=$folder&device=$peers" | jq -e '.completion == 100' >/dev/null && return 0
    fi
    sleep 1
  done
  [ "$1" = pull ] && die "folder $folder not in sync after ${timeout}s, look at syncthing"
  warn "the other controller hasn't confirmed the state after ${timeout}s, look at syncthing"
}

# compares the local state with the synced one: sets r_state, l_serial, r_serial
compare() {
  r_state=$(dec "$state_gpg")
  r_serial=$(field serial <<<"$r_state")
  l_serial=$(field serial <"$state")
  [ "$(field lineage <<<"$r_state")" = "$(field lineage <"$state")" ] || die "lineage differs, not the same state. nothing changed"
  if [ "$r_serial" = "$l_serial" ] && [ "$r_state" != "$(cat "$state")" ]; then
    die "conflict: both sides are at serial $l_serial with different content"
  fi
}

pull() {
  wait_sync pull
  link_dir "$state"
  link_dir "$vars"
  if [ -f "$vars_gpg" ]; then
    r_vars=$(dec "$vars_gpg")
    if [ ! -s "$vars" ]; then
      (umask 077 && printf '%s\n' "$r_vars" >"$vars")
      echo "tfvars pulled"
    elif [ "$r_vars" != "$(cat "$vars")" ]; then
      die "tfvars differ: push from the side that changed them, or delete the local copy"
    fi
  fi
  [ -f "$state_gpg" ] || { echo "no synced state yet"; return; }
  if [ -s "$state" ]; then
    compare
    [ "$l_serial" -le "$r_serial" ] || die "local serial $l_serial is newer than the synced $r_serial: push first"
    [ "$l_serial" -lt "$r_serial" ] || { echo "state up to date (serial $l_serial)"; return; }
  else
    r_state=$(dec "$state_gpg")
    r_serial=$(field serial <<<"$r_state")
  fi
  (umask 077 && printf '%s\n' "$r_state" >"$state")
  echo "state pulled (serial $r_serial)"
}

push() {
  [ -s "$state" ] || die "no local state"
  l_serial=$(field serial <"$state")
  if [ -f "$state_gpg" ]; then
    compare
    [ "$r_serial" -le "$l_serial" ] || die "the synced serial $r_serial is newer than $l_serial here: pull first"
  fi
  sent=""
  if [ -f "$state_gpg" ] && [ "$r_serial" = "$l_serial" ]; then
    echo "state already synced (serial $l_serial)"
  else
    enc "$state" "$state_gpg"
    sent=1
    echo "state pushed (serial $l_serial)"
  fi
  if [ -s "$vars" ] && { [ ! -f "$vars_gpg" ] || [ "$(dec "$vars_gpg")" != "$(cat "$vars")" ]; }; then
    enc "$vars" "$vars_gpg"
    sent=1
    echo "tfvars pushed"
  fi
  [ -z "$sent" ] || wait_sync push
}

case ${1:-} in
  pull) pull ;;
  push) push ;;
  *) die "usage: $0 pull|push" ;;
esac
