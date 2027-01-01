# infra-provisioning-01 (#1107, the operator's decision of 2027-01-01): network boot for the physical Proxmox hosts, outside
# k3s and on pve-core (ansible/roles/provisioning): TFTP and HTTP only, never a DHCP server. The VM holds no data: the
# boot menu comes from the role, the images from TrueNAS (fast-pool/provisioning, read-only).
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
  file_name          = "provisioning-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules, pinned by commit because a tag can move. The module sets prevent_destroy.
module "provisioning" {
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
  tags             = ["provisioning"]
  description      = "Network boot for Proxmox installations: TFTP and HTTP, no DHCP (homelab-iac terraform/stacks/provisioning, #1107). Rebuildable from Git; its images are on TrueNAS."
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
