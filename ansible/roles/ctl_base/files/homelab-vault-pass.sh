#!/bin/sh
# ansible's vault_password_file on ctl-1 (ADR 0061). the password stays gpg-encrypted on disk,
# gpg-agent asks for the passphrase once and keeps it for ctl_base_gpg_cache_ttl
exec gpg --quiet --decrypt "${HOMELAB_VAULT_PASS_GPG:?not set, open a new login shell}"
