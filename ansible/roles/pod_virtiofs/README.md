# pod_virtiofs

- Mounts the virtiofs shares of pve-3 in a pod VM (pod-3), makes the shared data user `ocdata` and raises the inotify watches
- Leaves the host side to `pve_virtiofs` and the VM's devices to OpenTofu, the mapping of a container's uid onto `ocdata` and the mount gate to `podman_app`

## Runs on

- The pod VMs that set `pod_virtiofs` in `host_vars/` (pod-3), in `vm-preparation.yml` after `podman_base`. With an empty list the role does nothing
- The VM needs a `qm stop` and `qm start` after the tofu apply that adds the devices ([ADR 0052](../../../docs/adr/0052-virtiofs-for-pod-3-data.md))

## How it works

1. Stops if a `pbs_archives` path lies on a share: pod-3's own PBS job must not back them up
2. Group and user `ocdata` (`pod_virtiofs_user`, uid and gid `pod_virtiofs_uid`, the host's), `nologin`, no home, locked
3. A root-owned mount point per entry of `pod_virtiofs`
4. fstab line and mount per entry: `<tag> <path> virtiofs context="system_u:object_r:container_file_t:s0",nofail 0 0` (`pod_virtiofs_mount_opts`). Never `:z` or `:Z` on a volume from there. The `context=` is what lets every container's label use the mount
5. `fs.inotify.max_user_watches` = `pod_virtiofs_inotify_watches` in `pod_virtiofs_sysctl_file`

## Settings

<!-- settings:start -->
| Variable | Default | What |
|---|---|---|
| `pod_virtiofs_mounts` | `[]` | The shares to mount, set in host_vars. empty = the role does nothing |
| `pod_virtiofs_context` | `system_u:object_r:container_file_t:s0` | SELinux context= of the mounts, so containers can use them without a relabel |
| `pod_virtiofs_mount_opts` | `['context="{{ pod_virtiofs_context }}"', nofail]` | Mount options in fstab |
| `pod_virtiofs_user` | `ocdata` | Name of the shared data user, nologin |
| `pod_virtiofs_uid` | `storage_data_uids.ocdata` | Its uid (and gid), the host's ocdata |
| `pod_virtiofs_inotify_watches` | `524288` | fs.inotify.max_user_watches, a budget per uid shared by the apps that run as ocdata |
| `pod_virtiofs_sysctl_file` | `/etc/sysctl.d/91-pod-virtiofs.conf` | The sysctl.d file that sets it |
<!-- settings:end -->

Also from group_vars: `storage_data_uids` (`storage.yml`, ocdata's uid), `podman_apps_root` (the pbs default archive). The list itself, `pod_virtiofs`, is in `host_vars/pod-3.yml`.

## Notes

- The mounts have no automount and no `noatime`, `nofail` lets the VM boot when the device is missing. The apps wait for it (`findmnt -t virtiofs` and the marker file, `podman_app`)
- The uid is shared on purpose: OpenCloud, Jellyfin and Paperless act as the same user on the data, so isolation between them is which folders each gets mounted, and Jellyfin's are read-only ([security](../../../docs/security.md))
- The inotify budget is per uid. If OpenCloud's watcher runs out, raise `pod_virtiofs_inotify_watches`
- AIDE excludes the mount points (`aide_excludes_by_group` in `roles/aide`)

## Related

- [ADR 0052: virtiofs for pod-3's data](../../../docs/adr/0052-virtiofs-for-pod-3-data.md)
- `pve_virtiofs` (host side), `podman_app` (`pool`, `data_uid`)
