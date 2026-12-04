# One disposable Debian 13 VM on pve-lab, through the released module (no prevent_destroy). Endpoint and token
# come from the environment (PROXMOX_VE_ENDPOINT, PROXMOX_VE_API_TOKEN), set by the orchestrator: no provider
# variables, no credentials in this root.
provider "proxmox" {
  insecure = false
}

locals {
  # The lease address with or without /24 becomes host/24.
  address = "${split("/", var.address)[0]}/24"
  sizes = {
    small  = { cores = 1, memory = 1024, disk_gb = 8 }
    medium = { cores = 2, memory = 2048, disk_gb = 16 }
  }
  # What the orchestrator's guards look for: the lease id in the VM description. doku-tofu-modules v1.0.0 has no
  # description input, so this is not passed to the module yet (see README, "Known gap"); pass it as
  # `description = local.description` once a module release accepts it.
  description = "Disposable VM, lease ${var.lease_id}. Managed by scripts/disposable-vm.py (homelab-iac terraform/stacks/disposable-vm); removed with make disposable-vm-down."
}

module "vm" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=v1.0.0"

  profile = {
    node           = var.node
    vm_id          = var.vmid
    name           = var.name
    disk_datastore = "local-lvm"
    bridge         = "vmbr0"
    ipv4           = local.address
    gateway        = "192.168.0.1"
    dns_servers    = ["192.168.0.70", "192.168.0.71", "9.9.9.9"]
    cores          = local.sizes[var.size].cores
    memory         = local.sizes[var.size].memory
    disk_gb        = local.sizes[var.size].disk_gb
  }
  image_id       = var.image_id
  ssh_public_key = var.ssh_public_key
  tags           = ["disposable"]
  started        = true
  on_boot        = false
}
