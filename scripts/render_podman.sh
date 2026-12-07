#!/usr/bin/env bash
# every podman app's files rendered with the example values for review (ansible/playbooks/render-podman.yml).
#   example  -> rendered_config/example (in git)
#   check    example, then fail if rendered_config/example differs from git (ci)
#   fix      example, then fail if that changed any file (commit hook: re-add and commit again)
set -euo pipefail

mode=${1:?usage: render_podman.sh example|check|fix}
repo=$(git rev-parse --show-toplevel)
example_dir="$repo/rendered_config/example"
collections="$repo/ansible/collections:$HOME/.ansible/collections:/usr/share/ansible/collections"

case "$mode" in
example | check | fix)
    # a copy without ignored files plus the examples: nothing from private.yml or the vault gets in
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    cd "$repo"
    # names, exec bits (git tracks no other mode, umask must not matter) and contents of what is rendered now, to see if the render changes anything
    snapshot() {
        [ -d "$example_dir" ] || return 0
        cd "$example_dir"
        find . -type f -perm -u+x -printf 'x %p\n' | sort
        find . -type f -print0 | sort -z | xargs -0 -r sha256sum
    }
    before=$(snapshot | sha256sum)
    git ls-files -z --cached --others --exclude-standard | while IFS= read -r -d '' f; do [ -e "$f" ] && printf '%s\0' "$f"; done \
        | xargs -0 cp --parents -P -t "$tmp"
    cp "$tmp/ansible/group_vars/all/private/private.yml.example" "$tmp/ansible/group_vars/all/private/private.yml"
    # every vault value as <vault:key>, nested ones (smb_passwords) as <vault:parent.key>
    awk '
        /^[A-Za-z0-9_]+:[[:space:]]*$/ { parent = $1; sub(/:$/, "", parent); print; next }
        /^[A-Za-z0-9_]+:/ { k = $1; sub(/:$/, "", k); print k ": \"<vault:" k ">\""; next }
        /^[[:space:]]+[A-Za-z0-9_-]+:/ { match($0, /^[[:space:]]+/); k = $1; sub(/:$/, "", k)
                                         print substr($0, 1, RLENGTH) k ": \"<vault:" parent "." k ">\""; next }
        { print }
    ' "$tmp/ansible/group_vars/all/vault.yml.example" > "$tmp/ansible/group_vars/all/vault.yml"
    echo dummy > "$tmp/ansible/.vault_pass"

    # ci has no collections dir, ansible-lint keeps its own. grep, because list exits 0 when it finds nothing
    if ! ANSIBLE_COLLECTIONS_PATH="$collections" ansible-galaxy collection list community.general 2>/dev/null | grep -q '^community\.general '; then
        ansible-galaxy collection install -r ansible/requirements.yml -p "$tmp/collections" >/dev/null
        collections="$tmp/collections:$collections"
    fi

    cd "$tmp/ansible"
    # no private overlay: podman_app reads HOMELAB_PRIVATE_DIR before private_dir, ctl-1's shell sets it
    env -u HOMELAB_PRIVATE_DIR ANSIBLE_COLLECTIONS_PATH="$collections" ansible-playbook playbooks/render-podman.yml \
        -e render_dir="$example_dir" -e private_dir='' -e podman_app_private_dir=''

    if [ "$mode" = fix ] && [ "$before" != "$(snapshot | sha256sum)" ]; then
        echo "rendered_config/example was stale and is updated: git add it and commit again" >&2
        exit 1
    fi
    if [ "$mode" = check ] && [ -n "$(git -C "$repo" status --porcelain -- rendered_config/example)" ]; then
        git -C "$repo" status --short -- rendered_config/example
        echo "rendered_config/example is stale: run scripts/render_podman.sh example and commit it" >&2
        exit 1
    fi
    ;;
*)
    echo "usage: render_podman.sh example|check|fix" >&2
    exit 2
    ;;
esac
