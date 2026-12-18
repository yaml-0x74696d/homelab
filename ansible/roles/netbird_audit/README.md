# netbird_audit

The timer on `ctl-1` reads NetBird audit events over HTTPS with a dedicated
Auditor token. It sends peer enrollments and removals, setup-key changes,
and policy or group changes to the journal. Records contain the event ID,
code, event time and a backfill flag. The API response, token, actor and
target details stay out of the journal.

The first successful poll backfills events the server returns. NetBird
0.83.2 returns at most 10,000 audit events per request. Backfill is processed
oldest ID first in batches and future alert rules should filter for
`"backfill":false`. A checkpoint in the systemd state directory prevents
ordinary repeats. A service interruption between writing a batch and saving
the checkpoint can repeat that batch. Use the event ID when comparing records.
Investigate a checkpoint error before resetting it, particularly after a
NetBird database restore or a prolonged outage.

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

The first run can legitimately have no selected events. Check for
`Result=success` and an active timer. Events that were written should be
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
| `netbird_audit_batch_size` | `100` | Maximum security events forwarded in one poll |
| `netbird_audit_credential_file` | `/etc/credstore.encrypted/netbird_audit_token` | Host-encrypted systemd credential containing the Auditor token |
<!-- settings:end -->
