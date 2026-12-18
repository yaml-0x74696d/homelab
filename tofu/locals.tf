locals {
  # same facts ansible uses: ips, vmids, admin user, ssh key, pool paths. one source.
  net     = yamldecode(file("${path.module}/../ansible/group_vars/all/network.yml"))
  ports   = yamldecode(file("${path.module}/../ansible/group_vars/all/ports.yml"))
  hosts   = yamldecode(file("${path.module}/../ansible/group_vars/all/hosts.yml"))
  storage = yamldecode(file("${path.module}/../ansible/group_vars/all/storage.yml"))
  apps    = yamldecode(file("${path.module}/../ansible/group_vars/all/apps.yml"))

  # per-lab values (domain, macs, disks), see private.yml.example next to it
  priv = yamldecode(file("${path.module}/../ansible/group_vars/all/private/private.yml"))
  macs = local.priv.macs

  pve_endpoint = var.pve_endpoint != "" ? var.pve_endpoint : "https://${local.net.pve1_ip}:${local.ports.pve_ui_port}/"
  lan_prefix   = split("/", local.net.lan_cidr)[1]
  # private.yml's admin_ssh_pubkey first: ctl-1 has no key file (ADR 0061), and both controllers must hand over the same key
  ssh_keys = concat(
    [trimspace(try(local.priv.admin_ssh_pubkey, "") != "" ? local.priv.admin_ssh_pubkey : file(pathexpand(local.hosts.admin_ssh_pubkey_file)))],
    # ctl-1 too, so a guest made from ctl-1 or build is reachable without ctl-0 (ADR 0068)
    try(local.priv.ctl1_ssh_pubkey, "") != "" ? [trimspace(local.priv.ctl1_ssh_pubkey)] : []
  )

  # vm specs. macs come from private.yml: they pin dhcp leases, nixos matches edge's nic by it.
  # netbird (rocky 9): a rebuild beside the live vm runs on netbird_build_ip with its own mac (macs.netbird_rocky).
  # the cutover deletes both entries (network.yml, private.yml), the vm then has netbird_ip and the old mac (roles/netbird_server/README.md).
  # image: guest_os in network.yml. debian = the downloaded cloud image, rocky = the rocky 10 cloud image downloaded to pod-3's node (the netbird vm has its own rocky 9 image).
  # balloon = min floor; guest runs at `memory`, host reclaims toward `balloon` only under pressure.
  # floors sit >= real usage: guests have no swap, so squeezing below working set OOMs a container.
  vms = {
    "pod-1" = { vmid = local.net.vmids.pod1, node = local.net.guest_nodes["pod-1"], cores = 4, memory = 4096, balloon = 3072, disk = 32, ip = local.net.pod1_ip, mac0 = local.macs["pod-1"].lan, image = local.net.guest_os["pod-1"] }
    "pod-2" = { vmid = local.net.vmids.pod2, node = local.net.guest_nodes["pod-2"], cores = 4, memory = 4096, balloon = 2048, disk = 32, ip = local.net.pod2_ip, mac0 = local.macs["pod-2"].lan, image = local.net.guest_os["pod-2"] }
    "pod-3" = { vmid = local.net.vmids.pod3, node = local.net.guest_nodes["pod-3"], cores = 4, memory = 24576, balloon = 16384, disk = 64, ip = local.net.pod3_ip, mac0 = local.macs["pod-3"].lan, image = local.net.guest_os["pod-3"] }
    # edge: no balloon squeeze, lan dns + every route live here and nixos builds its upgrades on the box
    "edge"    = { vmid = local.net.vmids.edge, node = local.net.guest_nodes["edge"], cores = 1, memory = 1536, balloon = 1536, disk = 16, ip = local.net.edge_ip, mac0 = local.macs.edge.lan }
    "netbird" = { vmid = local.net.vmids.netbird, node = local.net.guest_nodes["netbird"], cores = 2, memory = 2048, balloon = 1536, disk = 24, ip = try(local.net.netbird_build_ip, local.net.netbird_ip), mac0 = try(local.macs.netbird_rocky.lan, local.macs.netbird.lan) }
    # haos: no balloon floor, ha keeps its state in ram and the esphome add-on compiles there
    "haos" = { vmid = local.net.vmids.haos, node = local.net.guest_nodes["haos"], cores = 2, memory = 3072, balloon = 0, disk = 32, ip = local.net.haos_ip, mac0 = local.macs.haos.lan }
    # sandbox: compose trials (ADR 0063). off between trials, pve picks the mac (static ip, no lease to pin)
    # build: work box on nixos (ADR 0061), kit image builds need the disk. no squeeze, zram inside
    "build"   = { vmid = local.net.vmids.build, node = local.net.guest_nodes["build"], cores = 2, memory = 4096, balloon = 4096, disk = 40, ip = local.net.build_ip }
    "sandbox" = { vmid = local.net.vmids.sandbox, node = local.net.guest_nodes["sandbox"], cores = 4, memory = 8192, balloon = 0, disk = 32, ip = local.net.sandbox_ip, mac0 = null, image = local.net.guest_os["sandbox"], on_boot = false }
  }
  # the cloud-init debian/rocky vms, one resource for all of them
  pod_vms = { for k, v in local.vms : k => v if startswith(k, "pod-") || k == "sandbox" }

  lxcs = {
    "storage" = { vmid = local.net.vmids.storage, node = local.net.guest_nodes["storage"], cores = 2, memory = 1024, swap = 512, disk = 24, ip = local.net.storage_ip, mac = local.macs.storage.lan }
    # log: loki + alloy next to rsyslog. loki_disk is its own volume at /var/lib/loki, so a full loki can't stop rsyslog
    "log"   = { vmid = local.net.vmids.log, node = local.net.guest_nodes["log"], cores = 1, memory = 1024, swap = 256, disk = 32, loki_disk = "16G", evidence_disk = "16G", ip = local.net.log_ip, mac = local.macs.log.lan }
    "iot"   = { vmid = local.net.vmids.iot, node = local.net.guest_nodes["iot"], cores = 1, memory = 512, swap = 256, disk = 8, ip = local.net.iot_lan_ip, mac = local.macs.iot.lan }
    "squid" = { vmid = local.net.vmids.squid, node = local.net.guest_nodes["squid"], cores = 1, memory = 512, swap = 256, disk = 8, ip = local.net.squid_ip, mac = local.macs.squid.lan }
  }

  # virtiofs exports of pve-3 (ADR 0053): mapping name = tag, the same names as storage_virtiofs_tags in storage.yml
  virtiofs_dirs = {
    (local.storage.storage_virtiofs_tags.pool) = "${local.storage.storage_pool_host}/${local.storage.storage_data_dir}"
    (local.storage.storage_virtiofs_tags.bay)  = local.storage.storage_bay_data_host
  }
  # per vm: the mappings it mounts. only pod-3 for now
  vm_virtiofs = {
    "pod-3" = [local.storage.storage_virtiofs_tags.pool, local.storage.storage_virtiofs_tags.bay]
  }
  # the node the mappings are for. the exports only exist on the one that holds the disks
  virtiofs_node = local.net.guest_nodes["pod-3"]

  # bay datasets the storage CT binds one by one: a bind mount doesn't carry the datasets mounted below it
  bay_samba_shares = [for s in local.storage.samba_shares : s.name if try(s.disk, "") == "bay"]

  vm_nodes = toset([for v in local.vms : v.node])

  # guest disk datastore per node: the zfs pool where the node has one (vm_zfs_nodes), else var.vm_datastore (lvm-thin)
  datastore = {
    for n in toset(concat([for v in local.vms : v.node], [for v in local.lxcs : v.node])) :
    n => contains(local.storage.vm_zfs_nodes, n) ? local.storage.vm_zfs_storage_id : var.vm_datastore
  }
}
