# Shared storage VM (M006, ADR-012): user data of k3s applications lives here, outside the k3s cluster, on
# an NVMe thin pool (lab-vms on pve-compute since 2026-11-24; built on pve-core), exported over NFS to the k3s nodes only. Single failure domain (one host, one
# disk) until dedicated NAS storage or Ceph exists. The data disk is protected: prevent_destroy.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

resource "proxmox_download_file" "debian" {
  node_name    = var.profile.node
  datastore_id = var.image_datastore
  content_type = "import"
  url          = var.image.url
  # Own copy: the same image on the node may belong to another root; two states must not own one file.
  file_name          = "storage-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules (WP #353; the release is the comment on the source line). headless-vm: the module keeps prevent_destroy (the data disk holds user data).
# Every input below renders what the former inline resource set, so the plan shows only the move.
module "storage" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=3c6e3e7f05fc9869c393398744fb554b0348ca38" # v1.4.0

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
  tags           = ["storage"]
  description    = "Shared NFS storage for k3s user data (homelab-iac terraform/stacks/storage, M006). Holds data: never recreate."
  started        = true
  on_boot        = true
  agent_timeout  = "2m"
  # AVX2/BMI/FMA for checksums and crypto; every host that may run this VM has x86-64-v3 (not pve-infra).
  cpu_type      = "x86-64-v3"
  disk_discard  = "on"
  disk_ssd      = true
  disk_iothread = true
  # Data disk (thin, raw, on the OS disk's datastore): grows by raising data_disk_gb; Ansible grows the filesystem.
  data_disks = [{
    interface = "scsi1"
    size      = var.profile.data_disk_gb
    discard   = "on"
    ssd       = true
    iothread  = true
  }]
  # The Proxmox firewall is off cluster-wide: true only adds a bridge and a veth pair. One queue per core.
  network_firewall = false
  network_queues   = var.profile.cores
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

moved {
  from = proxmox_virtual_environment_vm.storage
  to   = module.storage.proxmox_virtual_environment_vm.this
}
