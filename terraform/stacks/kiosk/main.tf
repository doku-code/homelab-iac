# The rack display's kiosk (#464, #465; design docs/architecture/kiosk-display.md, runbook docs/guides/kiosk-vm.md):
# one small Debian 13 VM on pve-lab that will drive the Corsair XENEON EDGE on the host's only graphics adapter and
# show a Grafana playlist (the kiosk role, #466). It holds no credential of the platform beyond what the role gives it
# (a read-only Grafana identity, #467). Applied only from the operator workstation (ADR-008) through the approval-gated
# kiosk-* Make targets.
#
# Built in two stages. First: a VM on its virtual display, the shape of every other guest, reachable over SSH, start
# on boot off; with the defaults the module renders what v1.4.0 rendered and the VM names nothing of its host. Second,
# after the operator's decision on the host steps (the design's section "Operator decision") and the rehearsal: the
# graphics adapter (function 0 and its audio function, as two mappings kiosk-display and kiosk-display-audio) and the
# touch devices (kiosk-touch, kiosk-hid) through cluster resource mappings, UEFI firmware with its EFI disk, the virtual
# display kept beside the adapter, and the host's hand-over hook: doku-tofu-modules v1.5.0's passthrough inputs, set
# from the variables below (applied with started = false, docs/guides/kiosk-vm.md).
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  description    = "Rack display kiosk (homelab-iac terraform/stacks/kiosk, #465): drives the XENEON EDGE with a Grafana playlist (role kiosk, #466). No platform credential; rebuildable from Git. Start on boot stays off until the display hand-over is validated (docs/guides/kiosk-vm.md)."
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))

  # What the second stage hands to the VM. Empty with the defaults: the VM's configuration names no device of any
  # host, so it can be created, moved and restored anywhere (docs/guides/kiosk-vm.md).
  hardware = {
    # Function 0 with the ROM read from VFCT, then its audio function; never the slot. No xvga: the virtual display
    # stays the VM's primary console for recovery (the provider would ignore the vga block with xvga).
    hostpci = var.display_mapping == null ? [] : [
      { mapping = var.display_mapping, pcie = true, rom_file = "kiosk-680m-vbios.rom" },
      { mapping = "${var.display_mapping}-audio", pcie = true, rom_file = null },
    ]
    usb         = [for m in var.touch_mappings : { mapping = m, usb3 = false }]
    firmware    = var.firmware
    hook_script = var.hook_script
    # The UEFI vars disk on the VM's own datastore, no pre-enrolled keys (Secure Boot off, as on the host).
    efi_disk = var.firmware == "ovmf" ? { datastore_id = var.disk_datastore, pre_enrolled_keys = false } : null
    # The virtual display named explicitly beside the adapter for the first trial (std, the provider's default);
    # without the adapter the module renders no vga block, as v1.4.0 did.
    vga_type = var.display_mapping == null ? null : "std"
  }
}

# doku-tofu-modules since v1.5.0 (passthrough inputs, #504), pinned by commit because a tag can move (audit A1-06). The
# module sets prevent_destroy and machine q35; the kiosk holds no state, but removing it is still the runbook's
# procedure, not a side effect of a plan.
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
  tags           = ["kiosk"]
  description    = local.description
  # Created running so the kiosk role (#466) can reach it; never started with its node until the display hand-over
  # is validated on the machine (the design's trial list). started is false for the second stage's apply only.
  started = var.started
  on_boot = var.on_boot
  # The guest agent comes with the kiosk role, after creation: do not wait the provider's 15 minutes for it.
  agent_timeout = "2m"
  disk_discard  = "on"
  disk_ssd      = true
  serial_device = true # the Debian cloud image's getty on ttyS0 (#368); also the console that needs no display

  # The second stage (v1.5.0 inputs). Every value is the module's default while the variables are at theirs.
  bios                = local.hardware.firmware
  efi_disk            = local.hardware.efi_disk
  vga_type            = local.hardware.vga_type
  hostpci             = local.hardware.hostpci
  usb                 = local.hardware.usb
  hook_script_file_id = local.hardware.hook_script
}

# The adapter is never handed to the VM without the hook: Proxmox would take it from amdgpu with the host's console
# still attached to it. Holds whatever the module can express.
resource "terraform_data" "display_needs_hook" {
  input = var.display_mapping == null ? null : var.hook_script

  lifecycle {
    precondition {
      condition     = var.display_mapping == null || var.display_connector != null
      error_message = "display_mapping needs display_connector (DP-2 on the XENEON EDGE): the kiosk role refuses the passed-through adapter without the output it must drive and report."
    }

    precondition {
      condition     = var.display_mapping == null || var.hook_script != null
      error_message = "display_mapping needs hook_script = \"local:snippets/kiosk-display.sh\" (make kiosk-display-host installs it): without it Proxmox unbinds amdgpu with the console attached."
    }
  }
}
