terraform {
  required_version = ">= 1.6"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.124"
    }
    # pinned exactly: 0.0.x, any bump can change behaviour
    netbird = {
      source  = "netbirdio/netbird"
      version = "= 0.0.11"
    }
  }
}

provider "proxmox" {
  endpoint = local.pve_endpoint
  insecure = true # self-signed pve certs

  # api token is exempt from 2fa, primary auth for plan/apply. null => fall back to user/pass.
  api_token = var.pve_api_token != "" ? var.pve_api_token : null

  # root@pam pw: blank for normal runs. root-only ops (lxc bind mounts, hookscript) run with a root ticket
  # instead, 2fa stays on: PROXMOX_VE_AUTH_TICKET + _CSRF_PREVENTION_TOKEN and -var 'pve_api_token=' (README step 1, ADR 0057)
  username = var.pve_username
  password = var.pve_password != "" ? var.pve_password : null

  # some operations (disk import, file uploads) need ssh to the node
  ssh {
    agent    = true
    username = "root"
  }
}

provider "netbird" {
  # the client adds /api itself. the api is lan-only (nginx), so plan/apply run from the lan
  management_url = "https://nb.${local.priv.domain}"
  token          = var.netbird_token
}
