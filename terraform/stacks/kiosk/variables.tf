variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

# The display's cable goes to pve-lab (directive AE; #464's findings): the VM can only reach the display there. Another
# node is a migration (docs/guides/kiosk-vm.md), a change of this validation in the same change.
variable "node" {
  description = "Proxmox node of the kiosk: pve-lab, the host the display is plugged into."
  type        = string
  default     = "pve-lab"
  validation {
    condition     = var.node == "pve-lab"
    error_message = "The kiosk runs on pve-lab, where the display is plugged in; moving it is the runbook's migration (docs/guides/kiosk-vm.md)."
  }
}

# The allocation is the lead's choice, proposed from services/netbox/inventory.yaml (the range of the infrastructure
# services outside k3s, ADR-020: VMIDs 354-359 at 192.168.0.54-59; 354 identity and 355 observability are taken, the
# next free slot is 356 at .56). No default: the private terraform.tfvars states it, terraform.tfvars.example shows
# the proposal, and the pair must be one slot of that range.
variable "vm_id" {
  description = "VMID, a free slot of the range 354-359 (proposed: 356). No default: the lead chooses."
  type        = number
  validation {
    condition     = contains([356, 357, 358, 359], var.vm_id)
    error_message = "The kiosk takes a free slot of the infrastructure range 354-359 (354 and 355 are taken): 356 to 359."
  }
}

variable "ipv4" {
  description = "Static address with prefix, the slot's own (VMID 35N at 192.168.0.5N/24; proposed 192.168.0.56/24)."
  type        = string
  validation {
    condition     = can(regex("^192\\.168\\.0\\.5[6-9]/24$", var.ipv4))
    error_message = "The kiosk's address is in 192.168.0.56-59/24, the infrastructure range's free part."
  }
  validation {
    condition     = var.ipv4 == "192.168.0.${var.vm_id - 300}/24"
    error_message = "VMID and address are one slot: VMID 35N at 192.168.0.5N/24."
  }
}

variable "name" {
  description = "Guest name by ADR-020's <zone>-<role>-<nn>."
  type        = string
  default     = "infra-kiosk-01"
  validation {
    condition     = var.name == "infra-kiosk-01"
    error_message = "The kiosk is infra-kiosk-01 (ADR-020 naming; the inventory group kiosk, NetBox)."
  }
}

# Size (directive AE): a browser on one 2560x720 output. Chromium on a Wayland kiosk compositor fits in 2 GiB; more is
# the role's finding to report, not a guess here.
variable "cores" {
  type    = number
  default = 2
  validation {
    condition     = var.cores == 2
    error_message = "2 vCPUs (directive AE); a change is a decision recorded with its reason."
  }
}

variable "memory_mib" {
  type    = number
  default = 2048
  validation {
    condition     = var.memory_mib == 2048
    error_message = "2048 MiB (directive AE); pve-lab had 13 GB available on 2026-12-12."
  }
}

variable "disk_gb" {
  type    = number
  default = 16
  validation {
    condition     = var.disk_gb == 16
    error_message = "16 GB (directive AE)."
  }
}

variable "image_id" {
  description = "Debian 13 *generic* image on the shared installation media (TASK-067): media:import/…debian-13-generic-amd64….qcow2. Not genericcloud: its linux-image-cloud-amd64 kernel has no amdgpu and few physical-hardware drivers, and the kiosk drives a real adapter (docs/architecture/kiosk-display.md)."
  type        = string
  validation {
    condition     = can(regex("^media:import/[A-Za-z0-9._-]*debian-13-generic-amd64[A-Za-z0-9._-]*\\.qcow2$", var.image_id))
    error_message = "image_id must be the Debian 13 generic image on the shared media (media:import/…debian-13-generic-amd64….qcow2), not genericcloud: the cloud kernel has no amdgpu."
  }
}

variable "disk_datastore" {
  description = "Storage of the disk and the cloud-init drive: pve-lab's local-lvm (355 GB free on 2026-12-12)."
  type        = string
  default     = "local-lvm"
}

variable "bridge" {
  type    = string
  default = "vmbr0"
}

variable "gateway" {
  type    = string
  default = "192.168.0.1"
}

variable "dns_servers" {
  description = "LAN resolver (site-network config context)."
  type        = list(string)
  default     = ["192.168.0.20"]
}

variable "ssh_public_key" {
  description = "Ed25519 public key for the administrative user debian (Ansible); null uses keys/mgmt-control-01.pub."
  type        = string
  default     = null
}

# Start on boot stays off until the hand-over is validated on the machine (the design's trial list, the runbook's
# validation): a VM that takes the host's only console at every boot of pve-lab is a decision, not a default.
variable "on_boot" {
  description = "Start with pve-lab. false until the display hand-over is validated (docs/guides/kiosk-vm.md)."
  type        = bool
  default     = false
}

# The second stage (after the operator's decision on the host steps). Each is the name of a cluster resource mapping,
# never a host's PCI address or USB port: the mapping says which device that is on which node (make kiosk-mappings).
variable "display_mapping" {
  description = "PCI resource mapping of the graphics adapter's function 0 (kiosk-display); its audio function follows as kiosk-display-audio, a second hostpci. null: no adapter."
  type        = string
  default     = null
  validation {
    condition     = var.display_mapping == null || var.display_mapping == "kiosk-display"
    error_message = "The display's mapping is kiosk-display (make kiosk-mappings), or null."
  }
}

variable "display_connector" {
  description = "The DRM connector of the display in the guest (DP-2 for the XENEON EDGE on the Radeon 680M). Becomes the inventory's kiosk_connector, which the role needs with the passed-through adapter (it reports and drives that output). Required with display_mapping."
  type        = string
  default     = null
  validation {
    condition     = var.display_connector == null || can(regex("^[A-Za-z0-9-]+$", var.display_connector))
    error_message = "A connector name is letters, digits and '-' (DP-2, HDMI-A-1), as the kiosk role checks it."
  }
}

variable "hook_script" {
  description = "The host's hand-over hookscript (make kiosk-display-host installs it). Required with display_mapping: without it Proxmox would unbind amdgpu with the console attached."
  type        = string
  default     = null
  validation {
    condition     = var.hook_script == null || var.hook_script == "local:snippets/kiosk-display.sh"
    error_message = "hook_script is local:snippets/kiosk-display.sh (installed by make kiosk-display-host), or null."
  }
}

variable "started" {
  description = "Whether the VM runs. false for the second stage's apply, so OpenTofu changes the hardware of a stopped VM and the first hand-over is a deliberate qm start (docs/guides/kiosk-vm.md)."
  type        = bool
  default     = true
}

variable "touch_mappings" {
  description = "USB resource mappings of the display's input devices: kiosk-touch (the touch screen) and kiosk-hid (the display's own HID). Empty: none."
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for m in var.touch_mappings : contains(["kiosk-touch", "kiosk-hid"], m)]) && length(distinct(var.touch_mappings)) == length(var.touch_mappings)
    error_message = "touch_mappings holds kiosk-touch and/or kiosk-hid, each once."
  }
}

variable "firmware" {
  description = "seabios now; ovmf with the graphics adapter (the design: the adapter's ROM and the guest's driver on UEFI)."
  type        = string
  default     = "seabios"
  validation {
    condition     = contains(["seabios", "ovmf"], var.firmware)
    error_message = "firmware is seabios or ovmf."
  }
}
