# infra-identity-01 (ADR-020, TASK-045): the VM of single sign-on, Authentik under Docker Compose
# (ansible/roles/authentik), outside k3s so that people can sign in while the cluster is repaired. The VM holds
# no data: Authentik's database is on the shared PostgreSQL (ADR-015), its keys come from the environment at
# configuration time, its applications from the blueprints in Git (ADR-017).
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# This root's own copy of the cloud image: two roots never own the same file on a node.
resource "proxmox_download_file" "debian" {
  node_name          = var.vm.node
  datastore_id       = var.image_datastore
  content_type       = "import"
  url                = var.image.url
  file_name          = "identity-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules since v1.3.0 (WP #353). headless-vm: the VM holds the identity provider, so it gains the module's
# prevent_destroy with this move (the lead's review of WP #353). Every input below renders what the former inline
# resource set (the NIC firewall stays off), so the plan shows only the move.
module "identity" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0

  profile = {
    node           = var.vm.node
    vm_id          = var.vm.vm_id
    name           = var.vm.name
    disk_datastore = var.disk_datastore
    bridge         = var.bridge
    ipv4           = var.vm.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = var.vm.cores
    memory         = var.vm.memory
    disk_gb        = var.vm.os_disk_gb
  }
  image_id         = proxmox_download_file.debian.id
  ssh_public_key   = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  username         = var.admin_username
  tags             = ["identity"]
  description      = "Authentik, single sign-on (homelab-iac terraform/stacks/authentik, ADR-020). Rebuildable from Git; its database is on the shared PostgreSQL."
  started          = true
  on_boot          = true
  agent_timeout    = "2m"
  disk_discard     = "on"
  disk_ssd         = true
  disk_iothread    = true
  network_firewall = false # no Proxmox firewall bridge in the path: nftables on the VM is the firewall
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

moved {
  from = proxmox_virtual_environment_vm.identity
  to   = module.identity.proxmox_virtual_environment_vm.this
}
