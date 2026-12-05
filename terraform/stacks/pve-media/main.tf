# Shared installation media (TASK-067): the one copy of every cloud image, container template and ISO the roots
# install from, on the cluster-wide NFS storage `media` (TrueNAS backup-pool/media).
#
# The storage definition is not here: root registers it once (`pvesm add`) and terraform/stacks/pve-media-storage
# reconciles it. This root owns only the downloaded files. Consumers never own a file on `media`: they reference it by
# volume ID (`media:import/<file>`, `media:vztmpl/<file>`, `media:iso/<file>`), so a file has exactly one owner and
# one download, whatever the number of nodes or roots that install from it.
#
# Steady-state token on the downloads: Datastore.Audit and Datastore.AllocateTemplate on /storage/media and
# Sys.AccessNetwork on /nodes/<download node>. Deleting a file needs Datastore.Allocate, which that token does not
# hold: a dropped key fails with 403 instead of deleting. Three guards before that: prevent_destroy below, the plan
# policy (scripts/tofu-plan-policy.py --forbid-delete proxmox_download_file) in `make pve-media-plan` and
# `make pve-media-apply`, and the retirement procedure (`tofu state rm` plus retired-images.yaml).
#
# No fallback: nothing here or in a consumer substitutes `local` when `media` is missing; the downloads refuse to run
# unless the storage is active and shared on the download node.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# Is the storage usable on the download node? (Registered beforehand by root: no first-apply race.)
module "media_on_download_node" {
  source        = "../../modules/media-datastore"
  node_name     = var.download_node
  datastore_id  = var.media_datastore
  content_types = length(var.images) > 0 ? toset([for i in values(var.images) : i.content_type]) : toset(["import"])
  observed      = var.media_observed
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
    # A file on media is retired explicitly (`tofu state rm`, retired-images.yaml), never as a side effect of a plan.
    prevent_destroy = true
    precondition {
      condition     = module.media_on_download_node.available
      error_message = module.media_on_download_node.message
    }
  }
}
