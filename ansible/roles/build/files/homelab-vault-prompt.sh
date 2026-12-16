#!/bin/sh
# ansible's vault_password_file on the build vm (ADR 0061, 0068): asked on the terminal every run, never stored.
# HOMELAB_VAULT_DUMMY=1 (the ansible-lint hook): a dummy instead. lint loads this file once per playbook
# but never needs the vault, a prompt per playbook would make every commit ask dozens of times
if [ "${HOMELAB_VAULT_DUMMY:-}" = 1 ]; then
  echo dummy
  exit 0
fi
trap 'stty echo </dev/tty' EXIT INT TERM
printf 'vault password: ' >/dev/tty
stty -echo </dev/tty
IFS= read -r pass </dev/tty
printf '\n' >/dev/tty
printf '%s\n' "$pass"
