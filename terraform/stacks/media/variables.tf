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
  description = "The containers' root filesystems: core-vms, pve-core's guest pool, where they are parked. A wrong value replaces the containers (the provider cannot move a root filesystem): match the live one."
  type        = string
  default     = "core-vms"
  validation {
    condition     = var.disk_datastore == "core-vms"
    error_message = "Parked on pve-core, the containers' disks are on core-vms (#1101)."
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
  description = "Resolvers of the containers: the LAN DNS (the *.doku-lab.net names) with a public one behind it."
  type        = list(string)
  default     = ["192.168.0.20", "9.9.9.9"]
}

variable "ssh_public_key" {
  type    = string
  default = null
}

variable "node" {
  description = "Node of the containers: pve-core, where they are parked (#1101). pve-infra, the node with the graphics adapter Jellyfin transcoded with and the NAS mounts, left the cluster (#1100)."
  type        = string
  default     = "pve-core"
  validation {
    condition     = var.node == "pve-core"
    error_message = "The media containers are parked on pve-core (#1101). Where they run again is the operator's decision (#1099): guides/media-stack.md, un-parking."
  }
}

variable "parked" {
  description = "Parked (#1101): the containers exist, stopped, and are not started with their node. Un-parking is a change of this root, not of tfvars alone: guides/media-stack.md."
  type        = bool
  default     = true
  validation {
    condition     = var.parked
    error_message = "The media stack is parked (#1101): un-parking needs a node prepared for it (the NAS mounts and the graphics device of scripts/pve-media-mounts.sh), which the root does not declare yet. guides/media-stack.md, un-parking."
  }
}

variable "containers" {
  description = "One container per media service: name, VMID, address and size. memory and swap in MiB, disk_gb for the system and the service's own data."
  type = map(object({
    vm_id   = number
    ipv4    = string
    cores   = number
    memory  = number
    swap    = number
    disk_gb = number
  }))
  validation {
    condition     = alltrue([for name, c in var.containers : contains(["jellyfin", "seerr", "radarr", "sonarr", "prowlarr", "flaresolverr"], name)])
    error_message = "Known services: jellyfin, seerr, radarr, sonarr, prowlarr, flaresolverr. qBittorrent stays on the NAS."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : c.vm_id >= 381 && c.vm_id <= 389 && can(regex("^192\\.168\\.0\\.8[1-9]/24$", c.ipv4))])
    error_message = "Media containers use VMIDs 381-389 and static 192.168.0.81-89/24."
  }
  validation {
    condition     = length(distinct([for c in values(var.containers) : c.vm_id])) == length(var.containers) && length(distinct([for c in values(var.containers) : c.ipv4])) == length(var.containers)
    error_message = "One VMID and one address per container."
  }
  validation {
    condition     = alltrue([for c in values(var.containers) : c.cores >= 1 && c.memory >= 512 && c.disk_gb >= 6])
    error_message = "Need >= 1 core, 512 MiB and a 6 GiB disk per container."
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
  description = "Containers to import at var.node and the VMID var.containers gives (containers moved by hand, #1101); set only by make media-plan MEDIA_ADOPT=..., empty otherwise."
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for name in var.adopt : contains(keys(var.containers), name)])
    error_message = "Only a container of var.containers can be adopted."
  }
}
