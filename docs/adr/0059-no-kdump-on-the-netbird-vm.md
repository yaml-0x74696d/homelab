# 59. No kdump on the NetBird VM

Status: Accepted

Touches: host:netbird, role:netbird_server

## Context

- The Rocky 9 cloud image turns kdump on and reserves memory for its capture kernel at boot (`crashkernel=1G-2G:192M,...`)
- kdump writes a dump of the kernel's memory to `/var/crash` after a kernel panic. It's for post-mortem analysis of kernel bugs with the `crash` tool, nothing else: no protection, no recovery, no help with a crashed app or container
- The NetBird VM has 2 GB, about 1.5 GB usable with the balloon. On it `kdump.service` failed at every boot, so the reservation cost memory and gave nothing
- pod-3 (Rocky 10, 24 GB) runs kdump fine and isn't part of this

- Alternatives:
  - Fix kdump: a bigger reservation or a smaller capture initramfs (why not: more memory taken from a small VM, for dumps nobody would read)
  - Mask only the service and keep `crashkernel=` (why not: the memory stays reserved)
  - Remove the kdump package and the reservation (chosen)
- Why: the VM is restarted or rebuilt after a crash, never debugged. The journal and the logs on the log LXC are enough

## Decision

- `roles/netbird_server` removes `netbird_server_kdump_package` (`kexec-tools` on EL 9) and drops `crashkernel=` from every boot entry with grubby, while `netbird_server_kdump` is false (the default)
- Without the package no kernel update puts `crashkernel=` back, its kernel-install hook is gone too
- The change applies at the next boot, like the role's other kernel args

- Enforced by: the role on every `deploy-netbird.yml`

## Consequences

- Easier: about 192 MB more for NetBird and CrowdSec
- Easier: no failed unit in the login banner or in monitoring
- Easier: one boot argument less

- Harder: after a kernel panic there is no dump. What's left is the journal, if it reached the disk, and the RELP logs on the log LXC

- Accepted: a kernel bug on this VM can't be analysed after the fact. For that: `netbird_server_kdump: true`, more memory for the VM, then install the package and set `crashkernel=` again by hand

- Related: [0051](0051-netbird-vm-on-rocky-linux-9.md) (the Rocky VM), [0043](0043-central-logging-and-loki.md) (logs on the log LXC)
