# debian cloud image, one copy per node (local is not shared)
resource "proxmox_download_file" "debian" {
  for_each     = local.vm_nodes
  content_type = "import"
  datastore_id = var.image_datastore
  node_name    = each.value
  url          = var.debian_image_url
  file_name    = basename(var.debian_image_url)
  overwrite    = false

  # pve doesn't keep the source url, so an imported file has none. the url only counts at the download
  lifecycle {
    ignore_changes = [url]
  }
}

# rocky 10 cloud image, on pod-3's node only
resource "proxmox_download_file" "rocky10" {
  content_type       = "import"
  datastore_id       = var.image_datastore
  node_name          = local.net.guest_nodes["pod-3"]
  url                = var.rocky10_image_url
  file_name          = basename(var.rocky10_image_url)
  checksum           = var.rocky10_image_sha256
  checksum_algorithm = "sha256"
  overwrite          = false

  # pve doesn't keep the source url, so an imported file has none. the url only counts at the download
  lifecycle {
    ignore_changes = [url]
  }
}

# directory mappings for virtiofs, one per export. the dirs and virtiofsd are made by roles/pve_virtiofs
resource "proxmox_hardware_mapping_dir" "virtiofs" {
  for_each = local.virtiofs_dirs

  name    = each.key
  comment = "virtiofs export for pod-3"
  map = [
    {
      node = local.virtiofs_node
      path = each.value
    },
  ]
}

resource "proxmox_virtual_environment_vm" "pod" {
  for_each = local.pod_vms

  name      = each.key
  node_name = each.value.node
  vm_id     = each.value.vmid
  on_boot   = try(each.value.on_boot, true)
  started   = true

  # changes that need a restart stay pending until a planned reboot, tofu never reboots on its own
  reboot_after_update = false

  # stateful: app data and dbs live on the vm disk, never let tofu recreate these
  lifecycle {
    prevent_destroy = true
    # the image only counts when the disk is created (and imported vms have none).
    # started: power is done by hand (the sandbox is off between trials), a plan never starts or stops a vm
    # user_account: keys only count at creation, push-keys.yml keeps them after (a new key would rewrite the cloud-init drive)
    ignore_changes = [disk[0].import_from, started, initialization[0].user_account]
  }

  # agent package comes from vm_base
  agent { enabled = true }

  # serial0 socket: `qm terminal <vmid>` from the pve host when ssh/network is down
  serial_device { device = "socket" }

  cpu {
    cores = each.value.cores
    type  = "host"
  }

  memory {
    dedicated = each.value.memory
    floating  = each.value.balloon # < dedicated enables autoballooning
  }

  operating_system {
    type = "l26"
  }

  scsi_hardware = "virtio-scsi-single"

  disk {
    datastore_id = local.datastore[each.value.node]
    import_from  = each.value.image == "rocky" ? proxmox_download_file.rocky10.id : proxmox_download_file.debian[each.value.node].id
    interface    = "scsi0"
    size         = each.value.disk
    iothread     = true
    discard      = "on" # guest trims return freed blocks to the pool
    ssd          = true # non-rotational hint so trim actually fires
  }

  initialization {
    datastore_id = local.datastore[each.value.node]
    ip_config {
      ipv4 {
        address = "${each.value.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.gateway_ip]
    }
    user_account {
      username = local.priv.admin_user
      password = var.vm_password
      keys     = local.ssh_keys
    }
  }

  network_device {
    bridge      = local.net.lan_bridge
    mac_address = each.value.mac0
    firewall    = true
  }

  # pve-3's data and archive exports, only on the vms listed in locals.vm_virtiofs. a virtiofs device needs
  # a stop/start of the vm (reboot_after_update = false keeps it pending), no live migration or snapshots with it.
  # cache auto: ~1 s for metadata, host-side writes show up soon. expose_xattr: user.oc.* of opencloud must survive,
  # expose_acl and direct_io stay off
  dynamic "virtiofs" {
    for_each = lookup(local.vm_virtiofs, each.key, [])
    content {
      mapping      = proxmox_hardware_mapping_dir.virtiofs[virtiofs.value].name
      cache        = "auto"
      expose_xattr = true
      expose_acl   = false
      direct_io    = false
    }
  }
}

# rocky 9 cloud image, pve-2 only: the netbird vm is the one guest on it
resource "proxmox_download_file" "rocky9" {
  content_type       = "import"
  datastore_id       = var.image_datastore
  node_name          = local.net.guest_nodes["netbird"]
  url                = var.rocky9_image_url
  file_name          = basename(var.rocky9_image_url)
  checksum           = var.rocky9_image_sha256
  checksum_algorithm = "sha256"
  overwrite          = false

  # pve doesn't keep the source url, so an imported file has none. the url only counts at the download
  lifecycle {
    ignore_changes = [url]
  }
}

# netbird control plane: the wan-facing vm on rocky linux 9 (ADR 0051). cloud-init like the pod vms,
# vm-preparation.yml + deploy-netbird.yml configure it
resource "proxmox_virtual_environment_vm" "netbird" {
  name      = "netbird"
  node_name = local.vms.netbird.node
  vm_id     = local.vms.netbird.vmid
  on_boot   = true
  started   = true

  # changes that need a restart stay pending until a planned reboot, tofu never reboots on its own
  reboot_after_update = false

  # stateful: the netbird store (sqlite) lives on this disk
  lifecycle {
    prevent_destroy = true
    # the image only counts when the disk is created
    ignore_changes = [disk[0].import_from, initialization[0].user_account] # keys: like pod
  }

  # agent package comes from vm_base
  agent { enabled = true }

  # serial0 socket: `qm terminal <vmid>` from the pve host when ssh/network is down
  serial_device { device = "socket" }

  cpu {
    cores = local.vms.netbird.cores
    type  = "host"
  }

  memory {
    dedicated = local.vms.netbird.memory
    floating  = local.vms.netbird.balloon
  }

  operating_system {
    type = "l26"
  }

  scsi_hardware = "virtio-scsi-single"

  disk {
    datastore_id = local.datastore[local.vms.netbird.node]
    import_from  = proxmox_download_file.rocky9.id
    interface    = "scsi0"
    size         = local.vms.netbird.disk
    iothread     = true
    discard      = "on"
    ssd          = true
  }

  initialization {
    datastore_id = local.datastore[local.vms.netbird.node]
    ip_config {
      ipv4 {
        address = "${local.vms.netbird.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      # lan dns first: the server reaches auth.<domain> (the idp connector) on edge, gateway as fallback
      servers = [local.net.dns_ip, local.net.gateway_ip]
    }
    user_account {
      username = local.priv.admin_user
      password = var.vm_password
      keys     = local.ssh_keys
    }
  }

  network_device {
    bridge      = local.net.lan_bridge
    mac_address = local.vms.netbird.mac0
    firewall    = true
  }
}

# edge: traefik + adguard home on nixos. same bootstrap as netbird: debian shell first,
# nixos-anywhere then installs the flake in ../nixos (nixosConfigurations.edge).
resource "proxmox_virtual_environment_vm" "edge" {
  name      = "edge"
  node_name = local.vms.edge.node
  vm_id     = local.vms.edge.vmid
  on_boot   = true
  started   = true

  # changes that need a restart stay pending until a planned reboot, tofu never reboots on its own
  reboot_after_update = false

  # little state (certs, query log), but a recreate takes lan dns and every route down
  lifecycle {
    prevent_destroy = true
    # image and cloud-init only count for the debian bootstrap, nixos owns disk and network after that
    ignore_changes = [disk[0].import_from, initialization]
  }

  # nixos/base enables the agent
  agent { enabled = true }

  # serial0 socket: `qm terminal <vmid>` from the pve host when ssh/network is down
  serial_device { device = "socket" }

  cpu {
    cores = local.vms.edge.cores
    type  = "host"
  }

  memory {
    dedicated = local.vms.edge.memory
    floating  = local.vms.edge.balloon
  }

  operating_system {
    type = "l26"
  }

  scsi_hardware = "virtio-scsi-single"

  disk {
    datastore_id = local.datastore[local.vms.edge.node]
    import_from  = proxmox_download_file.debian[local.vms.edge.node].id
    interface    = "scsi0"
    size         = local.vms.edge.disk
    iothread     = true
    discard      = "on"
    ssd          = true
  }

  # bootstrap only, nixos sets the static ip itself (see nixos/edge/configuration.nix)
  initialization {
    datastore_id = local.datastore[local.vms.edge.node]
    ip_config {
      ipv4 {
        address = "${local.vms.edge.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.dns_ip, local.net.gateway_ip]
    }
    user_account {
      username = local.priv.admin_user
      password = var.vm_password
      keys     = local.ssh_keys
    }
  }

  network_device {
    bridge      = local.net.lan_bridge
    mac_address = local.vms.edge.mac0
    firewall    = true
  }
}

# build: the work box (ADR 0061) on nixos, same bootstrap as edge: debian shell first, nixos-anywhere
# then installs nixosConfigurations.build. no backup: the clone is on github, the vars and tofu files
# on the other controllers, the kit's state in the admin's synced lab folder
resource "proxmox_virtual_environment_vm" "build" {
  name      = "build"
  node_name = local.vms.build.node
  vm_id     = local.vms.build.vmid
  on_boot   = true
  started   = true

  # changes that need a restart stay pending until a planned reboot, tofu never reboots on its own
  reboot_after_update = false

  lifecycle {
    # image and cloud-init only count for the debian bootstrap, nixos owns disk and network after that
    ignore_changes = [disk[0].import_from, initialization]
  }

  # nixos/base enables the agent
  agent { enabled = true }

  # serial0 socket: `qm terminal <vmid>` from the pve host when ssh/network is down
  serial_device { device = "socket" }

  cpu {
    cores = local.vms.build.cores
    type  = "host"
  }

  memory {
    dedicated = local.vms.build.memory
    floating  = local.vms.build.balloon
  }

  operating_system {
    type = "l26"
  }

  scsi_hardware = "virtio-scsi-single"

  disk {
    datastore_id = local.datastore[local.vms.build.node]
    import_from  = proxmox_download_file.debian[local.vms.build.node].id
    interface    = "scsi0"
    size         = local.vms.build.disk
    iothread     = true
    discard      = "on"
    ssd          = true
  }

  # bootstrap only, nixos sets the static ip itself (see nixos/build/configuration.nix)
  initialization {
    datastore_id = local.datastore[local.vms.build.node]
    ip_config {
      ipv4 {
        address = "${local.vms.build.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.dns_ip, local.net.gateway_ip]
    }
    user_account {
      username = local.priv.admin_user
      password = var.vm_password
      keys     = local.ssh_keys
    }
  }

  # firewall bit on: roles/pve_firewall filters it (build.fw)
  network_device {
    bridge   = local.net.lan_bridge
    model    = "virtio"
    firewall = true
  }
}

# home assistant os: an appliance, ha's own updates and config inside, no cloud-init, no ansible
resource "proxmox_virtual_environment_vm" "haos" {
  name      = "haos"
  node_name = local.vms.haos.node
  vm_id     = local.vms.haos.vmid
  on_boot   = true
  started   = true

  # changes that need a restart stay pending until a planned reboot, tofu never reboots on its own
  reboot_after_update = false

  # stateful: ha's config and history live on this disk
  lifecycle {
    prevent_destroy = true
    # the image only counts when the disk is created
    ignore_changes = [disk[0].import_from]
  }

  # haos ships the guest agent: clean shutdown, ip in the pve ui, fs freeze if a snapshot/vzdump ever runs
  agent { enabled = true }

  # serial0 socket: `qm terminal <vmid>` from the pve host when ssh/network is down
  serial_device { device = "socket" }

  # haos only boots uefi
  bios    = "ovmf"
  machine = "q35"
  efi_disk {
    datastore_id      = local.datastore[local.vms.haos.node]
    type              = "4m"
    pre_enrolled_keys = false
  }

  cpu {
    cores = local.vms.haos.cores
    type  = "host"
  }

  memory {
    dedicated = local.vms.haos.memory
    floating  = local.vms.haos.balloon
  }

  operating_system {
    type = "l26"
  }

  scsi_hardware = "virtio-scsi-single"

  disk {
    datastore_id = local.datastore[local.vms.haos.node]
    import_from  = var.haos_image
    interface    = "scsi0"
    size         = local.vms.haos.disk
    iothread     = true
    discard      = "on"
    ssd          = true
  }

  # dhcp, the router pins haos_ip to this mac
  network_device {
    bridge      = local.net.lan_bridge
    mac_address = local.vms.haos.mac0
    firewall    = true
  }
}

# docker-N -> pod-N, renamed in place
moved {
  from = proxmox_virtual_environment_vm.docker["docker-1"]
  to   = proxmox_virtual_environment_vm.pod["pod-1"]
}
moved {
  from = proxmox_virtual_environment_vm.docker["docker-2"]
  to   = proxmox_virtual_environment_vm.pod["pod-2"]
}
moved {
  from = proxmox_virtual_environment_vm.docker["docker-3"]
  to   = proxmox_virtual_environment_vm.pod["pod-3"]
}
