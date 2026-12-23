# agent-compute-01 (work package #595; docs/guides/agent-compute.md): the headless Ubuntu Server VM on pve-compute
# that replaces the desktop VM mgmt-control-01 as the place where development and deployment are orchestrated. The
# operator reaches it from the Mac over SSH (Claude Code, Zed remote development); no desktop, no RDP, no GPU.
# Configured by ansible/playbooks/configure-agent-compute.yml. Applied only from the operator workstation (ADR-008)
# through the approval-gated agent-compute-* Make targets. The VM holds state that exists nowhere else once the
# migration is done (repositories with their .local/, the OpenTofu states of the workstation roots, the sessions'
# history): it is on headless-vm, whose prevent_destroy keeps a plan from removing it.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  description    = "Orchestration VM (homelab-iac terraform/stacks/agent-compute, #595): the lead's and the workers' sessions, the repositories and the workstation roots' state. Headless; SSH by key only. Back it up before any change."
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
}

# This root's own copy of the cloud image: two roots never own the same file on a node. Ubuntu publishes the image as
# .img (qcow2 inside); Proxmox's import content accepts only .qcow2, .raw, .vmdk names, hence the file name.
resource "proxmox_download_file" "ubuntu" {
  node_name          = var.node
  datastore_id       = var.image_datastore
  content_type       = "import"
  url                = var.image.url
  file_name          = "agent-compute-${regex("release-([0-9]{8})", var.image.url)[0]}-${trimsuffix(basename(var.image.url), ".img")}.qcow2"
  checksum           = var.image.sha256
  checksum_algorithm = "sha256"
  overwrite          = false
}

# doku-tofu-modules since v1.4.0, pinned by commit (a tag can move), as the other VM roots. headless-vm: prevent_destroy.
# The module's memory block sets only `dedicated` (no balloon device): the investigation of #583 measured every VM
# holding its whole allocation anyway, and pve-compute's memory is checked by the plan target's preflight.
module "agent_compute" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0

  profile = {
    node           = var.node
    vm_id          = var.vm_id
    name           = var.name
    disk_datastore = var.disk_datastore
    bridge         = var.bridge
    ipv4           = var.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = var.cores
    memory         = var.memory_mib
    disk_gb        = var.disk_gb
  }
  image_id       = proxmox_download_file.ubuntu.id
  ssh_public_key = local.ssh_public_key
  username       = var.admin_username
  tags           = ["agent-compute"]
  description    = local.description
  started        = true
  on_boot        = true
  agent_timeout  = "2m"
  # Clones, caches and integration worktrees come and go: TRIM gives the space back to the thin pool.
  disk_discard  = "on"
  disk_ssd      = true
  disk_iothread = true
  # nftables on the VM is the firewall, as on the other headless VMs.
  network_firewall = false
  # The cloud image's kernel writes its console to ttyS0.
  serial_device = true
}
