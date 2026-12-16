variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "container" {
  description = "The password manager's container: node, VMID, name, address and size. memory and swap in MiB."
  type = object({
    node    = string
    vm_id   = number
    name    = string
    ipv4    = string
    cores   = number
    memory  = number
    swap    = number
    disk_gb = number
  })
  validation {
    condition     = can(regex("^mgmt-vault-0[1-9]$", var.container.name))
    error_message = "The container is named mgmt-vault-01 (ADR-020)."
  }
  validation {
    condition     = var.container.vm_id == 309 && var.container.ipv4 == "192.168.0.31/24"
    error_message = "The password manager is container 309 at 192.168.0.31/24, in the management range; the PostgreSQL servers admit that address (ansible/roles/patroni_postgresql)."
  }
  validation {
    condition     = contains(["pve-management", "pve-core", "pve-infra", "pve-compute", "pve-lab"], var.container.node)
    error_message = "Nodes of doku-lab only."
  }
  validation {
    condition     = var.container.cores >= 1 && var.container.memory >= 512 && var.container.disk_gb >= 6
    error_message = "Need >= 1 core, 512 MiB and a 6 GiB disk (the image and the attachments)."
  }
}

variable "image_datastore" {
  type    = string
  default = "local"
}

variable "disk_datastore" {
  description = "Storage of the container's root filesystem. Since the boot disk change of 2026-12-06: lab-vms on pve-compute, core-vms on pve-core, mgmt-vms on pve-management (the thin pool on vg_mgmt_vms), local-lvm elsewhere. The provider replaces a container whose root filesystem datastore changes: match the live value."
  type        = string
  default     = "local-lvm"
  validation {
    condition     = (var.disk_datastore != "lab-vms" || var.container.node == "pve-compute") && (var.disk_datastore != "core-vms" || var.container.node == "pve-core") && (var.disk_datastore != "mgmt-vms" || var.container.node == "pve-management")
    error_message = "lab-vms exists on pve-compute only, core-vms on pve-core only, mgmt-vms on pve-management only."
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
  description = "Resolvers of the container: the two DNS VMs by their own addresses, then a public one."
  type        = list(string)
  default     = ["192.168.0.70", "192.168.0.71", "9.9.9.9"]
}

variable "ssh_public_key" {
  type    = string
  default = null
}

variable "template" {
  description = "Debian 13 container template from download.proxmox.com and its SHA512 (pveam's index)."
  type = object({
    url    = string
    sha512 = string
  })
  validation {
    condition     = can(regex("^http://download\\.proxmox\\.com/images/system/debian-13-standard_[0-9.]+-[0-9]+_amd64\\.tar\\.zst$", var.template.url)) && can(regex("^[0-9a-f]{128}$", var.template.sha512))
    error_message = "Use a debian-13-standard amd64 template of download.proxmox.com and its 128-hex SHA512."
  }
}
