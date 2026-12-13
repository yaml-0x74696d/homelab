# Troubleshooting

Known failures with their cause and fix, grouped by where they show up. Commands run from `~/homelab/ansible` on the controller unless they start with `ssh`. `<...>` is a value from `network.yml`, `private.yml` or the vault.

## Where to look first

Every app runs rootless as its own user, so plain `podman ps` and `journalctl -u` as the admin show nothing.

```bash
ssh pod-1 apps                          # every container on the host: user, status, ports
ssh pod-1 apps logs <app> --tail 50     # podman logs as the app's svc user
ssh pod-1 apps status <app>             # the app's systemd user units
ansible pod_vms -a 'apps ps'            # all pod VMs at once
```

- systemd's messages about a user unit: `journalctl USER_UNIT=<app>.service`, not `-u` (that only matches system units). Several matches joined with `+` are an OR: `journalctl SYSLOG_IDENTIFIER=<app> + USER_UNIT=<app>.service`
- A container that crashes on start is gone before you can read it: quadlet runs it with `--rm`. Catch the next restart instead:
  `ssh pod-1 'cd / && sudo -u svc-<app> XDG_RUNTIME_DIR=/run/user/$(id -u svc-<app>) sh -c "until podman container exists <app>; do sleep 1; done; podman logs -f <app> 2>&1 | tail -40"'`
- Filters inside that `sh -c "..."` without quotes survive the three shell layers (fish, ssh, sh): `grep -i -e error -e traceback`, `grep -v level...info`

## Podman apps

Commands run on the pod VM (`ssh pod-1 ...`), edits in `ansible/`.

**`sudo -u svc-<app> ...` or `runuser` fails with "cannot chdir"**
- Cause: the svc user can't read the admin's home, where the command starts
- Fix: `cd /` first

**`sudo -u svc-<app> journalctl --user -u <app>` says no journal files were found or insufficient permissions**
- Cause: journald keeps the journal in RAM (`roles/journald`), there are no per-user journal files the svc user could read
- Fix: as root: `sudo journalctl --user-unit <app> -f`

**A unit fails at once with exit 125, its own journal lines say nothing**
- Cause: podman itself refused to start the container (a bad mount option, a missing bind source), before the app ran
- Fix: `sudo journalctl _UID=$(id -u svc-<app>) -n 50` shows podman's own error. Example: `unknown mount option` for `uid=` on a `--tmpfs`, podman doesn't take it there

**OpenCloud: the login hangs after the redirect to Authentik**
- Cause: the browser misses the CORS header on Authentik's `.well-known`. Authentik only sends it for an origin that is in the provider's redirect URIs, and a provider half saved by the wizard has none
- Check: `curl -s -D - -o /dev/null -H 'Origin: https://drive.<domain>' https://auth.<domain>/application/o/<slug>/.well-known/openid-configuration | grep -i access-control`
- Fix: the redirect URIs in the provider, then the check in [authentik.md](authentik.md#cors-check). A CSP `default-src 'none'` message on the login URL in the console is noise

**A unit fails to start, the journal says `unhealthy` three times, then exit 137**
- Cause: `HealthOnFailure=kill` (`roles/podman_app`, house rules) counts failed checks from the first second. A slow first start (migrations on an empty database) dies before it answers
- Fix: `HealthStartPeriod=` in the container template, long enough for the migrations (Authentik `10m`; Immich, Jellyfin and Paperless `3m`). Raise `start_timeout` in `apps.yml` too when the start takes longer than `podman_app_start_timeout` (5 min)

**`HealthStartPeriod=3min` is rejected**
- Cause: podman wants Go durations
- Fix: `3m`, `10m`, `90s`

**Authentik: forward-auth apps show "Not Found" or loop after the login, normal OIDC logins work**
- Cause: the embedded outpost couldn't fetch its config after a restart ("Failed to fetch outpost from API", 404 in the server log). Seen after a restart on 2026.8.7 ("Not Found") and after the upgrade to 2026.11.0: there the token exchange 404s too ("failed to redeem callback; restarting auth flow"), so every new login bounces between `/application/o/authorize` and `/outpost.goauthentik.io/callback`. Old outpost cookies hide it, test in a private window. Likely a start race between server and worker, not confirmed
- Fix: `ssh pod-1 'sudo systemctl restart authentik-pod.service'`. The logs reach Loki now (`program` authentik), check them first next time

**Authentik: `InconsistentMigrationHistory` after a killed start**
- Cause: the first start on an empty database was killed halfway through the migrations
- Fix: the database is unusable. Stop the pod, empty `/srv/apps/authentik/database`, start again (or restore it, [bootstrap step 7](bootstrap.md#7-restore-the-data))

**A container gets ECONNREFUSED on its own host's IP**
- Cause: pasta gives a rootless container the host's IPs. Inside the container, the host's own address is the container itself
- Fix: reach the host as `host.containers.internal` (Gatus and Homepage do that for the apps on their own host)

**A container keeps answering for an IP its host no longer has**
- Cause: pasta copies the host's addresses at container start. When an address leaves the host (a service IP moving to another host), the running container keeps it, and traffic to that IP stays inside the container (dns-relay answered SERVFAIL)
- Fix: restart the container after an IP moves

**A container can't resolve `auth.<domain>` (OIDC discovery fails, Vaultwarden: "Failed to discover OpenID provider")**
- Cause: the pod VMs resolve through the router, which doesn't know the LAN names
- Fix: `AddHost=auth.{{ domain }}:{{ app_sources.edge }}` in the unit (in the `.pod.j2` for a pod), [ADR 0032](adr/0032-edge-vm-traefik-adguard-on-nixos.md)

**`exec /coredns: Operation not permitted`**
- Cause: the binary carries a file capability (`cap_net_bind_service`), and `drop_caps: [ALL]` leaves nothing it may hold
- Fix: `add_caps: [NET_BIND_SERVICE]` on the container in `apps.yml`. Already set on dns-relay, a new image with a file capability needs the same

**Two containers of one pod fight over a port or a socket**
- Cause: a pod shares one network and one IPC namespace. Containers that each listen on the same default port (the Authentik server and worker) collide
- Fix: give the second one its own listen ports. Already done in `authentik-worker.container.j2` (9001, 9444, 9301), a new pod copies that

**Postgres data dir flips between 0700 and 0750 on every deploy**
- Cause: initdb sets 0700, the role's default dir mode is 0750
- Fix: `mode: "0700"` on that dir in `apps.yml`. Already set for Authentik, Immich and Paperless, a new Postgres app needs the same

**Disk full after moving an app with `container_uid` (keep-id)**
- Cause: keep-id stores a remapped copy of every image layer, the image disk use doubles
- Fix: `podman image prune -af` as the svc user, then grow the disk: `disk` in `tofu/locals.tf`, a targeted `tofu apply`, then `growpart <disk> <partition number>` and `resize2fs <root partition>` in the VM (names from `lsblk`)

**"User already exists" on the first Authentik login in an app**
- Cause: the app already has a local account with the same email
- Fix: log in locally and link the account in the app (Paperless: My profile, Connect)

**A unit dies with exit 137 although the app answers**
- Cause: the health check calls `127.0.0.1`, apps that check the Host header (Django: `DisallowedHost`) only accept the names they know, `localhost` among them
- Check: `podman exec <container> curl -sS -o /dev/null -w '%{http_code}' http://localhost:<port>` against the same call with `127.0.0.1`
- Fix: `health_cmd` (apps.yml) with `localhost`

**A value from `Environment=` arrives cut in two**
- Cause: systemd splits `Environment=` at spaces, `A=-o B=c` becomes two variables
- Check: `podman exec <container> env`
- Fix: no space (`-oUserKnownHostsFile=...`) or quotes around the whole assignment (`Environment="A=b c"`)

**A dir with ACLs loses write access after a deploy**
- Cause: with ACLs the group bits of the mode are the ACL mask, a `mode:` without group write caps every ACL entry at read
- Check: `getfacl <dir>`, the `#effective:` column
- Fix: a `mode:` in `apps.yml` whose group bits cover the ACL entries (`0775` on Semaphore's `aide` dir)

**A deploy stops at `Restart app` with "Could not find the requested service <app>-pod.service"**
- Cause: an earlier run failed after writing the quadlet files. A failed play drops its handlers, so the reload never ran, and the rerun sees no changed file to notify it again
- Fix: the role reloads before every start and restart now. By hand: `ansible <host> -b -m shell -a 'systemctl --user -M svc-<app>@.host daemon-reload'`

## Moving data between hosts or apps

Commands run on the pod VMs.

Owner mapping for the copied files: [podman_app, owner mapping](../ansible/roles/podman_app/README.md#owner-mapping)

**`rsync: command not found` on a pod VM**
- Cause: the pod VMs don't ship rsync
- Fix: `sudo find <dst> -mindepth 1 -delete && sudo cp -a <src>/. <dst>/` does the same as `rsync -a --delete`

## DNS, ingress and VPN

Commands run on the client, `ansible/` for the role changes.

**`resolvectl query` says "Data from: synthetic"**
- Cause: the answer came from `/etc/hosts`, not from DNS
- Fix: remove the stale line from `/etc/hosts`

**`resolvectl dns` doesn't switch to the new server**
- Cause: systemd-resolved keeps its current server
- Fix: set it in NetworkManager: `nmcli con mod "<connection>" ipv4.dns "<edge_ip> <dns_ip>" ipv4.ignore-auto-dns yes && nmcli con up "<connection>"`. In the browser: `about:networking#dns`, clear the cache

**VPN clients (iOS) resolve nothing**
- The NetBird nameserver group points at pod-2's overlay IP with port 1053 (dns-relay), not 53: NetBird's own DNS holds 53 on a peer
- dns-relay forwards to `dns_ip`

**Home Assistant answers 400 through edge**
- Cause: HA only trusts forwarded requests from its listed proxies
- Fix: `trusted_proxies` in HA must hold `edge_ip` (Settings, or `configuration.yaml`), then restart HA. A HAOS restore brings the old list back, check it after one

**AdGuard Home UI while Authentik is down**
- `ssh -L 3000:127.0.0.1:3000 <admin_user>@<edge_ip>`, then `http://localhost:3000`. There's no AdGuard user on purpose ([ADR 0032](adr/0032-edge-vm-traefik-adguard-on-nixos.md))

**Traefik logs "tls: bad certificate" right after a restart**
- Cause: for a moment it serves its default certificate, before the ACME one is loaded
- Harmless, it stops by itself

**Jellyfin won't play in one browser**
- Cause: the browser's ffmpeg lacks H.264
- Fix: on the client, not the server (install a full ffmpeg, or use another browser)

## NetBird VM, Rocky Linux

**ssh to the NetBird VM says "Connection refused" right after a failed login**
- Cause: fail2ban's sshd jail (`maxretry 3`, `bantime 1h`, rejects through firewalld). One login as a wrong user is enough, ssh offers every key and each counts. The guest agent can't help, EL disables `guest-exec`
- Fix: through another LAN host, the key stays on the controller: `ssh -J pve-2 <admin>@<netbird_ip> 'sudo fail2ban-client unban <your ip>'`

**A peer or address is banned and shouldn't be**
- Cause: CrowdSec (blocklist or a local ban) or the fail2ban jail `nginx-lan-only`
- Fix: `ssh netbird 'sudo cscli decisions list'`, then `sudo cscli decisions delete --ip <address>`. A blocklist ban returns with the next pull, so allow the address for good: `sudo cscli allowlists add homelab <address>`
- fail2ban: `sudo fail2ban-client status nginx-lan-only`, then `sudo fail2ban-client set nginx-lan-only unbanip <address>`
- More in [roles/crowdsec](../ansible/roles/crowdsec/README.md#unban)

**Gatus says `crowdsec up` or `crowdsec parsing` is failing**
- Cause: the engine stopped, the metrics port is closed, or nginx logs stopped reaching it, so parsed lines no longer rise
- Fix: `sudo systemctl status crowdsec crowdsec-firewall-bouncer`, `sudo cscli metrics`, `sudo cscli machines list`. Restart the engine, then the bouncer
- While the engine is down the bans stay as loaded and no new list arrives, nothing is blocked extra and nothing is cut off (fails open)

**Peers don't connect or the relay is used for everything**
- Check: the router still forwards 443/tcp and 3478/udp to `.250`, `ssh netbird 'apps ps'` shows `netbird` and `netbird-dashboard` up
- Check: `ssh netbird 'sudo ss -ulnp | grep 3478'` (STUN) and `curl -sk -o /dev/null -w '%{http_code}\n' https://nb.<domain>/api/accounts` from the LAN gives 401
- The relay runs inside the server container and goes over 443 (`/relay`), there is no relay port range anymore
- Logs: `ssh netbird 'apps logs netbird --tail 50'`

**nb.<domain> gives 502, nginx's error log says `connect() to 127.0.0.1:8081 failed (13: Permission denied)`**
- Cause: SELinux. The `http_port_t` label on the backend port is not enough, `httpd_t` may only bind such a port. Connecting to it needs `httpd_can_network_relay` (the AVC shows `name_connect` with `tcontext=...http_port_t`)
- Fix: the role sets the boolean. Check: `getsebool httpd_can_network_relay` is `on`
- Test from the LAN before the name points to the VM: `curl -s -o /dev/null -w '%{http_code}\n' --resolve nb.<domain>:443:<vm ip> https://nb.<domain>/api/accounts` gives 401

**SELinux blocks something after a change**
- Check: `sudo ausearch -m AVC -ts recent`
- A new backend port needs `http_port_t`: `semanage port -l | grep http_port_t`, the role sets it (`community.general.seport`)

**Gatus: netbird api red for a few minutes every few hours, `EOF` after about a second**
- Cause: one nginx upstream with `keepalive` served grpc (http/2) and `/api` (http/1.0). An idle grpc connection from the pool got reused for an `/api` request, the server reset it. nginx logs `upstream sent no valid HTTP/1.0 header`. Dashboard calls, `/oauth2` logins and new relay connections failed the same way
- Fix: one upstream per protocol, `netbird_grpc` with keepalive and `netbird_http` without (`nginx.conf.j2`, issue #65). Never share a keepalive upstream between `grpc_pass` and `proxy_pass`

**Installing CrowdSec fails: "The GPG keys listed for the crowdsec repository are already installed but they are not correct for this package"**
- Cause: packagecloud signs the repo metadata and the packages with different keys, the repo key alone doesn't verify a package
- Fix: `crowdsec_repo_key_urls` lists all three. After a key rotation compare them with packagecloud's own repo file: `curl -s 'https://packagecloud.io/install/repositories/crowdsec/crowdsec/config_file.repo?os=rocky&dist=9&source=script'`, its `gpgkey=` lines

## NixOS VM, edge

Commands run in `nixos/` on the controller, `ssh` for the VM.

**`nix flake check` or a build can't find a new file**
- Cause: flakes only see files git knows about
- Fix: `git add` (or `git add -N`) first

**The build doesn't see `private.yml`**
- Cause: `private.yml` is a symlink into the private folder, and nix copies the link, not its target
- Fix: `--override-input private path:<dir>` with a dir that holds a copy of `private.yml` and nothing else, the real one has vault.yml next to it and nix copies the whole dir into the store (`nixos/update.sh` does that)

**`nixos-rebuild switch --target-host` hangs**
- Fix: build locally, copy, switch on the VM:
  ```bash
  SYS=$(nix build --no-link --print-out-paths ".#nixosConfigurations.<host>.config.system.build.toplevel" --override-input private path:<dir with private.yml only>)
  nix copy --to ssh://root@<host_ip> "$SYS"
  ssh root@<host_ip> "nix-env -p /nix/var/nix/profiles/system --set $SYS && $SYS/bin/switch-to-configuration switch"
  ```
- Never Ctrl-C a switch on edge: it can stop while networkd reloads the LAN addresses, `.53` included. If it happened: `systemctl restart systemd-networkd` on edge, check with `dig @<dns_ip>`

## Proxmox, OpenTofu, VMs

Commands run in `tofu/` on the controller, `qm` on the Proxmox node.

**A restore ends with "Failed flush ... Input/output error", other VMs on the node show `io-error`**
- Cause: the node's LVM thin pool is full. Thin disks add up to more than the pool (`lvs` warns "Sum of all thin volume sizes exceeds"), a restore writes until nothing is left. pve-2's pool is 28 GB
- Check: `lvs pve`, the `data` row: `Data%` 100 and a `D` in the attributes (out of data space)
- Fix: `qm destroy <id> --purge` the broken restore, then `qm resume <id>` for every VM in `io-error` (`qm status`). QEMU paused them on the full disk and held the writes, nothing is lost
- Before a restore: free space in the pool has to cover the used part of the backup's disk

**`tofu validate` complains about a missing `macs.<guest>`**
- Fix: add a MAC to `private.yml`. Proxmox prefix plus three random bytes, in fish:
  `printf 'BC:24:11:%02X:%02X:%02X\n' (random 0 255) (random 0 255) (random 0 255)`

**`moved` blocks fail with a partial `-target`**
- Fix: move the state by hand: `tofu state mv '<old address>' '<new address>'`

**`tofu fmt` realigns lines after a comment**
- A comment line splits an alignment group, the lines below it align on their own. Expected

**A renamed VM keeps its old hostname or SSH keys**
- Cause: cloud-init only runs again on a new instance-id, which needs a cold stop and start, not a reboot
- Fix: `qm stop <vmid> && qm start <vmid>`. New SSH host keys follow, and a changed key fails the run on both controllers (AIDE accept on that host too):
  - ctl-0: `ssh-keygen -R <ip>` and `ssh-keygen -R <name>`, both are in `known_hosts`
  - Semaphore, its `known_hosts` is in the container (`-t`: sudo asks for a password): `ssh -t ctl-1 'cd / && sudo -u svc-semaphore XDG_RUNTIME_DIR=/run/user/2060 podman exec semaphore ssh-keygen -R <ip> -f /var/lib/semaphore/known_hosts'`
- PBS starts a new backup group `host/<new name>`, delete the old one in the PBS UI once it's not needed

**`qm reboot` hangs**
- Cause: no guest agent answering
- Fix: power off inside the VM, then `qm start <vmid>`

**Hardening sysctls are back to the kernel defaults after a reboot**
- Cause: Debian 13 reads only `/etc/sysctl.d/` at boot, not `/etc/sysctl.conf`
- Check: `cat /proc/sys/kernel/kptr_restrict` (2 is set, 0 is the default)
- Fix: `roles/vm_base` keeps them in `/etc/sysctl.d/90-vm-base.conf` (`vm_base_sysctl_file`), run `vm-preparation.yml`

**Routed NetBird traffic drops on pod-2**
- Check: `cat /proc/sys/net/ipv4/conf/all/rp_filter` on pod-2, 0 or 2 is fine, 1 (strict) drops the tunnel's return traffic
- Fix: `vm_base_rp_filter: 2` in `host_vars/pod-2.yml`, kept in `/etc/sysctl.d/90-vm-base.conf` across reboots

## Proxmox nodes, install and boot

Seen on the install of the new pve-3 ([bootstrap](bootstrap.md#pve-3-debian-with-luks-proxmox-on-top)). The same will happen on pve-1 and pve-2.

**The boot stops at `networking.service`, the node answers ping but not ssh, and there is no login prompt**
- Cause: the bridge is on DHCP. With ifupdown2 installed, apparmor denies `/sbin/dhclient` its unix sockets on kernel 7.0.14-31 (`journalctl -k | grep 'apparmor="DENIED"'` shows `profile="/sbin/dhclient"`), and `networking.service` waits without a limit. The screen shows only the last unit line
- Fix: a static `vmbr0` (address, gateway, no `inet6 auto`) before or right after `proxmox-ve` is installed. To get a stuck node going, see the entry about a stuck boot below, then `pkill dhclient`: the boot continues and ssh comes up. Fix the interfaces file before the next reboot

**chrony fails to start: `Fatal error : Could not send notification to $NOTIFY_SOCKET`**
- Cause: kernel 7.0.14-31 and the chronyd apparmor profile. `journalctl -k | grep chronyd` shows `DENIED operation="sendmsg" profile="/usr/sbin/chronyd" name="/systemd/notify"`, and the same for `/systemd/journal/dev-log`. The same package versions work on the older kernel of pve-1 (-26)
- Fix: `deploy-pve-apparmor.yml` ([`roles/pve_apparmor`](../ansible/roles/pve_apparmor/README.md)). By hand: put `/{,run/}systemd/notify w,` and `/{,run/}systemd/journal/dev-log w,` into `/etc/apparmor.d/local/usr.sbin.chronyd`, then `apparmor_parser -r -T -W /etc/apparmor.d/usr.sbin.chronyd` and `systemctl restart chrony`. Without `-T` the cached profile is loaded and nothing changes
- Run the playbook on a node before it reboots into a newer kernel

**The shutdown or reboot hangs for about 3.5 minutes, the screen shows a `..._crypt` error, then the box resets**
- Cause: a ZFS pool on a LUKS device stays imported, so the device is busy and the last `cryptsetup close` retries until systemd forces the reboot. Nothing is in the journal, it is written after the hang
- Check: `zpool list` before a reboot, and `systemctl is-active zfs-import@<pool>`
- Fix: `deploy-pve-zfs.yml` ([`roles/pve_zfs`](../ansible/roles/pve_zfs/README.md)) imports the pool by name and exports it at stop. The unit has to be active once: stop the guests, `zpool export <pool>`, `systemctl start zfs-import@<pool>`. A reboot takes about 40 s then

**"No bootable device" after the install from the live iso, with Secure Boot off too**
- Cause: the live image's installer copies the live system and leaves no signed shim. The firmware lists `debian` and finds nothing to boot
- Fix: boot the live stick, `apt install cryptsetup lvm2`, open the LUKS volume **with its crypttab name**, mount root, `/boot` and the ESP, bind `dev`, `proc`, `sys`, `run`, `chroot`. Then `apt install shim-signed grub-efi-amd64-signed cryptsetup-initramfs openssh-server`, `grub-install --bootloader-id=debian`, `grub-install --removable`, `update-initramfs -u -k all`, `update-grub`
- Prevention: the netinst iso, not the live one. Later `proxmox-ve` asks to keep the removable copy updated: `echo 'grub-efi-amd64 grub2/force_efi_extra_removable boolean true' | debconf-set-selections -v -u`, then `apt install --reinstall grub-efi-amd64`

**The boot stops in emergency mode after a disk of an old node went in**
- Cause: the old Proxmox system disk carries its own volume group `pve`. Two VGs with the same name, and the boot can mount the old root (`findmnt /` and `uname -r` show the old system)
- Fix: at the emergency shell `vgs -o vg_name,vg_uuid,pv_name`, then `vgrename <uuid of the old one> pve-old` (by UUID, the names are the same) and reboot. Its volumes stay reachable as `pve-old/...` ([new-hardware](new-hardware.md#replace-pve-3-the-swap), Phase B step 6)

**`apt update` fails with 401 on `enterprise.proxmox.com` after the PBS install**
- Cause: `proxmox-backup-server` adds `/etc/apt/sources.list.d/pbs-enterprise.sources`, enabled, and there is no subscription
- Fix: `Enabled: false` in that file ([bootstrap step 1](bootstrap.md#1-proxmox-nodes))

**A boot hangs and there is no ssh**
- Fix: in GRUB press `e`, remove `quiet` from the linux line and add `systemd.debug-shell=1`, boot with Ctrl-x. Alt+F9 is a root shell. `dmesg -n 1` stops the kernel messages on the screen, `kill -SIGRTMIN+21 1` turns systemd's status lines off. `systemctl list-jobs` shows what it waits for
- To keep it visible, `quiet` stays out of `GRUB_CMDLINE_LINUX_DEFAULT` (`update-grub` after): a hang shows where it stops

**The LUKS passphrase is asked twice at boot**
- Cause: the volume was opened under another mapper name than the one in `/etc/crypttab` (`crypt` instead of the crypttab name). The initramfs doesn't find its unlock line, it fails in the initrd and systemd asks again later
- Fix: open the volume with the crypttab name, then rebuild the image from the booted system (`dracut --force --regenerate-all`)

## Egress proxy (squid)

**apt or an ntfy push fails on the IoT gateway or the log LXC, Gatus `squid` is red**
- Cause: squid is down, or the client's name isn't in its sets
- Fix: `ssh squid systemctl status squid`. Test from the client: `curl -x http://<squid_ip>:3128 -I https://ntfy.sh`. A name that isn't allowed shows up as `TCP_DENIED` or `bump=terminate` in `/var/log/squid/access.log` on squid; add it to `squid_sets` and run `deploy-squid.yml`
- Gatus `squid denied <client>` red: a client asked for a name outside its sets in the last hour. Same log, grep the client's IP

**A locked client needs to get out and squid is down**
- Roll the client back: `lock: false` for it in `group_vars/all/squid.yml` and `deploy-pve-firewall.yml` (DNS and 80/443 are back). If squid is going away for good, then remove the client from `squid_clients` and run `deploy-squid.yml` (the apt drop-in goes). The ntfy scripts keep the proxy until `aide.yml -l <client>` renders them again

## Repo and checks

Commands run in the repo root (`just`, `git`) or `ansible/` on the controller.

**`just check` fails at "rendered_config/example up to date"**
- Cause: a template or `apps.yml` change renders new files, the hook writes them and fails once
- Fix: `git add -A rendered_config`, run `just check` again

**`rendered_config/example` lost files (many `D` in `git status`)**
- Cause: Ctrl-C during the render step of `just check`
- Fix: `just render && git add -A rendered_config`, then `git status --short rendered_config` shows only real changes

**Hooks report "files were modified by this hook" with nothing changed**
- Cause: two `just check` runs at the same time
- Fix: one at a time

**CI on `testing` shows a red X that says "Canceling since a higher priority waiting request ... exists"**
- Cause: a newer push to the same branch, the `concurrency` group of `ci.yml` cancels the older run
- Fix: nothing, the run of the newest commit is the one that counts

**`gh run view <id> --log-failed` prints nothing**
- Cause: the run was cancelled, or its logs aren't uploaded yet
- Fix: `gh run view <id>` first (jobs, failed step, annotations), then `gh run view --job=<job id> --log | tail -60`

**`gh run watch` fails with `HTTP 404 ... /actions/runs/?`**
- Cause: the run id came from `gh run list` before the push had a run, so it was empty
- Fix: `gh run list --branch testing -L 5`, then watch the id from the list

**ansible ad-hoc mangles `{{ ... }}` (podman/docker `--format`)**
- Cause: Ansible renders `{{ }}` in ad-hoc arguments as Jinja
- Fix: `--format json` and filter with `jq`, or run it over plain `ssh`

**ansible-lint: `partial-become`**
- Fix: `become: true` next to every `become_user:` on the same task

## Secrets

Never `--diff` a task that holds secrets: [ansible-layout, conventions](ansible-layout.md#conventions)

- **Semaphore: "Decryption failed (no vault secrets were found that could decrypt)"**: the template has no vault password. Edit the template, set the vault password key from the Key Store, every template on its own. The clone's `.vault_pass` is only a dummy
- **The render hook puts private files into `rendered_config/example`** (images, an `index.html`): the shell had `HOMELAB_PRIVATE_DIR` set (ctl-1's jumpbox does), and podman_app reads it before `private_dir`. `scripts/render_podman.sh` unsets it. Never commit such a render: `git checkout -- rendered_config && git clean -fd rendered_config`
- **vault.yml lands in plain on another host**: `ansible.builtin.copy` decrypts a vault file on the way by default. Copying the vault needs `decrypt: false` (`roles/ctl_base`, "Private files"). Check on the target: `grep -c '^\$ANSIBLE_VAULT' <path>/vault.yml` gives `1` when it's encrypted, nothing is printed

## AIDE

Commands run in `ansible/` on the controller.

The database hashes are the integrity anchor ([ADR 0009](adr/0009-aide-with-manual-accept.md)). Where the hashes live and how they sync: [aide role, hashes and sync](../ansible/roles/aide/README.md#hashes-and-sync)

**One host's report holds a whole package update, its twin's doesn't**
- Cause: `update.yml` accepts after an update only when the check right before was clean. A host with open changes carries the update into the next manual accept
- Fix: accept soon after a deploy, so the next update lands on a clean baseline

**Scratch work shows up in the report**
- Cause: AIDE watches the admin's home. `podman` as the admin user creates `~/.local/share/containers`, a clone adds every file of it
- Fix: scratch work in `/tmp`, remove leftovers before the accept

**A scan runs into the 1 h limit (`Timeout exceeded`), only on one node**
- Cause: something big under a watched path, a USB drive mounted under `/mnt` with 100k files on pve-3. The scan hashes all of it
- Fix: unmount before the next run. `/mnt` is excluded on the PVE nodes now, other places go into `aide_excludes_by_group`

**After an exclude change, the next run lists thousands of removed paths**
- Cause: the excluded paths are still in the old database, the first scan without them shows them as removed (the CT disks on pve-3: 96k paths)
- Fix: expected once. Check they all sit under the new exclude, then `aide-accept.yml -l <host>`

**The report in the run output is cut off**
- Cause: `aide_report_lines` limits the debug output to the first 150 lines
- Fix: the whole report is on the controller, `ansible/aide/reports/<host>.txt`, the last run of `aide-accept.yml` or `aide-auto-accept.yml` per host

**`--config-check` fails on EL: "unexpected character ':'" on the `database=` line**
- Cause: the 0.16 syntax on a newer AIDE. Rocky 9.9 ships 0.19, older EL 9 images had 0.16
- Fix: the role reads `aide --version` and writes `database_in=` from 0.17 (`aide_pre_017`). Rerun the playbook, the `database=` line gets replaced

**Expected entries**
- `/etc/lvm/archive/*.vg` on the PVE nodes: LVM keeps a copy of the metadata on every volume change, backup snapshots included
- `ASYNC FAILED` before a report: AIDE exits 1-7 when it finds changes, the task only fails from 14

Accepting many hosts in parallel: [aide role](../ansible/roles/aide/README.md#accepting-many-hosts)

## Backups (PBS)

Commands run on the host being backed up.

**A run fails with `pg_dump <name>`**
- Cause: the database container isn't running (the app is stopped)
- Fix: start the app, run again (`systemctl start pbs-backup.service`, it waits until done). An empty dump also fails the run on purpose

**Every run fails**
- pve-3 holds the datastore. With pve-3 down, every run fails and pushes to ntfy

**The pool backup in the storage CT fails or is slow**
- Cause: pve-3 down, the pool disk not mounted (the CT's bind source `<pool>/samba` is missing, so the CT doesn't start and no run happens, the Gatus heartbeat goes red), or the first run reading everything (hours, `pbs_timeout` is 12h for the CT)
- Fix: `ansible storage -b -a 'journalctl -u pbs-backup -n 20 --no-pager'`. The first run is a full read, later ones use `metadata` mode and only read changed files

## Storage (pool disk and bay)

**A disk is busy and you want to know who**
All on pve-3, one step at a time, stop at the first hit:
1. Which disks are on usb and mounted where: `lsblk -o NAME,TRAN,SIZE,MOUNTPOINTS`. The bay is the two LUKS mappings `bay-a`, `bay-b`
2. Which one is working, 5 seconds of `/proc/diskstats` (sectors since boot, the difference is the load):
   `a=$(grep -E " sd[a-z] " /proc/diskstats); sleep 5; b=$(grep -E " sd[a-z] " /proc/diskstats); paste <(echo "$a") <(echo "$b") | awk '{print $3, "read MB:", ($20-$6)*512/1e6, "write MB:", ($24-$10)*512/1e6}'`
3. A plain disk or mount: `sudo fuser -vm <mountpoint>` (or `fuser -v /dev/sdX*`) lists the processes holding it. The bay disks show nothing there, dm-crypt holds them in the kernel
4. The bay: `zpool status bay | grep -A2 scan` (a scrub), `zpool iostat -v bay 2 3` (reads or writes right now)
5. PBS on the bay: `sudo proxmox-backup-manager task list --limit 5`. The nightly sync into datastore 2 writes at full speed for a while, the weekly verify reads
6. Reads through virtiofs come from pod-3's apps (`/mnt/storage/bay-data`, `/mnt/storage/pool/data`): thumbnails, search indexing, Immich jobs. `apps logs <app>` on pod-3

**Is a disk healthy, how worn is an SSD (before more logging, or once in a while)**
On the node, as root. `lsblk -o NAME,TRAN,SIZE,MODEL` first, usb disks need `-d sat`:
1. Overall: `smartctl -H /dev/<disk>` says PASSED or FAILED
2. NVMe wear: `smartctl -a /dev/nvme0n1 | grep -E 'Percentage Used|Data Units Written|Media and Data Integrity|Unsafe Shutdowns'`. `Percentage Used` counts up to 100 (the rated writes), one data unit is 512,000 bytes
3. SATA SSD wear: `smartctl -A /dev/sdX | grep -iE 'Wear_Leveling|Media_Wearout|Percent_Lifetime|Total_LBAs_Written|Reallocated'`. The normalized value of the wear attribute counts down from 100, `Total_LBAs_Written` times 512 bytes is what was written
4. Spinning disks (the bay, `-d sat`): `smartctl -d sat -A /dev/sdX | grep -E 'Reallocated|Pending|Uncorrect|CRC'`. Anything above 0 and growing: scrub, then watch. CRC errors alone are mostly the usb cable or bridge
5. Writes per day: note `Data Units Written` (or `Total_LBAs_Written`), read it again a day later, the difference is the daily load. Compare it with the rated TBW of the model, a few GB a day is nothing for an SSD
6. Self-test once in a while: `smartctl -t long /dev/<disk>`, the result later in `smartctl -l selftest /dev/<disk>`. The bay spins down, a test keeps it awake for hours

**The shares are down after a boot, CT 300 is stopped**
- Cause: the pool disk didn't unlock or appear in time (`nofail` let the node boot without it), or the bay is missing. A bind source of the CT then sits on the root disk, and its hookscript (`storage-gate`, roles/pool) refuses the start. The start task log says which folder
- Fix: `systemctl status cryptsetup@pool`, `lsblk`. Unlock by hand if the TPM refused (`cryptsetup open <partition> pool`), `mount /mnt/storage/pool`. The CT also binds the bay datasets: `zpool status bay` has to show ONLINE and `mountpoint /mnt/storage/bay/timemachine` and `/mnt/storage/bay/backups` have to answer, then `pct start 300`. Don't `mkdir` or copy into the bare folder

**pod-3's apps wait or its virtiofs mount hangs**
- Cause 1: a disk was missing when pod-3 started. pod-3 booted on the stub folder, the marker `.pool-ok` isn't there, and the app units retry on `ExecStartPre=` (`systemctl --user -M svc-<app>@ status <app>` says activating, auto-restart). No app ever starts on an empty folder
- Fix 1: bring the disk back on pve-3 (`mountpoint /mnt/storage/pool`, `mountpoint /mnt/storage/bay-data`), then `qm stop 203` and `qm start 203`. virtiofsd keeps the folder it opened, a guest reboot doesn't pick up the real one
- Cause 2: virtiofsd died (killed, out of memory, the node's `virtiofsd` package updated under it). `ls /srv/data` in the guest hangs, `findmnt` still shows the mount
- Fix 2: `qm stop 203` (the guest can't unmount a dead mount), check the journal of the VM start on pve-3 (`journalctl -b -u 'pve*' | grep -i virtiofs`), `qm start 203`. Nothing on the disk is lost, an app that wrote at that moment replays its own journal
- `ausearch -m AVC -ts boot` in the guest should stay empty: a denial on the mount means the `context=` is missing from the fstab line (`findmnt -o TARGET,OPTIONS /srv/data`)

**A bay disk dropped, `zpool status bay` says DEGRADED or SUSPENDED**
- Cause: the USB bridge reset or the disk went to sleep and didn't come back. One disk gone = DEGRADED and the shares keep working. Both gone, or the bridge down = SUSPENDED and every access hangs
- Fix: check `dmesg | grep -i usb`, replug the bay, `cryptsetup open` the missing disk if its mapping is gone, then `zpool online bay <device>` and `zpool clear bay`. A long `zpool scrub bay` afterwards. A dead disk: `zpool replace bay <old> <new>` with a LUKS volume on the new disk first (`autoexpand` grows the mirror once both are bigger)

**The bay suspends when something writes after a quiet time, dmesg shows uas resets**
- Cause: the enclosures put the disks to sleep on their own timer. Over uas the bridge answers the first write to a sleeping disk with an error, the reset that follows drops the disk and the pool suspends
- Fix: the kernel quirks in `host_vars/pve-3.yml` (`pve_grub_cmdline_extra`, bridge id `bay_usb_bridge_id` in `private.yml`, `deploy-pve-grub.yml`, reboot). `cat /proc/cmdline` shows them, `lsusb -t` says `usb-storage` instead of `uas` for the bay. Then the `DEGRADED or SUSPENDED` steps above

**The bay is DEGRADED after a boot, the other disk was fine before**
- Cause: `zfs-import@bay` ran before the second LUKS volume was open. The bay volumes are `nofail`, so `cryptsetup.target` doesn't wait for them
- Fix: `zpool online bay <device>`, then `zpool status bay`. For good: `deploy-pve-zfs.yml -l pve-3`, its `crypt.conf` drop-in orders the import after both unlocks (`systemctl show zfs-import@bay -p After` lists both `systemd-cryptsetup@bay\x2d...`)

**The shutdown waits on the bay export, `zpool export` says busy**
- Cause: PBS holds datastore 2 on the bay and still runs when the export comes
- Fix: `deploy-pve-zfs.yml -l pve-3`, the PBS units get `After=zfs-import@bay` (`pve_zfs_pbs_pools`), so they stop before the export

**`zpool status bay` shows checksum errors on one disk**
- Cause: a bad cable or bridge first, an ageing disk second (both are old, same batch)
- Fix: `zpool clear bay`, scrub, and watch `smartctl -a` on both. If the count comes back, replace that disk

**A bay disk never spins down, or `hdparm -C` says `unknown`**
- Cause: the USB bridge ignores ATA power commands, or something reads the disk (a scan, a share in use). Some bridges reject `hdparm -S` and sleep on their own timer instead, `pool_spindown_minutes` does nothing there
- Fix: `hdparm -C /dev/sdX`, `fuser -vm /mnt/storage/bay`. The rule is in `/etc/udev/rules.d/60-pool-disks.rules` (`pool_spindown_minutes`)

**Gatus `sync-bay` heartbeat is red**
- Cause: the sync job from datastore 1 to 2 didn't finish or didn't run (bay down, or a snapshot failed its verification: only verified snapshots are copied)
- Fix: PBS UI, Administration, Sync Jobs, run it and read the task log. The webhook target and matcher are listed under Notifications

**Gatus `verify-pbs` heartbeat is red**
- Cause: the weekly verify job of datastore 1 failed (it pushed a failure) or didn't run
- Fix: PBS UI, datastore 1, the failed snapshots are marked. Run the verify job again and read the task log

## Known open

- Chromium hangs on the Authentik redirect for some apps, other browsers log in
