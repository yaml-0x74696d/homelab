variable "pve_endpoint" {
  type        = string
  default     = ""
  description = "Proxmox API endpoint; empty = pve-1 from ansible/group_vars"
}

variable "pve_username" {
  type        = string
  default     = "root@pam"
  description = "Proxmox API user; root@pam required for lxc bind mounts"
}

variable "pve_api_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "root@pam API token 'root@pam!id=uuid' — 2fa-exempt, primary auth. create: pveum user token add root@pam terraform --privsep 0"
}

variable "pve_password" {
  type        = string
  sensitive   = true
  default     = ""
  description = "root@pam password, keep blank: 2fa blocks it. root-only calls (lxc bind mounts, hookscript) use a root@pam ticket, adr 0057"
}

variable "vm_password" {
  type        = string
  sensitive   = true
  description = "cloud-init password for the admin user (VMs) / root (LXC); match the ansible sudo_pass"
}

variable "vm_datastore" {
  type        = string
  default     = "local-lvm"
  description = "datastore for vm/ct disks and cloud-init drives on nodes without a zfs pool (the others use vm_zfs_storage_id from storage.yml)"
}

variable "image_datastore" {
  type        = string
  default     = "local"
  description = "datastore holding the downloaded cloud image (per node)"
}

variable "debian_image_url" {
  type        = string
  default     = "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2"
  description = "debian cloud image (qcow2)"
}

# check: the file name and the sha256 are not verified, take both from https://dl.rockylinux.org/pub/rocky/9/images/x86_64/ (CHECKSUM file next to the image)
variable "rocky9_image_url" {
  type        = string
  default     = "https://dl.rockylinux.org/pub/rocky/9/images/x86_64/Rocky-9-GenericCloud-Base-9.7-20251123.0.x86_64.qcow2"
  description = "rocky linux 9 generic cloud image (qcow2), versioned url so the checksum stays valid. downloaded to pve-2 only"
}

variable "rocky9_image_sha256" {
  type        = string
  description = "sha256 of rocky9_image_url, from the CHECKSUM file next to it. no default: bump url and checksum together"

  validation {
    condition     = can(regex("^[0-9a-f]{64}$", var.rocky9_image_sha256))
    error_message = "rocky9_image_sha256 must be 64 lowercase hex characters."
  }
}

# check: the file name and the sha256 are not verified, take both from https://dl.rockylinux.org/pub/rocky/10/images/x86_64/ (the .CHECKSUM file next to the image)
variable "rocky10_image_url" {
  type        = string
  default     = "https://dl.rockylinux.org/pub/rocky/10/images/x86_64/Rocky-10-GenericCloud-Base-10.1-20251117.0.x86_64.qcow2"
  description = "rocky linux 10 generic cloud image (qcow2) for the vms with image = \"rocky\", versioned url so the checksum stays valid. downloaded to pod-3's node only"
}

variable "rocky10_image_sha256" {
  type        = string
  description = "sha256 of rocky10_image_url, from the .CHECKSUM file next to it. no default: bump url and checksum together"

  validation {
    condition     = can(regex("^[0-9a-f]{64}$", var.rocky10_image_sha256))
    error_message = "rocky10_image_sha256 must be 64 lowercase hex characters."
  }
}

variable "lxc_template" {
  type        = string
  default     = "local:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst"
  description = "OS template for the LXCs, on every node that runs one (pveam download local ...)"
}

variable "haos_image" {
  type        = string
  default     = "local:import/haos.qcow2"
  description = "home assistant os disk image on pve-3, unpacked by hand (upstream ships .qcow2.xz, pve can't unpack xz), see README"
}

variable "netbird_token" {
  type        = string
  sensitive   = true
  default     = ""
  description = "PAT of the NetBird service user 'tofu'; empty only works for plans that don't touch netbird"
}

variable "netbird_min_client_version" {
  type        = string
  default     = "0.82.0"
  description = "oldest NetBird client a household device may connect with (posture check); the deployed server's minor"
}

variable "netbird_setup_key_expiry_seconds" {
  type        = number
  default     = 86400 # 1 day, a new device gets a fresh key by a targeted apply
  description = "lifetime of the one-off setup keys, one per peer group"
}
