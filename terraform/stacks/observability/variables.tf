variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "vm" {
  description = "The observability VM: node, VMID, name, address and size. memory in MiB."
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
    condition     = can(regex("^infra-observability-0[1-9]$", var.vm.name))
    error_message = "The VM is named infra-observability-01 (ADR-020)."
  }
  validation {
    condition     = var.vm.vm_id == 355 && var.vm.ipv4 == "192.168.0.55/24"
    error_message = "Observability is VM 355 at 192.168.0.55/24; the edge proxy, the cluster's Services and the PostgreSQL servers point at or admit that address."
  }
  validation {
    condition     = contains(["pve-management", "pve-core", "pve-compute", "pve-lab"], var.vm.node)
    error_message = "Nodes of doku-lab only (pve-infra leaves the cluster, #1100)."
  }
  validation {
    condition     = var.vm.cores >= 2 && var.vm.memory >= 4096 && var.vm.os_disk_gb >= 40
    error_message = "Need >= 2 cores, 4096 MiB (five services) and a 40 GiB disk (images, 90 days of measurements, 7 days of logs)."
  }
}

variable "media_datastore" {
  description = "The shared installation media storage the image is read from when the VM is created (terraform/stacks/pve-media)."
  type        = string
  default     = "media"
  validation {
    condition     = !contains(["local", "local-lvm", "lab-vms", "core-vms", "mgmt-vms"], var.media_datastore)
    error_message = "The image comes from the shared media storage, never from a node-local one."
  }
}

variable "disk_datastore" {
  description = "Storage of the VM's disks. By default the guest pool of var.vm.node (pve-management mgmt-vms, pve-core core-vms, pve-compute lab-vms, otherwise local-lvm); a value given must be that pool: a wrong one plans a move of the disk."
  type        = string
  default     = null
  validation {
    condition     = var.disk_datastore == null || var.disk_datastore == lookup({ pve-management = "mgmt-vms", pve-core = "core-vms", pve-compute = "lab-vms" }, var.vm.node, "local-lvm")
    error_message = "disk_datastore is the guest pool of the node: mgmt-vms on pve-management, core-vms on pve-core, lab-vms on pve-compute, local-lvm on pve-lab."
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
