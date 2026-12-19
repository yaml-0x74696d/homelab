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

## Collect evidence in Semaphore

Use the existing inventory SSH key and vault password. The repository
must point to the reviewed revision. Run
`ansible/playbooks/netbird-evidence-preflight.yml` first. It checks SSH,
VM placement, the root-only evidence mount, binary transport, and Loki
from the collector.

Create a manual Ansible template for
`ansible/playbooks/netbird-evidence.yml`. Supply three survey variables
when launching it:

| Variable | Value |
|---|---|
| `incident_id` | Stable lowercase ID using letters, digits, or hyphens, such as `netbird-incident-01` |
| `incident_start` | Start of the Loki window in `YYYY-MM-DDTHH:MM:SSZ` UTC format |
| `incident_end` | Exclusive end of the Loki window in the same format |

Confirm independent recovery access before a live capture. The job
exports firewall, ingress, and audit streams to the incident directory
on the evidence volume. It splits queries at the line limit and records
their ranges and checksums. [Loki range query reference](https://grafana.com/docs/loki/latest/reference/loki-http-api/#query-logs-within-a-range-of-time)

The RAM path supports the rehearsed `local-lvm` configuration. It checks
free space on both ends and thin-pool metadata before submitting the
detached Proxmox task. The preflight requires at least 5 GiB free on
each end, more for VMs with larger memory settings, and thin-pool
metadata below 90%. It verifies the transferred byte count and
SHA-256 before removing the source snapshot. It uses one shared lock for
RAM capture and transfer. Log collection can still succeed when RAM
capture is blocked. The archive is a RAM-state export for investigation.

Retry with the same incident ID and exact UTC window. The receipt
`capture.json` records the source snapshot and archive verification.
After a transfer failure, the retry uses the same snapshot. After an
archive succeeds, the retry checks it again and continues source cleanup.
If the detached task state is uncertain, inspect the named unit and
Proxmox task before proceeding. After a runner crash, check that the
Semaphore job and Proxmox task have stopped before clearing a stale lock.

Review the RAM artifact 72 hours after capture. Keep or delete the
artifact by hand and retain the incident receipt to preserve
deduplication. The job leaves routine log retention unchanged.

See [Security](security.md) for the controls and
[central logging](adr/0043-central-logging-and-loki.md) for the collector path.
