# NetBird outbound firewall incident runbook

Use this when the NetBird VM makes an unexpected outbound connection.
Keep an independent recovery session open over the router's WireGuard
connection before considering containment.

## Confirm the event

In Grafana Explore, select Loki, switch to Code, and set an absolute time
range around the report. Start with this query and narrow the results by
destination or destination port.

```logql
{program="pve_firewall_out"}
```

Record the packet timestamp and timezone, Loki `host`, VMID, verdict,
protocol, source, and destination. An `ACCEPT` on a TCP SYN shows the
firewall allowed the attempt. Check independently collected logs on the
destination or service to establish whether the connection completed.
Coverage depends on which firewall rules log. [Proxmox firewall logging](https://github.com/proxmox/pve-docs/blob/master/pve-firewall.adoc)

From the controller, check the VM's current placement. Use a reachable
cluster node for the query, and check the VMID against the inventory.

```bash
ssh root@pve-2 'pvesh get /cluster/resources --type vm --output-format json' |
  jq -e '.[] | select(.vmid == 250) | {vmid, name, node, status}'
```

The Loki `host` identifies where the packet was logged. If the VM has
moved, use that host to look for the original record in
`/var/log/pve-firewall.log` and its rotations. On the collector, look under
`/var/log/remote/<host>/pve_firewall_out.log` and its rotations.

## Check related events

Run these separately in Explore. Extend the audit range past the firewall
event to allow for polling and forwarding delays.

```logql
{host="ctl-1", program="netbird_audit"} |= `"backfill":false`
```

```logql
{host="netbird", program="netbird_ingress"}
```

Compare audit `event_time` with the packet timestamp. Check for peer,
setup-key, policy, or group changes. The watcher emits event IDs and codes.
Use Auditor access if you need to inspect actors or targets. If the
audit query is empty, check the watcher on `ctl-1` for the incident window.
Enter both times in `YYYY-MM-DD HH:MM:SS` format.

```bash
read -rp 'Incident start (UTC): ' incident_start &&
  read -rp 'Incident end (UTC): ' incident_end &&
  sudo journalctl -u netbird-audit.service \
    --since "$incident_start UTC" --until "$incident_end UTC" --utc --no-pager
```

Record gaps in coverage. The ingress stream contains route and source
classes and HTTP status codes. Use timing to guide the investigation.
Attributing the outbound connection to a request requires independent
evidence.

## Preserve evidence and decide on containment

Save relevant host and collector records with the raw Loki export in
restricted evidence storage outside the checkout. Record the exact
queries, absolute time ranges, exporter, collection time in UTC, and any
missing data or export limits. Keep peer addresses out of notifications.
From the evidence directory, run `sha256sum` on the exported files and
save the result in a manifest. Check it with `sha256sum -c SHA256SUMS`.
[Grafana log exports](https://grafana.com/docs/grafana/latest/visualizations/explore/logs-integration/)

The operator decides whether to isolate the VM or remove a peer. Confirm
recovery access and the rollback path before a manual action. Record the
time, operator, and action taken. If activity is ongoing, preserve what is
available and bring the containment decision forward while evidence
collection continues.

See [Security](security.md) for the controls and
[central logging](adr/0043-central-logging-and-loki.md) for the collector path.
