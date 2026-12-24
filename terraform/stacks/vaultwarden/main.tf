# mgmt-vault-01 (ADR-020, TASK-044): the password manager's container, Vaultwarden outside k3s. The vault is
# in the shared PostgreSQL (ADR-015); the container's disk holds only the signing key of the sessions and the
# attachments.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# This root's own copy of the template: two roots never own the same file on a node.
resource "proxmox_download_file" "template" {
  node_name          = var.container.node
  datastore_id       = var.image_datastore
  content_type       = "vztmpl"
  url                = var.template.url
  file_name          = "vault-${basename(var.template.url)}"
  checksum           = var.template.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules since v1.3.0 (WP #354). lxc-container, the strict variant: like before, it ignores only started and the
# template, so a plan still shows a mount point or device added on the host; no prevent_destroy, as before. Every
# input below renders what the former inline resource set, so the plan shows only the move.
module "vault" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/lxc-container?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0

  profile = {
    node           = var.container.node
    vm_id          = var.container.vm_id
    name           = var.container.name
    disk_datastore = var.disk_datastore
    bridge         = var.bridge
    ipv4           = var.container.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = var.container.cores
    memory         = var.container.memory
    swap           = var.container.swap
    disk_gb        = var.container.disk_gb
  }
  template_file_id = proxmox_download_file.template.id
  ssh_public_key   = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  tags             = ["vault"]
  description      = "${var.container.name}: Vaultwarden, the password manager (homelab-iac terraform/stacks/vaultwarden, ADR-020). The vault is in the shared PostgreSQL; signing key and attachments on its disk."
  started          = true
  on_boot          = true
  nesting          = true # systemd and a container runtime in an unprivileged Debian 13 container need nesting.
  # No Proxmox firewall bridge in the path (performance audit of 2026-12-01): the container's nftables rules are the
  # firewall.
  network_firewall = false
  os_type          = "debian"
}

moved {
  from = proxmox_virtual_environment_container.vault
  to   = module.vault.proxmox_virtual_environment_container.this
}
