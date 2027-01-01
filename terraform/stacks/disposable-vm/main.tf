# One disposable Debian 13 VM on pve-lab, through the released module (no prevent_destroy). Endpoint and token
# come from the environment (PROXMOX_VE_ENDPOINT, PROXMOX_VE_API_TOKEN), set by the orchestrator: no provider
# variables, no credentials in this root.
provider "proxmox" {
  insecure = false
}

locals {
  # The lease address with or without /24 becomes host/24.
  address = "${split("/", var.address)[0]}/24"
  sizes = {
    small  = { cores = 1, memory = 1024, disk_gb = 8 }
    medium = { cores = 2, memory = 2048, disk_gb = 16 }
  }
  # live-discovery and installer (#1107 step 3): the shapes scripts/disposable-vm.py's plan policy accepts for them, and
  # nothing else. installer: the Proxmox VE target on scsi1, the disk it must leave alone on scsi2, 4 GiB of memory.
  # single-stick (#1236): the installer's disks and 6 GiB (the installer image is held in memory). storage-protection
  # (#1236 increment 2): 6 GiB, two 32 GB targets on scsi1 and scsi2, two 4 GB disks to leave alone on scsi3 and scsi4.
  live       = var.machine == "live-discovery"
  installer  = var.machine == "installer" || local.stick
  stick      = var.machine == "single-stick"
  protect    = var.machine == "storage-protection"
  uefi       = local.live || local.installer || local.protect
  bios       = local.uefi ? "ovmf" : "seabios"
  efi_disk   = local.uefi ? { datastore_id = "local-lvm", pre_enrolled_keys = false } : null
  data_disks = local.live ? [{ interface = "scsi1", size = 8 }, { interface = "scsi2", size = 1 }] : local.installer ? [{ interface = "scsi1", size = 32 }, { interface = "scsi2", size = 4 }] : local.protect ? [{ interface = "scsi1", size = 32 }, { interface = "scsi2", size = 32 }, { interface = "scsi3", size = 4 }, { interface = "scsi4", size = 4 }] : []
  memory     = local.stick || local.protect ? 6144 : local.installer ? 4096 : local.sizes[var.size].memory
  # What the orchestrator's guards look for: the lease id in the VM description.
  description = "Disposable VM, lease ${var.lease_id}. Managed by scripts/disposable-vm.py (homelab-iac terraform/stacks/disposable-vm); removed with make disposable-vm-down."
}

# doku-tofu-modules since v1.4.0, pinned by commit because a tag can move (audit A1-06).
module "vm" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0

  profile = {
    node           = var.node
    vm_id          = var.vmid
    name           = var.name
    disk_datastore = "local-lvm"
    bridge         = "vmbr0"
    ipv4           = local.address
    gateway        = "192.168.0.1"
    dns_servers    = ["192.168.0.70", "192.168.0.71", "9.9.9.9"]
    cores          = local.sizes[var.size].cores
    memory         = local.memory
    disk_gb        = local.sizes[var.size].disk_gb
  }
  image_id       = var.image_id
  ssh_public_key = var.ssh_public_key
  tags           = ["disposable"]
  description    = local.description
  started        = true
  on_boot        = false
  # The Debian image has no qemu-guest-agent: configure-disposable-vm.yml installs it after the apply, and nothing
  # between apply and Ansible uses it (host key pin, inventory and Ansible are SSH or API only). Without this the
  # provider waits its default 15 minutes for an agent that cannot appear yet (TASK-083). guest_agent_address is
  # still verified after Ansible by scripts/disposable-vm.py.
  agent_timeout = "30s"
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#262).
  serial_device = true
  # standard renders what it rendered before these inputs (seabios is the module's default, the others render nothing).
  bios       = local.bios
  efi_disk   = local.efi_disk
  data_disks = local.data_disks
}
