variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "media_datastore" {
  description = "The shared installation media storage the template is read from when a container is created (terraform/stacks/pve-media)."
  type        = string
  default     = "media"
  validation {
    condition     = !contains(["local", "local-lvm", "lab-vms", "core-vms", "mgmt-vms"], var.media_datastore)
    error_message = "The template comes from the shared media storage, never from a node-local one."
  }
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
  description = "Resolvers of the containers: the two DNS VMs by their own addresses, then a public one. Not the shared DNS address alone: the edge must start while it moves."
  type        = list(string)
  default     = ["192.168.0.70", "192.168.0.71", "9.9.9.9"]
}

variable "ssh_public_key" {
  type    = string
  default = null
}

variable "service_address" {
  description = "The shared address keepalived moves between the containers; every name outside k3s resolves to it."
  type        = string
  default     = "192.168.0.21"
  validation {
    condition     = can(regex("^192\\.168\\.0\\.2[1-3]$", var.service_address))
    error_message = "The edge's shared address is one of 192.168.0.21-23 (outside the DHCP range, next to the DNS address)."
  }
}

variable "containers" {
  description = "The edge containers: name, node, VMID, address and size. The first name in order holds the shared address when both answer. memory and swap in MiB."
  type = map(object({
    node    = string
    vm_id   = number
    ipv4    = string
    cores   = number
    memory  = number
    swap    = number
    disk_gb = number
    # Storage of this container's root filesystem when it is not var.disk_datastore: since the boot disk change of
    # 2026-12-06 pve-core keeps its guests on core-vms and pve-compute on lab-vms (both required below); other nodes
    # keep local-lvm.
    # The provider replaces a container whose root filesystem datastore changes: match the live value.
    disk_datastore = optional(string)
  }))
  validation {
    condition     = alltrue([for name, c in var.containers : can(regex("^infra-edge-0[1-9]$", name))])
    error_message = "Edge containers are named infra-edge-01 to infra-edge-09 (ADR-020)."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : c.vm_id >= 372 && c.vm_id <= 379 && can(regex("^192\\.168\\.0\\.7[2-9]/24$", c.ipv4))])
    error_message = "Edge containers use VMIDs 372-379 and static 192.168.0.72-79/24."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : contains(["pve-core", "pve-compute", "pve-lab", "pve-management"], c.node)])
    error_message = "Nodes of doku-lab only (pve-infra leaves the cluster, #1100)."
  }
  validation {
    condition = (
      length(distinct([for c in values(var.containers) : c.vm_id])) == length(var.containers) &&
      length(distinct([for c in values(var.containers) : c.ipv4])) == length(var.containers) &&
      length(distinct([for c in values(var.containers) : c.node])) == length(var.containers)
    )
    error_message = "One VMID, one address and one Proxmox node per container: two edge containers on one node fail together."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : c.cores >= 1 && c.memory >= 256 && c.disk_gb >= 4])
    error_message = "Need >= 1 core, 256 MiB and a 4 GiB disk per container."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : (c.disk_datastore != "lab-vms" || c.node == "pve-compute") && (c.disk_datastore != "core-vms" || c.node == "pve-core") && (c.disk_datastore != "mgmt-vms" || c.node == "pve-management")])
    error_message = "lab-vms exists on pve-compute only, core-vms on pve-core only, mgmt-vms on pve-management only."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : (c.node != "pve-compute" || c.disk_datastore == "lab-vms") && (c.node != "pve-core" || c.disk_datastore == "core-vms") && (c.node != "pve-management" || c.disk_datastore == "mgmt-vms")])
    error_message = "A container on pve-compute names disk_datastore = \"lab-vms\", one on pve-core \"core-vms\", one on pve-management \"mgmt-vms\": their guests are there, and a wrong value replaces the container."
  }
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

variable "adopt" {
  description = "Containers to import at the node and VMID var.containers gives (a container moved by hand, #1101); set only by make edge-plan EDGE_ADOPT=..., empty otherwise."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for name in var.adopt : contains(keys(var.containers), name)])
    error_message = "Only a container of var.containers can be adopted."
  }
}
