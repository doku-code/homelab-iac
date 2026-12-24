# CI runner (TASK-033): the Forgejo Actions runner that validates every repository. It runs code from any
# branch, so it never holds infrastructure credentials (ADR-008); deployments stay on deploy-runner-01 (ADR-014).
# The VM is rebuildable: its configuration is in Git, its registrations in the secret store, its caches are caches.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

resource "proxmox_download_file" "debian" {
  node_name    = var.profile.node
  datastore_id = var.image_datastore
  content_type = "import"
  url          = var.image.url
  # Own copy: a file on a node has one owner (the deploy-runner root has its copy on the same node).
  file_name          = "ci-runner-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules since v1.3.0 (WP #350, the pilot of the module adoption). headless-vm-disposable: like before, no
# prevent_destroy (the runner is rebuildable). Every input below renders what the former inline resource set, so the
# plan shows only the move: disk_iothread, agent_timeout, the CPU type (module default x86-64-v2-AES) and the NIC
# firewall (module default true) included.
module "runner" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0

  profile = {
    node           = var.profile.node
    vm_id          = var.profile.vm_id
    name           = var.profile.name
    disk_datastore = var.disk_datastore
    bridge         = var.bridge
    ipv4           = var.profile.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = var.profile.cores
    memory         = var.profile.memory
    disk_gb        = var.profile.os_disk_gb
  }
  image_id       = proxmox_download_file.debian.id
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  username       = var.admin_username
  tags           = ["ci-runner"]
  description    = "Forgejo Actions validation runner (homelab-iac terraform/stacks/ci-runner, TASK-033). Holds no infrastructure credentials. Rebuildable from Git."
  started        = true
  on_boot        = true
  agent_timeout  = "2m"
  disk_discard   = "on"
  disk_ssd       = true
  disk_iothread  = true
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

moved {
  from = proxmox_virtual_environment_vm.runner
  to   = module.runner.proxmox_virtual_environment_vm.this
}
