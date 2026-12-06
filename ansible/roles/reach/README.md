# reach

- Checks every host of the play is up before a long run starts
- A host that's down fails loudly and the plays after it leave it out. The run goes on with the others

## Runs on

- First play of `playbooks/update.yml` and `playbooks/aide.yml`, on the same hosts as the plays after it
- `-l <host>` works as usual: only the limited hosts get checked

## How it works

1. `wait_for_connection` for up to `reach_timeout` seconds. Also tests the login, and sudo where the group uses it. Runs in `--check` too
2. Up: the host joins the group `reachable`. The plays after it target `<group>:&reachable`
3. Down: joins `reach_down` and fails. The run goes on with the others and exits non-zero at the end

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `reach_timeout` | `30` | Seconds to keep retrying a host before it counts as down |
<!-- settings:end -->

## Notes

- The group names `reachable` and `reach_down` are fixed: playbook host patterns can't read role variables
- `roles/update`'s summary reads `reach_down`
- Without this play, a `serial: 1` batch whose only host is down ends the whole playbook, so nothing after it runs
- A host that goes down after this check still fails as unreachable
- haos sits on pve-3 too, but Ansible never logs in there (`appliances`)

## Related

- [ADR 0024: OS updates through one Ansible run](../../../docs/adr/0024-ansible-run-os-updates.md)
- `update`, `aide` roles (their playbooks start with this play)
