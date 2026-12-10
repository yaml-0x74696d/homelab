# sandbox

- Docker and caddy-docker-proxy on the sandbox VM, where apps are tried with their own compose files before they get ported ([ADR 0063](../../../docs/adr/0063-sandbox-vm-for-compose-trials.md))
- The trial apps aren't in the repo, the role only sets up what they run on

## Runs on

- `sandbox` (`playbooks/deploy-sandbox.yml`). None of the shared plays (base, update, aide) target it

## How it works

- `docker.io` and `docker-compose` from Debian's repo, plus `qemu-guest-agent` (no `vm_base` here)
- Caddy runs as its own compose project in `/opt/sandbox/caddy`, plain http on port 80, no certs
- A trial app joins the `caddy` network as external and gets two labels, Caddy picks it up live:

```yaml
services:
  app:
    labels:
      caddy: http://app.test.<domain>
      caddy.reverse_proxy: "{{upstreams 8080}}"
    networks: [caddy]
networks:
  caddy:
    external: true
```

- AdGuard on edge sends `*.test.<domain>` to `sandbox_ip`, so a new trial needs no DNS change

## Use

1. Start the VM in the PVE UI (`on_boot` is off and tofu ignores the power state)
2. A folder per app under `/opt/sandbox/<app>/` with its compose file, then `sudo docker compose up -d`
3. Ported to the repo, or not worth it: `sudo docker compose down -v` and remove the folder
4. Shut the VM down again

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `sandbox_packages` | `[docker.io, docker-compose, qemu-guest-agent]` | Packages from debian's repo, docker and compose included |
| `sandbox_dir` | `/opt/sandbox` | Base dir, caddy/ is managed here, trial apps get their own folder by hand |
| `sandbox_caddy_image` | `docker.io/lucaslorentz/caddy-docker-proxy:2.13-alpine` | caddy-docker-proxy image, pinned |
| `sandbox_caddy_network` | `caddy` | Docker network caddy watches, trial apps join it as external |
| `sandbox_test_domain` | `test.{{ domain }}` | Parent domain of the trial apps, *.\<this> resolves to sandbox_ip |
<!-- settings:end -->

## Related

- [ADR 0062](../../../docs/adr/0062-podlet-drafts-for-new-apps.md): the podlet drafts that start the port
