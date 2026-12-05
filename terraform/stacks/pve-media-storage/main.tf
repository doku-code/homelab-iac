# The definition of the shared installation media storage `media` (TASK-067), and nothing else.
#
# The definition is written once by root on a node (`pvesm add nfs media …`, printed by `make pve-media-storage-command`
# from media-storage.json) and then imported here (`make pve-media-storage-import`), so Git holds what the cluster
# runs. This root never writes: its plans may only show no change (scripts/tofu-plan-policy.py --no-change); a change
# of the definition is made by root with `pvesm set` and reconciled the same way.
#
# Reading a storage definition (GET /storage/{storage}) needs Datastore.Allocate on /storage/media, more than the
# steady automation token holds; plans of this root are therefore a controlled operation with a temporary grant
# (docs/guides/proxmox-installation-media.md). In steady state the definition is compared read-only by
# `make media-audit` (Datastore.Audit).
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  # The single source of the definition: this root, the pvesm command and the read-only drift check all read it.
  media = jsondecode(file("${path.module}/media-storage.json"))
}

resource "proxmox_storage_nfs" "media" {
  id      = local.media.id
  server  = local.media.server
  export  = local.media.export
  options = local.media.options
  content = toset(local.media.content)
  nodes   = toset(local.media.nodes)

  lifecycle {
    # Guests' CD-ROMs and templates point at it; and this root only imports, never deletes.
    prevent_destroy = true
    precondition {
      condition     = local.media.type == "nfs" && length(setsubtract(toset(local.media.content), ["iso", "vztmpl", "import"])) == 0
      error_message = "media-storage.json: an NFS storage with content among iso, vztmpl, import only (no guest disks, backups or snippets)."
    }
  }
}
