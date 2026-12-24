# Bootstrap deployment runner (ADR-014, M003): one headless Debian VM beside mgmt-control-01. Applied only
# from the operator workstation (ADR-008) with the tofu@pve!mgmt token; the runner never applies this root.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# Dated Debian 13 generic cloud image, verified by Proxmox against the published SHA512SUMS.
resource "proxmox_download_file" "debian" {
  node_name          = var.profile.node
  datastore_id       = var.profile.image_datastore
  content_type       = "import"
  url                = var.image.url
  file_name          = basename(var.image.url)
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules since v1.3.0, pinned by commit because a tag can move (audit A1-06). The module is the former local
# terraform/modules/headless-vm plus `description` (v1.1.0) and `agent_timeout` (v1.2.0), both default null; an
# argument set to null is an omitted argument, so this root plans exactly as on the local copy (same address
# module.runner.proxmox_virtual_environment_vm.this, no moved block). TASK-109.
module "runner" {
  source         = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
  profile        = var.profile
  image_id       = proxmox_download_file.debian.id
  tags           = ["management", "deploy-runner"]
  username       = var.admin_username
  started        = true
  on_boot        = true
  disk_discard   = "on" # thin pool shared with VM 100
  disk_ssd       = true
  ssh_public_key = coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub"))
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}
