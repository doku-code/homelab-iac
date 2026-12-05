# Is the shared installation media storage usable on a node? (TASK-067)
#
# A root that installs from `media` (an import image, a container template, an ISO) passes its node and the content
# types it needs, and puts a precondition on the resource that installs from it:
#   precondition { condition = module.media.available, error_message = module.media.message }
# `available` is false when the storage is missing, inactive, not shared or lacks a content type on that node.
# There is no fallback to node-local storage, by design. (The precondition sits with the caller, not on an output
# here: an OpenTofu test can expect the failure of a root's resource, not of a module's output.)
#
# Proxmox lists only the storages the API token may see (Datastore.Audit on /storage/<id>): a token without that
# privilege is reported as "not available" too, and the message says so.
terraform {
  required_version = ">= 1.13.0"
  required_providers {
    proxmox = {
      source = "bpg/proxmox"
    }
  }
}

data "proxmox_datastores" "node" {
  count     = var.observed == null ? 1 : 0
  node_name = var.node_name
  filters = {
    id = var.datastore_id
  }
}

locals {
  # The provider's answer (or the test's): the storages of the node with this ID.
  # Both sources reduced to the same shape (a conditional between them would not type-check): the test seam's rows,
  # or the provider's list for this node, which is null when the token may see no storage.
  live_rows = flatten([for ds in data.proxmox_datastores.node : ds.datastores == null ? [] : ds.datastores])
  listed = concat(
    [for o in coalesce(var.observed, []) : { id = o.id, active = o.active, shared = o.shared, content_types = o.content_types }],
    [for d in local.live_rows : { id = d.id, active = d.active, shared = d.shared, content_types = d.content_types }],
  )
  matching = [
    for d in local.listed : d
    if d.id == var.datastore_id && d.active == true && d.shared == true &&
    length(setsubtract(var.content_types, coalesce(d.content_types, []))) == 0
  ]
  available = length(local.matching) == 1
}
