variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "profile" {
  description = "Home Assistant VM allocation. ipv4 is the fixed address `make home-assistant-network` sets inside the guest."
  type = object({
    node    = string
    vm_id   = number
    name    = string
    ipv4    = string
    cores   = number
    memory  = number
    disk_gb = number
  })
  validation {
    condition     = var.profile.node == "pve-core"
    error_message = "Home Assistant runs on pve-core (TASK-040; moved from pve-infra on 2026-12-30, #1100; from pve-management to pve-infra on 2026-12-14, WP #594)."
  }
  validation {
    condition     = var.profile.vm_id >= 390 && var.profile.vm_id <= 399 && can(regex("^192\\.168\\.0\\.9[1-9]/24$", var.profile.ipv4))
    error_message = "Home automation uses VMIDs 390-399 and static 192.168.0.91-99/24 (.90 is reserved for VM 700)."
  }
  validation {
    condition     = var.profile.cores >= 2 && var.profile.memory >= 2048 && var.profile.disk_gb >= 32
    error_message = "Need >= 2 cores, 2048 MiB and a 32 GiB disk (what Home Assistant OS recommends)."
  }
}

variable "haos_version" {
  description = "Home Assistant OS release the VM is created from (stable channel, generic x86-64 KVM image). Used once."
  type        = string
  validation {
    condition     = can(regex("^[0-9]+\\.[0-9]+(\\.[0-9]+)?$", var.haos_version))
    error_message = "A released version such as 18.4: no development or release-candidate build."
  }
}

variable "media_datastore" {
  description = "The shared installation media storage that holds the image (scripts/haos-image.sh puts it there, TASK-067)."
  type        = string
  default     = "media"
  validation {
    condition     = !contains(["local", "local-lvm", "lab-vms"], var.media_datastore)
    error_message = "The image comes from the shared media storage, never from node-local storage."
  }
}

variable "disk_datastore" {
  description = "Thin pool of the node that holds the system and the UEFI variables disks: core-vms on pve-core. A wrong value moves the disks: match the live one."
  type        = string
  default     = "core-vms"
  validation {
    condition     = var.disk_datastore == "core-vms"
    error_message = "On pve-core the guests' disks are on core-vms (guides/proxmox-hosts.md, which storage a new guest uses)."
  }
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
  description = "Resolvers of the VM: the LAN's DNS first (local names), a public one when it is away."
  type        = list(string)
  default     = ["192.168.0.20", "9.9.9.9"]
}

# Test seam only (passed to modules/media-datastore): what the node reports. Null, the default, asks Proxmox.
variable "media_observed" {
  description = "Tests only: the storages the node reports. Leave unset."
  type = list(object({
    id            = string
    active        = optional(bool)
    shared        = optional(bool)
    content_types = optional(set(string))
  }))
  default = null
}
