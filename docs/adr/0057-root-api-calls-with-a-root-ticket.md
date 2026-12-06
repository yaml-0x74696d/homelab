# 57. Root-only API calls from tofu use a short-lived root ticket, 2FA stays on

Status: Accepted

Touches: none

## Context

- Tofu logs in to Proxmox with an API token for `root@pam` ([0001](0001-tofu-and-cloud-init-for-vms.md))
- Bind mounts on an LXC (a mount point with a host path) and hookscripts can only be set by `root@pam` itself. Proxmox refuses them for an API token, whatever its privileges. The storage CT has both
- `root@pam` has TOTP 2FA and recovery keys
- The old runbook said to turn 2FA off for that apply. With recovery keys set that isn't possible without deleting them, and it weakens the account for the run anyway
- The Proxmox login takes two steps with 2FA: the password returns a TFA challenge, the TOTP code then returns a ticket. The provider takes a ticket from the environment instead of a password

- Alternatives:
  - 2FA off for the apply (why not: rejected, needs the recovery keys deleted, and the account is open meanwhile)
  - More privileges on the token (why not: impossible, these calls are root@pam only)
  - Set the bind mounts and the hookscript by hand, outside tofu (why not: tofu and the node drift apart)
  - Log in by hand with password and TOTP, hand tofu the ticket (chosen)
- Why: 2FA stays on all the time, and the ticket ends by itself

## Decision

How it runs, for a targeted apply only:
1. POST `/access/ticket` with `root@pam` and the password, which returns a TFA challenge
2. POST `/access/ticket` again with `tfa-challenge=<challenge>` and `password=totp:<code>`, which returns the ticket and the CSRF token
3. Export them as `PROXMOX_VE_AUTH_TICKET` and `PROXMOX_VE_CSRF_PREVENTION_TOKEN`, and unset the password
4. `tofu apply -target=<the resource> -var 'pve_api_token='`, the empty token makes the provider use the ticket
5. Unset the two variables afterwards

- The ticket lives 2 hours
- A saved plan file can't be applied with `-var`, so the apply runs straight after a plain `tofu plan`, not from a plan file
- Everything else keeps using the token
- The steps are in [tofu/README.md](../../tofu/README.md#1-login-and-storage)

- Enforced by: Proxmox itself, a token can't make these calls and the login needs the TOTP code

## Consequences

- Easier: 2FA and the recovery keys stay as they are
- Easier: no root password sits in tfvars or the environment during the apply

- Harder: the few root-only applies need a hand step with a TOTP code
- Harder: an apply that changes the storage CT's bind mounts or hookscript fails with the token alone, it has to be targeted and run with the ticket

- Accepted: the ticket is a full root session for 2 hours while it is exported

- Related: [0001](0001-tofu-and-cloud-init-for-vms.md) (tofu), [0016](0016-ansible-vault-for-secrets.md) (secrets), [0055](0055-pool-on-the-old-sata-ssd.md) (storage CT binds), [0056](0056-usb-bay-sleeps-on-its-own.md) (start gate hookscript)
