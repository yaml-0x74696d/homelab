#!/usr/bin/env bash
# tofu state + tfvars between the two controllers (ADR 0061): gpg -c copies in a syncthing folder.
#   pull  before a plan: the synced state if it's newer, the tfvars if they're missing here
#   push  after an apply or a tfvars edit: both back into the folder
# TOFU_SYNC_DIR is the synced folder. one passphrase on both sides, gpg-agent caches it.
# no lock: two applies from the same serial end in "conflict" here, sort it out by hand
set -euo pipefail

dir=${TOFU_SYNC_DIR:?set TOFU_SYNC_DIR to the synced folder}
tofu_dir=$(cd "$(dirname "$0")/../tofu" && pwd)
state=$tofu_dir/terraform.tfstate
vars=$tofu_dir/terraform.tfvars
state_gpg=$dir/terraform.tfstate.gpg
vars_gpg=$dir/terraform.tfvars.gpg

die() { echo "!! $*" >&2; exit 1; }
field() { jq -r ".$1 // empty"; }
dec() { gpg --quiet --decrypt "$1"; }
enc() { gpg --quiet --yes --symmetric --cipher-algo AES256 -o "$2.tmp" "$1" && mv "$2.tmp" "$2"; }
# on ctl-1 the files are links into /run/user/<uid>, gone after a reboot
link_dir() { mkdir -p -m 700 "$(dirname "$(readlink -m "$1")")"; }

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
  if [ -f "$state_gpg" ] && [ "$r_serial" = "$l_serial" ]; then
    echo "state already synced (serial $l_serial)"
  else
    enc "$state" "$state_gpg"
    echo "state pushed (serial $l_serial)"
  fi
  if [ -s "$vars" ] && { [ ! -f "$vars_gpg" ] || [ "$(dec "$vars_gpg")" != "$(cat "$vars")" ]; }; then
    enc "$vars" "$vars_gpg"
    echo "tfvars pushed"
  fi
}

case ${1:-} in
  pull) pull ;;
  push) push ;;
  *) die "usage: $0 pull|push" ;;
esac
