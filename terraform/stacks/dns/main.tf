# DNS VM (TASK-022): AdGuard Home for the LAN, rebuilt from code. Outside k3s on purpose: the k3s nodes resolve
# through it (image pulls), so it must start without the cluster, and it needs port 53 on a fixed address.
# The VM is rebuildable (its configuration is in Git, its query log is not kept): no prevent_destroy.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# One or two VMs: the primary, and a standby on another host that takes the LAN's DNS address over when the
# primary or its host is away (keepalived, role adguard_home).
locals {
  instances = merge({ (var.profile.name) = var.profile }, var.standby == null ? {} : { (var.standby.name) = var.standby })
}

moved {
  from = proxmox_download_file.debian
  to   = proxmox_download_file.debian["pve-core"]
}

moved {
  from = proxmox_virtual_environment_vm.dns
  to   = proxmox_virtual_environment_vm.dns["dns-01"]
}

resource "proxmox_download_file" "debian" {
  for_each     = toset([for instance in values(local.instances) : instance.node])
  node_name    = each.value
  datastore_id = var.image_datastore
  content_type = "import"
  url          = var.image.url
  # Own copy: a file on a node has one owner (the postgresql root has its copy on the same node).
  file_name          = "dns-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules (WP #353; the release is the comment on the source line). headless-vm-disposable: like before, no prevent_destroy (the VMs are rebuildable).
# Every input below renders what the former inline resource set, so the plan shows only the moves.
module "dns" {
  source   = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
  for_each = local.instances

  profile = {
    node           = each.value.node
    vm_id          = each.value.vm_id
    name           = each.key
    disk_datastore = coalesce(each.value.disk_datastore, var.disk_datastore)
    bridge         = var.bridge
    ipv4           = each.value.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = each.value.cores
    memory         = each.value.memory
    disk_gb        = each.value.os_disk_gb
  }
  image_id       = proxmox_download_file.debian[each.value.node].id
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  username       = var.admin_username
  tags           = ["dns"]
  description    = "AdGuard Home, LAN DNS (homelab-iac terraform/stacks/dns, TASK-022). Rebuildable from Git."
  started        = true
  on_boot        = true
  agent_timeout  = "2m"
  disk_discard   = "on"
  disk_ssd       = true
  disk_iothread  = true
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

# One block per instance (moved cannot iterate): the primary and the standby of terraform.tfvars. A block whose
# address is not in the state is ignored. These chain onto the moves above.
moved {
  from = proxmox_virtual_environment_vm.dns["dns-01"]
  to   = module.dns["dns-01"].proxmox_virtual_environment_vm.this
}

moved {
  from = proxmox_virtual_environment_vm.dns["dns-02"]
  to   = module.dns["dns-02"].proxmox_virtual_environment_vm.this
}
