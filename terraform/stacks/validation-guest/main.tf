# The merge gate's validation guest (TASK-118, option (d) of
# docs/investigations/remote-validation-capacity-for-merge-candidates-and-its-trus.md): one headless Debian VM on
# pve-compute on which the lead runs the gate's steps units over SSH, with the same unit model as on the workstation.
# It holds no credential: no Forgejo runner, no registration, no token, no secret, no checkout of its own. Applied only
# from the operator workstation (ADR-008) through the approval-gated validation-guest-* Make targets; configured by
# ansible/playbooks/configure-validation-guest.yml. Rebuildable from Git: nothing on it outlives a run but the
# root-owned tools the role installs.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  description    = "Merge-gate validation guest (homelab-iac terraform/stacks/validation-guest, TASK-118): the lead runs the gate's steps units here over SSH. Holds no credential, no Forgejo runner, no token. Rebuildable from Git."
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
}

# doku-tofu-modules since v1.3.0, pinned by commit because a tag can move (audit A1-06), as deploy-runner. The module sets
# prevent_destroy: removing the guest is the procedure of docs/guides/validation-guest.md, never a side effect of a
# plan. Its memory block sets only `dedicated`; the provider's `floating` stays 0, which disables the balloon device
# (no ballooning: the gate's memory is the guest's memory). The plan must show memory.floating = 0.
module "guest" {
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
  image_id       = var.image_id
  ssh_public_key = local.ssh_public_key
  tags           = ["validation-guest"]
  description    = local.description
  started        = true
  on_boot        = true
  # Run directories, the controller environment and provider unpacks come and go per run: TRIM gives the space back
  # to the thin pool.
  disk_discard = "on"
  disk_ssd     = true
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}
