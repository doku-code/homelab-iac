variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "vm" {
  description = "The network boot VM: node, VMID, name, address and size. memory in MiB."
  type = object({
    node       = string
    vm_id      = number
    name       = string
    ipv4       = string
    cores      = number
    memory     = number
    os_disk_gb = number
  })
  validation {
    condition     = can(regex("^infra-provisioning-0[1-9]$", var.vm.name))
    error_message = "The VM is named infra-provisioning-01 (ADR-020)."
  }
  validation {
    condition     = var.vm.vm_id == 357 && var.vm.ipv4 == "192.168.0.57/24"
    error_message = "Network boot is VM 357 at 192.168.0.57/24: the NFS export (services/truenas/storage.yaml) and the boot menu name that address."
  }
  validation {
    condition     = contains(["pve-core", "pve-compute"], var.vm.node)
    error_message = "A production node that stays: never pve-rack (its first client), pve-lab or pve-management (the operator, 2027-01-01)."
  }
  validation {
    condition     = var.vm.cores >= 2 && var.vm.memory >= 1024 && var.vm.os_disk_gb >= 16
    error_message = "Need >= 2 cores, 1024 MiB and a 16 GiB disk."
  }
}

variable "image_datastore" {
  type    = string
  default = "local"
}

variable "disk_datastore" {
  type    = string
  default = "local-lvm"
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
  description = "Resolvers of the VM: the two DNS VMs by their own addresses, then a public one."
  type        = list(string)
  default     = ["192.168.0.70", "192.168.0.71", "9.9.9.9"]
}

variable "image" {
  description = "Dated Debian 13 generic cloud image and its SHA512 from the release SHA512SUMS."
  type = object({
    url    = string
    sha512 = string
  })
  validation {
    condition = (
      can(regex("^https://cloud\\.debian\\.org/images/cloud/trixie/[0-9]{8}-[0-9]+/debian-13-genericcloud-amd64-[0-9]{8}-[0-9]+\\.qcow2$", var.image.url)) &&
      can(regex("^[0-9a-f]{128}$", var.image.sha512))
    )
    error_message = "Use a dated cloud.debian.org trixie genericcloud-amd64 qcow2 and its 128-hex SHA512."
  }
}

variable "admin_username" {
  type    = string
  default = "debian"
}

variable "ssh_public_key" {
  type    = string
  default = null
}
