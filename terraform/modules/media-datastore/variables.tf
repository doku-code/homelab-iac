variable "node_name" {
  description = "The node that reads or writes the files (where a guest is created, or the download node)."
  type        = string
}

variable "datastore_id" {
  description = "The shared media storage: media unless the cluster names it otherwise."
  type        = string
  default     = "media"
  validation {
    condition     = !contains(["local", "local-lvm", "lab-vms"], var.datastore_id)
    error_message = "The media datastore is shared storage, never a node-local one (local, local-lvm, lab-vms)."
  }
}

variable "content_types" {
  description = "Content types the caller needs on the storage (iso, vztmpl, import)."
  type        = set(string)
  validation {
    condition     = length(var.content_types) > 0 && length(setsubtract(var.content_types, ["iso", "vztmpl", "import"])) == 0
    error_message = "content_types: one or more of iso, vztmpl, import (media holds no snippets, TASK-067)."
  }
}

# Test seam only: what the node reports, in the shape of the proxmox_datastores data source. Left null, the module
# asks Proxmox. (A mocked provider cannot fill that data source's list, so the tests pass it here.)
variable "observed" {
  description = "Tests only: the storages the node reports. Null (the default) reads them from Proxmox."
  type = list(object({
    id            = string
    active        = optional(bool)
    shared        = optional(bool)
    content_types = optional(set(string))
  }))
  default = null
}
