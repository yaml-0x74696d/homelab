# netbird_audit

The timer on `ctl-1` reads NetBird audit events over HTTPS with a dedicated
Auditor token and sends every event to the journal, one JSON line each. The
API response, token, meta, e-mails, names and IPs stay out of the journal.

The first successful poll backfills events the server returns. NetBird
0.83.2 returns at most 10,000 audit events per request. Backfill is processed
oldest ID first in batches and alert rules filter for `"backfill":false`.
A checkpoint in the systemd state directory prevents ordinary repeats. A
service interruption between writing a batch and saving the checkpoint can
repeat that batch. Use the event ID when comparing records.

## Lines and Loki labels

ctl-1 sends its journal over RELP (roles/rsyslog, imjournal). The collector
writes one file per host and program (`server.conf.j2`), Alloy turns the path
into the `host` and `program` labels (`alloy.alloy.j2`). Every line lands in
`{host="ctl-1", program="netbird_audit"}`.

| Line | When |
|---|---|
| `{"event_id":N,"activity_code":"…","event_time":"<utc iso>","backfill":bool,"initiator_id":"…","target_id":"…","class":"login\|change","initiator_known":bool}` | each event |
| `{"heartbeat":true,"last_id":N,"token_days_left":D}` | end of each good poll; `D` is `null` without `netbird_audit_token_expires` |
| `{"tamper":true,"reason":"audit history no longer overlaps checkpoint"}` | checkpoint ID gone from the server's history, then exit 1 |
| `{"tamper":true,"reason":"audit event at checkpoint changed"}` | event at the checkpoint has a new time, then exit 1 |

- `class` is `login` for the codes in `netbird_audit_login_codes` (logins and sessions in NetBird's `management/server/activity/codes.go`), `change` for everything else. `mcp.session.replay` (token reuse) stays a `change` on purpose
- `initiator_known` is true when `initiator_id` is in `netbird_audit_known_initiators` (private.yml). System events have `initiator_id` `sys` or empty
- `initiator_id` and `target_id` are NetBird object IDs from the API's event (`shared/management/http/api/types.gen.go`, `Event`)
- A failed poll (transport, HTTP, bad payload) writes no heartbeat, so the absent alert catches it. Other errors go to stderr as plain text under the same labels

## Reset after a database rebuild

A restored or rebuilt NetBird database makes the next poll fail with a
tamper line. Investigate first: this is also what a wiped history looks like.
Then deploy once with `-e netbird_audit_reset=true`. It removes the checkpoint
and the next poll backfills the current history.

## Hardening

The unit runs with a dynamic user, no capabilities, `@system-service`
syscalls, private devices, protected kernel tunables/modules/logs, no W+X
memory, `AF_UNIX AF_INET` only and IP traffic to `netbird_audit_address`
only. Settings come from `/etc/default/netbird-audit` (0600, read by systemd),
not argv, so the known-initiator list stays out of `ps`.

## Deploy and rotate the token

Mint a dedicated expiring Auditor token. On `ctl-1`, run this in Bash to
store it as a host-encrypted credential. This also replaces the credential
when rotating. The token prompt is hidden.

```bash
sudo -v && (
  set -e
  sudo mkdir -p /etc/credstore.encrypted
  work=$(sudo mktemp -d /etc/credstore.encrypted/netbird-audit.XXXXXX)
  trap 'sudo rm -rf -- "$work"' EXIT
  IFS= read -rsp 'NetBird Auditor token: ' token
  printf '\n'
  test -n "$token"
  printf '%s' "$token" | sudo systemd-creds encrypt --with-key=host --name=netbird_audit_token - "$work/netbird_audit_token"
  unset token
  sudo chmod 0600 "$work/netbird_audit_token"
  sudo mv -fT -- "$work/netbird_audit_token" /etc/credstore.encrypted/netbird_audit_token
)
```

From the controller's `ansible/` directory, preview the files and deploy
with `ansible-playbook playbooks/deploy-netbird-audit.yml`. On `ctl-1`,
verify the timer and start one poll manually if you want to test immediately.

```bash
sudo systemctl start netbird-audit.service
systemctl show netbird-audit.service -p Result -p ExecMainStatus
sudo journalctl -t netbird_audit --since '-5 minutes' --no-pager
systemctl list-timers netbird-audit.timer --no-pager
```

The first run ends with a heartbeat line even without events. Check for
`Result=success`, an active timer and the heartbeat. Events that were written should be
visible in Loki under `{host="ctl-1", program="netbird_audit"}`. When rotating,
revoke the old token after a successful poll with the replacement. Mint a new
token if the encrypted credential cannot be recovered on a different host.
To pause collection, run `sudo systemctl stop netbird-audit.timer` on
`ctl-1`. Its checkpoint survives a pause.

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `netbird_audit_fqdn` | `netbird_fqdn` | HTTPS hostname on the NetBird certificate |
| `netbird_audit_address` | `netbird_ip` | LAN IPv4 for the NetBird API |
| `netbird_audit_interval` | `60s` | systemd interval between completed polls |
| `netbird_audit_request_timeout` | `15` | Seconds allowed for one API request |
| `netbird_audit_max_response_bytes` | `33554432` | Largest API response to accept, in bytes |
| `netbird_audit_batch_size` | `100` | Maximum events forwarded in one poll |
| `netbird_audit_credential_file` | `/etc/credstore.encrypted/netbird_audit_token` | Host-encrypted systemd credential containing the Auditor token |
| `netbird_audit_known_initiators` | `[]` | NetBird user IDs whose changes are expected (`initiator_known: true`), set in private.yml |
| `netbird_audit_login_codes` | see `defaults/main.yml` | Activity codes that get `class: login`; every other code is `change` |
| `netbird_audit_token_expires` | `""` | Expiry date of the Auditor token, `YYYY-MM-DD`, for `token_days_left`; empty = `null` |
| `netbird_audit_reset` | `false` | `true` removes the checkpoint, the next poll backfills (after a NetBird database rebuild) |
<!-- settings:end -->

## Related

- [NetBird WAN detection](../../../docs/netbird-wan-detection.md): how this part fits the detection, verify and troubleshooting, and the [incident runbook](../../../docs/netbird-egress-runbook.md)
- [ADR 0071: WAN detection and containment for the NetBird VM](../../../docs/adr/0071-netbird-wan-detection-and-containment.md)
- [NetBird](../../../docs/netbird.md)
