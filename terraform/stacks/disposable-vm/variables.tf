# Every input comes from .local/disposable/<name>/disposable.tfvars.json, written by the orchestrator from the
# NetBox lease. The validations repeat the orchestrator's slot table so the root refuses anything else on its own.

variable "name" {
  description = "Slot name from the lease: lab-disp-01 … lab-disp-04."
  type        = string
  validation {
    condition     = can(regex("^lab-disp-0[1-4]$", var.name))
    error_message = "name must be one of the disposable slots lab-disp-01 … lab-disp-04."
  }
}

variable "vmid" {
  description = "VMID from the lease: 901 … 904, the slot's own (lab-disp-0N is 90N)."
  type        = number
  validation {
    condition     = floor(var.vmid) == var.vmid && var.vmid >= 901 && var.vmid <= 904
    error_message = "vmid must be one of the disposable VMIDs 901 … 904."
  }
  validation {
    condition     = !can(regex("^lab-disp-0[1-4]$", var.name)) || var.vmid == 900 + tonumber(substr(var.name, 10, 1))
    error_message = "vmid must belong to the slot: lab-disp-0N uses VMID 90N."
  }
}

variable "address" {
  description = "Address from the lease: 192.168.0.241 … .244, with or without /24 (normalised to /24)."
  type        = string
  validation {
    condition     = can(regex("^192\\.168\\.0\\.24[1-4](/24)?$", var.address))
    error_message = "address must be one of 192.168.0.241 … 192.168.0.244, optionally with /24."
  }
  validation {
    condition = (!can(regex("^lab-disp-0[1-4]$", var.name)) || !can(regex("^192\\.168\\.0\\.24[1-4](/24)?$", var.address)) ||
    split("/", var.address)[0] == "192.168.0.24${substr(var.name, 10, 1)}")
    error_message = "address must belong to the slot: lab-disp-0N uses 192.168.0.24N."
  }
}

variable "node" {
  description = "Proxmox node. Disposable VMs run only on pve-lab."
  type        = string
  validation {
    condition     = var.node == "pve-lab"
    error_message = "Disposable VMs run only on pve-lab."
  }
}

variable "size" {
  description = "small (1 core, 1 GiB, 8 GB) or medium (2 cores, 2 GiB, 16 GB)."
  type        = string
  validation {
    condition     = contains(["small", "medium"], var.size)
    error_message = "size must be small or medium."
  }
}

variable "machine" {
  description = "standard (SeaBIOS, the OS disk only), live-discovery (#1107: UEFI with an EFI disk, plus an 8 GB disk on scsi1 that the run prepares as an old Proxmox VE disk and a 1 GB stick on scsi2; size medium) or installer (#1107: UEFI with an EFI disk, 4 GiB, a 32 GB installation target on scsi1 and a 4 GB disk on scsi2 that must survive; size medium) or single-stick (#1236: the installer's disks with 6 GiB; size medium) or storage-protection (#1236: UEFI with an EFI disk, 6 GiB, two 32 GB targets on scsi1 and scsi2 and two 4 GB disks on scsi3 and scsi4 that must survive; size medium)."
  type        = string
  default     = "standard"
  validation {
    condition     = contains(["standard", "live-discovery", "installer", "single-stick", "storage-protection"], var.machine)
    error_message = "machine must be standard, live-discovery, installer, single-stick or storage-protection."
  }
  validation {
    condition     = var.machine == "standard" || var.size == "medium"
    error_message = "live-discovery, installer, single-stick and storage-protection run a system in memory: size medium."
  }
}

variable "lease_id" {
  description = "NetBox lease id; written into the VM description, where the orchestrator's down guard looks for it."
  type        = string
  validation {
    # Non-empty, and the same pattern the orchestrator accepts (LEASE_ID_RE in scripts/disposable-vm.py).
    condition     = can(regex("^[A-Za-z0-9-]{8,64}$", var.lease_id))
    error_message = "lease_id must be a non-empty NetBox lease id (8-64 letters, digits or dashes)."
  }
}

variable "media_datastore" {
  description = "The shared installation media storage (TASK-067). The image comes from there and nowhere else."
  type        = string
  default     = "media"
  validation {
    condition     = !contains(["local", "local-lvm", "lab-vms"], var.media_datastore)
    error_message = "Images come from the shared media storage, never from node-local storage (no fallback)."
  }
}

variable "image_id" {
  description = "Existing Debian 13 cloud image: media:import/…debian-13-genericcloud-amd64….qcow2 for a new VM. local:import is accepted only so a lease created before TASK-067 can still be destroyed with its stored tfvars; `up` refuses it (scripts/disposable-vm.py)."
  type        = string
  validation {
    condition     = can(regex("^(${var.media_datastore}|local):import/[A-Za-z0-9._-]*debian-13-genericcloud-amd64[A-Za-z0-9._-]*\\.qcow2$", var.image_id))
    error_message = "image_id must be a Debian 13 generic cloud image in media:import (…debian-13-genericcloud-amd64….qcow2)."
  }
}

variable "ssh_public_key" {
  description = "The operator's Ed25519 public key for user debian (one line)."
  type        = string
  validation {
    condition     = can(regex("^ssh-ed25519 [A-Za-z0-9+/]+=*( [^\\r\\n]*)?$", trimspace(var.ssh_public_key)))
    error_message = "ssh_public_key must be one Ed25519 public key line (ssh-ed25519 AAAA… [comment]), never a private key."
  }
}
