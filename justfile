set shell := ["bash", "-euo", "pipefail", "-c"]

likec4 := "npx -y likec4@1.60.0"
img_dir := "docs/img"
container_cli := "podman"
quadlet_image := "debian:trixie"   # same podman as the hosts, matches podman.yml
podlet_image := "ghcr.io/containers/podlet:v0.3.2"
podlet_podman := "5.4"   # the hosts' podman (debian trixie, rocky 10), the drafts only use keys it knows

# list recipes
default:
    @just --list

# once per clone: git hooks + ansible collections
setup:
    pre-commit install
    cd ansible && ansible-galaxy collection install -r requirements.yml -p collections
    @test -f ansible/.vault_pass || echo "create ansible/.vault_pass before running playbooks"

# fast checks (same as on commit)
lint:
    pre-commit run --all-files

# every check incl. nix flake + likec4 (same as ci)
check:
    pre-commit run --all-files --hook-stage manual

# run one deploy-<name>.yml, e.g. just deploy authentik
deploy app:
    cd ansible && ansible-playbook playbooks/deploy-{{ app }}.yml

# deploy one podman app from apps.yml, e.g. just deploy-app gatus
deploy-app app:
    cd ansible && ansible-playbook playbooks/deploy-app.yml -e app={{ app }}

# tofu with the state synced between the controllers (ADR 0061): pull, tofu, push even after a failed apply.
# e.g. just tofu plan -target=proxmox_virtual_environment_container.squid
[positional-arguments]
tofu *args:
    scripts/tofu-sync.sh pull
    rc=0; (cd tofu && tofu "$@") || rc=$?; scripts/tofu-sync.sh push; exit $rc

# podman apps rendered with the example values: rendered_config/example (the commit hook does this too)
render:
    scripts/render_podman.sh example

# rendered units through quadlet -dryrun in debian, like ci (.github/workflows/podman.yml)
quadlet:
    {{ container_cli }} run --rm -v "$PWD:/repo:ro" {{ quadlet_image }} bash -c \
        'apt-get update -qq && apt-get install -y -qq --no-install-recommends podman >/dev/null && bash /repo/scripts/check_quadlet.sh'

# publish a bootc release or build its qcow2
[positional-arguments]
k8s-image *args:
    bash bootc/k8s-node/build.sh "$@"

# a new app's compose file as quadlet drafts on stdout, the start for its .j2 units. writes nothing.
# e.g. just podlet ~/try/compose.yaml --pod (a pod for more than one service)
podlet compose *flags:
    {{ container_cli }} run --rm -v "$(realpath {{ compose }}):/compose.yaml:ro,Z" {{ podlet_image }} \
        --podman-version {{ podlet_podman }} compose {{ flags }} /compose.yaml

# export every view as png for the docs
c4:
    {{ likec4 }} export png architecture --outdir {{ img_dir }} --flat --seq

# render the d2 diagrams as svg for the docs
diagrams:
    for f in docs/diagrams/*.d2; do d2 "$f" {{ img_dir }}/$(basename "$f" .d2).svg; done

# the docs as a zip for docmost's import (docs/apps.md#docmost-the-repo-docs-as-a-wiki-space)
wiki-zip:
    python3 scripts/wiki_zip.py
