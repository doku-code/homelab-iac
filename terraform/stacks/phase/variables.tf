variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "vm" {
  description = "The secret store's VM: node, VMID, name, address and size. memory in MiB."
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
    condition     = can(regex("^mgmt-secrets-0[1-9]$", var.vm.name))
    error_message = "The VM is named mgmt-secrets-01 (ADR-020)."
  }
  validation {
    condition     = var.vm.vm_id == 308 && var.vm.ipv4 == "192.168.0.38/24"
    error_message = "The secret store is VM 308 at 192.168.0.38/24, in the management range; the PostgreSQL servers admit that address (ansible/roles/patroni_postgresql)."
  }
  validation {
    condition     = contains(["pve-management", "pve-core", "pve-infra", "pve-compute", "pve-lab"], var.vm.node)
    error_message = "Nodes of doku-lab only."
  }
  validation {
    condition     = var.vm.cores >= 2 && var.vm.memory >= 3072 && var.vm.os_disk_gb >= 16
    error_message = "Need >= 2 cores, 3072 MiB (frontend, backend, worker and Redis) and a 16 GiB disk (images)."
  }
}

variable "image_datastore" {
  type    = string
  default = "local"
}

variable "disk_datastore" {
  description = "Storage of the OS disk and of the cloud-init drive. Since the boot disk change of 2026-12-06: lab-vms on pve-compute, core-vms on pve-core, mgmt-vms on pve-management (the thin pool on vg_mgmt_vms), local-lvm elsewhere."
  type        = string
  default     = "local-lvm"
  validation {
    condition     = (var.disk_datastore != "lab-vms" || var.vm.node == "pve-compute") && (var.disk_datastore != "core-vms" || var.vm.node == "pve-core") && (var.disk_datastore != "mgmt-vms" || var.vm.node == "pve-management")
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
