output "storage" {
  value = {
    id      = proxmox_storage_nfs.media.id
    server  = proxmox_storage_nfs.media.server
    export  = proxmox_storage_nfs.media.export
    content = sort(tolist(proxmox_storage_nfs.media.content))
    nodes   = sort(tolist(proxmox_storage_nfs.media.nodes))
  }
}

# Volume IDs the consumers put in import_from, template_file_id or a CD-ROM's file_id (by key of var.images).
output "volumes" {
  value = { for k, f in proxmox_download_file.image : k => "${f.datastore_id}:${f.content_type}/${f.file_name}" }
}
