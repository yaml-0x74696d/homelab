# configs

Every file that went onto a node or host, as it was used. File names: the target path with `/` → `-`.

- `node/` - on all three kube nodes, identical
- `node/etc-containerd-config.toml` - full containerd 2.4 config, copied from kube-1 (only SystemdCgroup + enable_selinux differ from `containerd config default`)
