# docs_hub

- The docs hub: graph, docs and ADRs as a static site at `web.<domain>/hub/`
- Built on the controller from the checkout, nothing is installed on the nginx host

## Runs on

- localhost, the controller (`playbooks/docs-hub.yml`, by hand or from Semaphore)
- the files land on `docs_hub_web_host` (the nginx app's host)

## How it works

1. `python3 scripts/docgen --site <tmp> --values <private.yml>` builds `hub/` in a temp dir: the versions from `web/hub/v*/`, the vendored scripts from `web/vendor/` (checked against `SHA256SUMS`), `data/graph.json`, `data/docs.json` and a copy of `README.md` and `docs/**/*.md`. Needs only python3 and PyYAML, which Ansible brings
2. Public files only. From `docs_hub_values` docgen reads just the keys in `VALUE_KEYS` (`scripts/docgen/hub.py`, today `domain`) and fills `<domain>` in the links. Never vault values, the committed files keep the placeholder
3. The copy goes into `docs_hub_web_dir` as root, 0644 files, 0755 dirs. Files the build no longer has are removed
4. nginx mounts that dir read-only at `/hub/` (`apps/nginx`, the `hub` dir in `apps.yml`), so a redeploy of nginx doesn't touch it. Deploy nginx before the first run
5. The same site goes to GitHub Pages (`pages.yml`, `--pages`) with the example values, under the likec4 site at `<pages>/hub/`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `docs_hub_web_host` | `apps.nginx.host` | Host whose nginx serves the hub |
| `docs_hub_web_dir` | `{{ podman_apps_root }}/nginx/hub` | Dir the hub is copied to, nginx mounts it at /hub/ |
| `docs_hub_repo` | `playbook_dir \| dirname \| dirname` | Repo checkout docgen builds from |
| `docs_hub_values` | see `defaults/main.yml` | private.yml whose allowlisted keys (domain) fill the placeholders in the links |
<!-- settings:end -->

## Related

- `scripts/docgen` (the build, `--site`), `docs/generated/gaps.md` (what the graph leaves out)
- `roles/app_versions` (the same pattern for `/versions/`)
