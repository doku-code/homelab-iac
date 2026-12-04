# Shared installation media (TASK-067): the cluster-wide NFS storage `media` on the NAS's backup-pool/media
# dataset, and the one copy of every installation image, cloud image and container template the roots install from.
#
# Ownership: this root owns the storage definition and every file it downloads into it. Consumers never own a file
# on `media`: they reference it by volume ID (`media:import/<file>`, `media:vztmpl/<file>`, `media:iso/<file>`), so a
# file has exactly one owner and one download, whatever the number of nodes or roots that install from it.
#
# No fallback: nothing here or in a consumer substitutes `local` when `media` is missing; the downloads refuse to
# run unless the storage is active and shared on the download node.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

resource "proxmox_storage_nfs" "media" {
  id      = var.media_datastore
  server  = var.nfs.server
  export  = var.nfs.export
  options = var.nfs.options
  content = var.content
  nodes   = var.nodes

  lifecycle {
    # Removing the definition would strand every guest whose CD-ROM or template points at it; never by accident.
    prevent_destroy = true
  }
}

# Is the storage usable on the download node? Read after the definition exists (on the first apply, at apply time).
module "media_on_download_node" {
  source        = "../../modules/media-datastore"
  node_name     = var.download_node
  datastore_id  = proxmox_storage_nfs.media.id
  content_types = length(var.images) > 0 ? toset([for i in values(var.images) : i.content_type]) : toset(["import"])
  observed      = var.media_observed
  depends_on    = [proxmox_storage_nfs.media]
}

# One download per image, on one node, into the shared storage. Proxmox verifies the checksum before the file
# appears under its final name. Two runs of this root cannot collide: the root's state lock serialises them, and
# no other root writes to `media`.
resource "proxmox_download_file" "image" {
  for_each = var.images

  node_name               = var.download_node
  datastore_id            = module.media_on_download_node.id
  content_type            = each.value.content_type
  url                     = each.value.url
  file_name               = coalesce(each.value.file_name, basename(each.value.url))
  checksum                = each.value.checksum
  checksum_algorithm      = each.value.checksum_algorithm
  decompression_algorithm = each.value.decompression_algorithm
  # A published file never changes under its name: no size probing, no silent replacement, and a file that is
  # already there without an owner (a consolidated copy) is an error to resolve by import, never overwritten.
  overwrite           = false
  overwrite_unmanaged = false
  upload_timeout      = 3600

  lifecycle {
    precondition {
      condition     = module.media_on_download_node.available
      error_message = module.media_on_download_node.message
    }
  }
}
