variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

variable "media_datastore" {
  description = "Cluster-wide storage ID of the installation media (the name every consumer's media_datastore defaults to)."
  type        = string
  default     = "media"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,31}$", var.media_datastore)) && !contains(["local", "local-lvm", "lab-vms"], var.media_datastore)
    error_message = "A new storage ID (lower case, digits, dashes), never one of the node-local storages local, local-lvm or lab-vms."
  }
}

variable "nfs" {
  description = "The TrueNAS export of backup-pool/media (services/truenas/storage.yaml) and the client mount options."
  type = object({
    server  = string
    export  = string
    options = string
  })
  default = {
    server  = "192.168.0.13"
    export  = "/mnt/backup-pool/media"
    options = "vers=4.2"
  }
  validation {
    condition     = var.nfs.server == "192.168.0.13" && var.nfs.export == "/mnt/backup-pool/media"
    error_message = "The media storage is the NAS's backup-pool/media export: 192.168.0.13:/mnt/backup-pool/media (services/truenas/storage.yaml)."
  }
  validation {
    # Hard mounts only (the NFS default): a soft mount can return a short read and hand a truncated image to an
    # installation; a hung read during a NAS outage is the documented, recoverable behaviour.
    condition     = can(regex("^vers=4\\.[12]$|^vers=3$", var.nfs.options))
    error_message = "Options: vers=4.2, vers=4.1 or vers=3 only; no soft mount."
  }
}

variable "nodes" {
  description = "Every doku-lab node: the storage is available cluster-wide."
  type        = set(string)
  default     = ["pve-management", "pve-core", "pve-infra", "pve-lab", "pve-compute"]
  validation {
    condition     = var.nodes == toset(["pve-management", "pve-core", "pve-infra", "pve-lab", "pve-compute"])
    error_message = "media is shared by all five nodes: pve-management, pve-core, pve-infra, pve-lab, pve-compute."
  }
}

variable "content" {
  description = "Content types of the storage on Proxmox VE 9.2: ISO images, container templates, disk images for import, snippets."
  type        = set(string)
  default     = ["iso", "vztmpl", "import", "snippets"]
  validation {
    # images and rootdir would put guest disks on a single USB disk (disks stay on NVMe, ADR-012); backup belongs
    # to Proxmox Backup Server (TASK-066).
    condition     = length(var.content) > 0 && length(setsubtract(var.content, ["iso", "vztmpl", "import", "snippets"])) == 0
    error_message = "Only iso, vztmpl, import and snippets: no guest disks (images, rootdir) and no backups on the media storage."
  }
}

variable "download_node" {
  description = "The one node that downloads every image into the shared storage; the others see the same file."
  type        = string
  default     = "pve-management"
  validation {
    condition     = contains(["pve-management", "pve-core", "pve-infra", "pve-lab", "pve-compute"], var.download_node)
    error_message = "download_node must be a doku-lab node."
  }
}

variable "images" {
  description = "Installation media on the shared storage, each downloaded once and verified by Proxmox against its published checksum. Key: a stable name; never reuse a key for another file."
  type = map(object({
    content_type            = string
    url                     = string
    checksum                = string
    checksum_algorithm      = string
    file_name               = optional(string)
    decompression_algorithm = optional(string)
  }))
  default = {}
  validation {
    condition     = alltrue([for k, i in var.images : contains(["iso", "import", "vztmpl"], i.content_type)])
    error_message = "content_type is iso, import or vztmpl (what the download-url API accepts)."
  }
  validation {
    condition = alltrue([for k, i in var.images : (
      (i.checksum_algorithm == "sha256" && can(regex("^[0-9a-f]{64}$", i.checksum))) ||
      (i.checksum_algorithm == "sha512" && can(regex("^[0-9a-f]{128}$", i.checksum)))
    )])
    error_message = "Every image has its published checksum: sha256 (64 hex) or sha512 (128 hex). No download without one."
  }
  validation {
    # Proxmox container templates are published over plain HTTP with a SHA512 in pveam's index; everything else
    # comes over HTTPS. A dated or versioned URL only: a moving "latest" would make the checksum lie tomorrow.
    condition = alltrue([for k, i in var.images : (
      (can(regex("^https://", i.url)) || can(regex("^http://download\\.proxmox\\.com/images/system/", i.url))) &&
      !can(regex("/(latest|current|daily)/", i.url))
    )])
    error_message = "HTTPS (or download.proxmox.com's template index), and a dated or versioned URL: no latest, current or daily."
  }
  validation {
    condition = length(distinct([for k, i in var.images : "${i.content_type}/${coalesce(i.file_name, basename(i.url))}"])) == length(var.images) && alltrue([
      for k, i in var.images : can(regex("^[A-Za-z0-9][A-Za-z0-9._-]*$", coalesce(i.file_name, basename(i.url))))
    ])
    error_message = "One key per file: two images may not land on the same file name, and a file name is letters, digits, dots, dashes and underscores."
  }
  validation {
    # haos_ova-*.qcow2 belongs to scripts/haos-image.sh, which treats an existing file as already verified.
    condition     = alltrue([for k, i in var.images : !startswith(coalesce(i.file_name, basename(i.url)), "haos_ova-")])
    error_message = "haos_ova-* is the Home Assistant OS image, placed and verified by scripts/haos-image.sh only."
  }
  validation {
    condition     = alltrue([for k, i in var.images : i.decompression_algorithm == null || contains(["gz", "lzo", "zst", "bz2"], coalesce(i.decompression_algorithm, "none"))])
    error_message = "decompression_algorithm is gz, lzo, zst or bz2 (xz is not supported by Proxmox: unpack such images with a script, like scripts/haos-image.sh)."
  }
}

# Test seam only (passed to modules/media-datastore): what the download node reports. Null, the default, asks Proxmox.
variable "media_observed" {
  description = "Tests only: the storages the download node reports. Leave unset."
  type = list(object({
    id            = string
    active        = optional(bool)
    shared        = optional(bool)
    content_types = optional(set(string))
  }))
  default = null
}
