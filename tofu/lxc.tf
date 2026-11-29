resource "proxmox_virtual_environment_container" "storage" {
  node_name     = local.lxcs.storage.node
  vm_id         = local.lxcs.storage.vmid
  unprivileged  = true
  start_on_boot = true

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

  # the shares folder of the pool disk and the bay shares (roles/pool); both must exist before this mounts.
  # not the pool disk root: datastore 1 lives next to the shares and stays out of the CT
  mount_point {
    volume = "${local.storage.storage_pool_host}/${local.storage.storage_shares_dir}"
    path   = local.storage.storage_root
  }

  mount_point {
    volume = local.storage.storage_bay_host
    path   = local.storage.storage_bay_root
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
  # add the volume by hand first: pct set 301 -mp0 <vm_datastore>:16,mp=/var/lib/loki,backup=0, restart the ct,
  # and apply only when tofu plan shows no replacement of the log ct (deploy-loki.yml has the steps)
  mount_point {
    volume = var.vm_datastore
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

# egress proxy (ADR 0048), the guests' only way out once locked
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
