# 49. Squid egress proxy for guests whose egress can be enforced from outside

Status: Accepted

Touches: service:squid, role:squid, role:squid_client

## Context

- The IoT gateway and the log LXC reach the internet for apt and ntfy. The IoT gateway's guest firewall already limits it to TCP 80 and 443, but any name on those ports is open, and a camera is planned that must reach one vendor name only
- A root shell in a guest can change the guest's own firewall, so a rule only counts if it sits outside: the PVE guest firewall in front of the NIC
- The PVE nodes are different. A rule on the host itself is no enforcement against root on that host
- The nodes need apt and the login alerts even when the rest of the lab is down

- Alternatives:
  - tinyproxy (why not: one allowlist for every client, the camera would get the names the others need)
  - Transparent interception on the router or a gateway (why not: the router firewall can't filter per host by name, and an interception box needs routing changes for every guest)
  - Router firewall rules (why not: it sees addresses, not names, and a CDN has no stable ones)
  - apt-cacher-ng (why not: apt only, ntfy and the camera's pushes still go out directly)
  - Squid with decryption (why not: certificates on every client for names that are only checked, not read)
  - Squid for every host including the nodes (why not: see below)
  - Squid as an explicit proxy, TLS spliced by name (chosen)
- Why: an explicit proxy works with apt and curl as they are, the client's own name list is one map, and peeking at the TLS name needs no decryption

## Decision

- A Debian LXC `squid` (CT 303 on pve-3, 1 core, 256 MB) with `squid-openssl`, listening on `squid_ip:squid_port` only. The IoT gateway, the log LXC and the build VM ([0068](0068-build-box-as-a-nixos-vm.md)) are clients now, the camera comes later
- Policy lives in `group_vars/all/squid.yml`: named domain sets, and per client the sets it may reach plus a `lock` flag. The deny rules come before any allow: localhost, link-local, the LAN, `CONNECT` to anything but 443
- TLS is peeked for the server name and spliced when the name is in the client's sets, everything else is terminated. Nothing is decrypted, the cert on the listener is self-signed and signs nothing
- No cache. `forwarded_for` is deleted and `via` is off
- Non-TLS traffic after a `CONNECT` gets an error, except a client's `tunnel` sets: the build VM's `git push` to `ssh.github.com:443`. Squid sees no name in it, only the `CONNECT` line limits it
- `lock: false`: apt and the ntfy scripts use the proxy, the guest firewall doesn't force it. `lock: true`: the guest firewall (`iot.fw`, `log.fw`, `build.fw`) lets the client out to squid only (build keeps its LAN targets)
- A locked client gets no DNS. The client hands squid the host name, squid resolves it
- The PVE nodes stay direct. A rule on the node is no enforcement against root, and squid would be a single point of failure for hypervisor updates and login alerts
- The access log is a local file with the client, status, URL, server name and bump mode, rotated daily, 7 days. It doesn't go to the log LXC: the camera's push times would sit there for 90 days
- Gatus fetches a Debian URL through the proxy and stays direct itself. A timer counts denied requests per client from the log into a node-exporter textfile metric, Gatus asks Prometheus for any increase in the last hour
- The curl calls of AIDE and login-notify use the proxy when the host is a client, and retry on every error
- Rollout: after the pve-3 swap. `macs.squid` into the real `private.yml` (tofu reads it on every plan), targeted `tofu apply` of the squid CT, `deploy-pve-firewall.yml`, `base.yml -l squid`, `deploy-squid.yml`, `aide.yml -l squid,iot,log` (the proxy URL is baked into `aide-check`), `deploy-app.yml` for prometheus and gatus, `base.yml -l log`. Clients start unlocked, the log is watched for a few days and the deny counter's regex is checked on the CT, then `lock: true` and `deploy-pve-firewall.yml`

- Enforced by: the PVE guest firewall (`iot.fw`, `log.fw`, `build.fw`, `squid.fw` in `roles/pve_firewall`), `squid -k parse` before the config lands, the Gatus checks `squid` and `squid denied <client>`

## Consequences

- Easier: one place to see and change what each client may reach
- Easier: a client that is compromised reaches its own few names, not the internet and not the LAN
- Easier: apt and curl need a proxy URL only, nothing in the clients is custom

- Harder: a new name for a client is a change in `squid.yml` plus `deploy-squid.yml`
- Harder: one more guest to patch and watch, it is first in `update.yml`
- Harder: the squid LXC's node-exporter gets a textfile dir

- Accepted: domain fronting, a name on an allowed CDN can serve more than the lab wants
- Accepted: squid down means no apt and no ntfy pushes from the clients, and on locked hosts lost pushes. The curl retries and the Gatus probe soften it
- Accepted: squid's access log isn't forwarded, so nothing off the box guards it against tampering (follows from keeping the camera's push times local)
- Accepted: the PVE nodes, pod VMs and the other guests still reach the internet directly
- Later: the camera as a client with its own set, and the same for any other guest that gets a locked firewall

- Related: [0019](0019-ntfy-single-alert-channel.md) (ntfy), [0022](0022-central-logging-relp.md) (central logging, not used for this log), [0027](0027-gatus-generated-from-apps-map.md) (Gatus), [0028](0028-iot-gateway-lxc.md) (IoT gateway), [0048](0048-searxng-egress-through-mullvad.md) (the other egress lock), [0068](0068-build-box-as-a-nixos-vm.md) (build vm)
