# Home Assistant OS (TASK-040): the home automation hub, one VM on pve-core. Outside k3s on purpose: lights
# and Apple Home must keep working while the application platform is under maintenance, so nothing here needs
# the cluster, the shared PostgreSQL, Argo CD or the secret store at run time.
#
# Home Assistant OS is an appliance, not a cloud image: no cloud-init, no SSH user. The disk comes from the
# official KVM image, which `make home-assistant-image` puts on the shared media storage (downloaded, checked
# against the release's SHA256, unpacked: Proxmox cannot unpack .xz itself). The address is set once inside the guest by
# `make home-assistant-network`. The system then updates itself through its own mechanisms: the image version
# only matters on the day the VM is created.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# The image's storage must be usable on the VM's node when the VM is created (TASK-067): no fallback to node-local
# storage. The check reads the node's storage list (Datastore.Audit on /storage/media). The image matters only for the
# creation: once the VM exists (its disks are on the node's own pool), a plan goes ahead whatever the state of media, so a change
# to the running hub can be planned during a NAS outage.
module "media" {
  source        = "../../modules/media-datastore"
  node_name     = var.profile.node
  datastore_id  = var.media_datastore
  content_types = ["import"]
  observed      = var.media_observed
}

# Whether the VM already exists on its node (VM.Audit, which the management token holds on /vms). A token that cannot
# see it gets an empty list: the plan is then treated as a creation and needs media (the safe direction).
data "proxmox_virtual_environment_vms" "existing" {
  node_name = var.profile.node
}

locals {
  vm_exists = anytrue([for vm in coalesce(data.proxmox_virtual_environment_vms.existing.vms, []) : vm.vm_id == var.profile.vm_id])
}

resource "proxmox_virtual_environment_vm" "home_assistant" {
  node_name           = var.profile.node
  vm_id               = var.profile.vm_id
  name                = var.profile.name
  description         = "Home Assistant OS, home automation (homelab-iac terraform/stacks/home-assistant, TASK-040). Holds its own data: restore from a backup, never rebuild."
  tags                = ["terraform", "home-assistant"]
  started             = true
  on_boot             = true
  protection          = true
  reboot_after_update = false
  bios                = "ovmf"
  machine             = "q35"
  scsi_hardware       = "virtio-scsi-single"
  boot_order          = ["scsi0"]
  tablet_device       = false
  agent {
    enabled = true
    timeout = "5m"
  }
  cpu {
    cores = var.profile.cores
    type  = "x86-64-v2-AES"
  }
  # No ballooning: the whole amount belongs to the VM.
  memory {
    dedicated = var.profile.memory
    floating  = 0
  }
  # UEFI variables. Secure Boot stays off (no enrolled keys): Home Assistant OS is not signed for it.
  efi_disk {
    datastore_id      = var.disk_datastore
    type              = "4m"
    pre_enrolled_keys = false
  }
  # System and data disk from the official image; Home Assistant OS grows its data partition at first boot.
  disk {
    datastore_id = var.disk_datastore
    interface    = "scsi0"
    import_from  = "${module.media.id}:import/haos_ova-${var.haos_version}.qcow2"
    size         = var.profile.disk_gb
    discard      = "on"
    ssd          = true
    iothread     = true
  }
  # Bridged on the LAN with no filter in between: HomeKit, Matter and WLED find each other with multicast
  # (mDNS, IPv6 link-local), which has to reach the VM untouched.
  network_device {
    bridge   = var.bridge
    model    = "virtio"
    firewall = false
  }
  operating_system {
    type = "l26"
  }
  lifecycle {
    # The VM holds the home's configuration and history. The image is only read at creation: a newer
    # haos_version must never replace a running system (it updates itself).
    prevent_destroy = true
    ignore_changes  = [started, disk[0].import_from]
    precondition {
      condition     = local.vm_exists || module.media.available
      error_message = "Creating the VM needs its image: ${module.media.message}"
    }
  }
}
