#!/bin/sh
# ansible's vault_password_file on the build ct (ADR 0061): asked on the terminal every run, never stored
trap 'stty echo </dev/tty' EXIT INT TERM
printf 'vault password: ' >/dev/tty
stty -echo </dev/tty
IFS= read -r pass </dev/tty
printf '\n' >/dev/tty
printf '%s\n' "$pass"
