set shell := ["bash", "-euo", "pipefail", "-c"]

likec4 := "npx -y likec4@1.60.0"
img_dir := "docs/img"
container_cli := "podman"
quadlet_image := "debian:trixie"   # same podman as the hosts, matches podman.yml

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

# podman apps rendered with the example values: rendered_config/example (the commit hook does this too)
render:
    scripts/render_podman.sh example

# rendered units through quadlet -dryrun in debian, like ci (.github/workflows/podman.yml)
quadlet:
    {{ container_cli }} run --rm -v "$PWD:/repo:ro" {{ quadlet_image }} bash -c \
        'apt-get update -qq && apt-get install -y -qq --no-install-recommends podman >/dev/null && bash /repo/scripts/check_quadlet.sh'

# proxmox-backup-client for the el vms, built in an el10 container: ansible/pbs-client-el/ (see roles/pbs)
pbs-client-el:
    CONTAINER_CLI={{ container_cli }} scripts/pbs_client_el.sh ansible/pbs-client-el

# export every view as png for the docs
c4:
    {{ likec4 }} export png architecture --outdir {{ img_dir }} --flat --seq

# render the d2 diagrams as svg for the docs
diagrams:
    for f in docs/diagrams/*.d2; do d2 "$f" {{ img_dir }}/$(basename "$f" .d2).svg; done
