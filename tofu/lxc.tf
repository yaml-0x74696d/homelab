resource "proxmox_virtual_environment_container" "storage" {
  node_name     = local.lxcs.storage.node
  vm_id         = local.lxcs.storage.vmid
  unprivileged  = true
  start_on_boot = true

  # no start while the pool disk or the bay is missing (roles/pool): samba would serve the bare mountpoint folders
  hook_script_file_id = "local:snippets/${local.storage.storage_ct_hookscript}"

  cpu {
    cores = local.lxcs.storage.cores
  }

  memory {
    dedicated = local.lxcs.storage.memory
    swap      = local.lxcs.storage.swap
  }

  features {
    nesting = true
  }

  operating_system {
    type             = "debian"
    template_file_id = var.lxc_template
  }

  disk {
    datastore_id = local.datastore[local.lxcs.storage.node]
    size         = local.lxcs.storage.disk
    replicate    = false # 0.122 defaults it to true, there is no replication job on pve-3
  }

  network_interface {
    name        = "eth0"
    bridge      = local.net.lan_bridge
    mac_address = local.lxcs.storage.mac
    firewall    = true
  }

  initialization {
    hostname = "storage"
    ip_config {
      ipv4 {
        address = "${local.lxcs.storage.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.gateway_ip]
    }
    user_account {
      keys     = local.ssh_keys
      password = var.vm_password
    }
  }

  # the samba folder of the pool disk and the bay's samba datasets (roles/pool); all must exist before this mounts.
  # not the pool disk root: the data export lives next to it and stays out
  mount_point {
    volume = "${local.storage.storage_pool_host}/${local.storage.storage_shares_dir}"
    path   = local.storage.storage_root
  }

  # one bind per bay dataset (timemachine, backups): a bind mount doesn't carry the datasets mounted below it
  dynamic "mount_point" {
    for_each = local.bay_samba_shares
    content {
      volume = "${local.storage.storage_bay_host}/${mount_point.value}"
      path   = "${local.storage.storage_bay_root}/${mount_point.value}"
    }
  }

  # the data export read-only, for the pool backup (roles/pbs) only. nothing writes there from the CT
  mount_point {
    volume    = "${local.storage.storage_pool_host}/${local.storage.storage_data_dir}"
    path      = local.storage.storage_data_root
    read_only = true
  }

  # template and first user only count at creation: a new template is for new cts, existing ones update
  # through apt; the api never returns keys/password, so an imported ct would otherwise always be replaced
  lifecycle {
    ignore_changes = [operating_system[0].template_file_id, initialization[0].user_account]
  }
}

# central rsyslog (relp) + loki and alloy (ADR 0043)
resource "proxmox_virtual_environment_container" "log" {
  node_name     = local.lxcs.log.node
  vm_id         = local.lxcs.log.vmid
  unprivileged  = true
  start_on_boot = true

  cpu {
    cores = local.lxcs.log.cores
  }

  memory {
    dedicated = local.lxcs.log.memory
    swap      = local.lxcs.log.swap
  }

  # systemd 257 (debian 13) needs it for its sandboxing
  features {
    nesting = true
  }

  operating_system {
    type             = "debian"
    template_file_id = var.lxc_template
  }

  disk {
    datastore_id = local.datastore[local.lxcs.log.node]
    size         = local.lxcs.log.disk
    replicate    = false
  }

  # firewall bit on: roles/pve_firewall filters inbound (log.fw)
  network_interface {
    name        = "eth0"
    bridge      = local.net.lan_bridge
    mac_address = local.lxcs.log.mac
    firewall    = true
  }

  initialization {
    hostname = "log"
    ip_config {
      ipv4 {
        address = "${local.lxcs.log.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.gateway_ip]
    }
    user_account {
      keys     = local.ssh_keys
      password = var.vm_password
    }
  }

  # loki's data on its own volume (roles/loki checks for the mount). not backed up: it is an index of the rsyslog files.
  # a new mount_point on an existing ct is ForceNew (bpg 0.111.1): apply would replace the ct and lose the logs.
  # add the volume by hand first: pct set 301 -mp0 <the node's datastore>:16,mp=/var/lib/loki,backup=0, restart the ct,
  # and apply only when tofu plan shows no replacement of the log ct (deploy-loki.yml has the steps)
  mount_point {
    volume = local.datastore[local.lxcs.log.node]
    size   = local.lxcs.log.loki_disk
    path   = "/var/lib/loki"
    backup = false
  }

  # template and first user only count at creation: a new template is for new cts, existing ones update
  # through apt; the api never returns keys/password, so an imported ct would otherwise always be replaced
  # the logs are the audit copy (ADR 0043): a replace would lose them
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [operating_system[0].template_file_id, initialization[0].user_account]
  }
}

# iot gateway: mqtt broker + the iot wifi card (ADR 0029). lan leg for the consumers (ha, prometheus)
resource "proxmox_virtual_environment_container" "iot" {
  node_name     = local.lxcs.iot.node
  vm_id         = local.lxcs.iot.vmid
  unprivileged  = true
  start_on_boot = true

  cpu {
    cores = local.lxcs.iot.cores
  }

  memory {
    dedicated = local.lxcs.iot.memory
    swap      = local.lxcs.iot.swap
  }

  # systemd 257 (debian 13) needs it for its sandboxing
  features {
    nesting = true
  }

  operating_system {
    type             = "debian"
    template_file_id = var.lxc_template
  }

  disk {
    datastore_id = local.datastore[local.lxcs.iot.node]
    size         = local.lxcs.iot.disk
    replicate    = false
  }

  # firewall bit on: roles/pve_firewall filters the lan leg (iot.fw), ufw inside does the same.
  # the iot leg is the wifi card itself, raw lxc.net lines from deploy-iot.yml (the api can't set them)
  network_interface {
    name        = "eth0"
    bridge      = local.net.lan_bridge
    mac_address = local.lxcs.iot.mac
    firewall    = true
  }

  initialization {
    hostname = "iot"
    ip_config {
      ipv4 {
        address = "${local.lxcs.iot.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.gateway_ip]
    }
    user_account {
      keys     = local.ssh_keys
      password = var.vm_password
    }
  }

  # template and first user only count at creation: a new template is for new cts, existing ones update
  # through apt; the api never returns keys/password, so an imported ct would otherwise always be replaced
  lifecycle {
    ignore_changes = [operating_system[0].template_file_id, initialization[0].user_account]
  }
}

# egress proxy (ADR 0049), the guests' only way out once locked
resource "proxmox_virtual_environment_container" "squid" {
  node_name     = local.lxcs.squid.node
  vm_id         = local.lxcs.squid.vmid
  unprivileged  = true
  start_on_boot = true

  cpu {
    cores = local.lxcs.squid.cores
  }

  memory {
    dedicated = local.lxcs.squid.memory
    swap      = local.lxcs.squid.swap
  }

  # systemd 257 (debian 13) needs it for its sandboxing
  features {
    nesting = true
  }

  operating_system {
    type             = "debian"
    template_file_id = var.lxc_template
  }

  disk {
    datastore_id = local.datastore[local.lxcs.squid.node]
    size         = local.lxcs.squid.disk
    replicate    = false
  }

  # firewall bit on: roles/pve_firewall filters it (squid.fw)
  network_interface {
    name        = "eth0"
    bridge      = local.net.lan_bridge
    mac_address = local.lxcs.squid.mac
    firewall    = true
  }

  initialization {
    hostname = "squid"
    ip_config {
      ipv4 {
        address = "${local.lxcs.squid.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.gateway_ip]
    }
    user_account {
      keys     = local.ssh_keys
      password = var.vm_password
    }
  }

  # template and first user only count at creation: a new template is for new cts, existing ones update
  # through apt; the api never returns keys/password, so an imported ct would otherwise always be replaced
  lifecycle {
    ignore_changes = [operating_system[0].template_file_id, initialization[0].user_account]
  }
}

# work box (ADR 0061): git, pre-commit, ansible, tofu and the nix build of edge, reached from ctl-1 with ssh -A.
# no backup: the clone is on github, the vars and tofu files on the other controllers
resource "proxmox_virtual_environment_container" "build" {
  node_name     = local.lxcs.build.node
  vm_id         = local.lxcs.build.vmid
  unprivileged  = true
  start_on_boot = true

  cpu {
    cores = local.lxcs.build.cores
  }

  memory {
    dedicated = local.lxcs.build.memory
    swap      = local.lxcs.build.swap
  }

  # systemd 257 (debian 13) needs it, and nix's build sandbox (namespaces, its own /proc)
  features {
    nesting = true
  }

  operating_system {
    type             = "debian"
    template_file_id = var.lxc_template
  }

  disk {
    datastore_id = local.datastore[local.lxcs.build.node]
    size         = local.lxcs.build.disk
    replicate    = false
  }

  # firewall bit on: roles/pve_firewall filters it (build.fw). no mac: static ip, no lease to pin, pve picks one
  network_interface {
    name     = "eth0"
    bridge   = local.net.lan_bridge
    firewall = true
  }

  initialization {
    hostname = "build"
    ip_config {
      ipv4 {
        address = "${local.lxcs.build.ip}/${local.lan_prefix}"
        gateway = local.net.gateway_ip
      }
    }
    dns {
      servers = [local.net.gateway_ip]
    }
    user_account {
      keys     = local.ssh_keys
      password = var.vm_password
    }
  }

  # template and first user only count at creation: a new template is for new cts, existing ones update
  # through apt; the api never returns keys/password, so an imported ct would otherwise always be replaced.
  # the mac pve generated stays whatever it is
  lifecycle {
    ignore_changes = [operating_system[0].template_file_id, initialization[0].user_account, network_interface[0].mac_address]
  }
}
