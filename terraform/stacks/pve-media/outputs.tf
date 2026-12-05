# Volume IDs the consumers put in import_from, template_file_id or a CD-ROM's file_id (by key of var.images).
output "volumes" {
  value = { for k, f in proxmox_download_file.image : k => "${f.datastore_id}:${f.content_type}/${f.file_name}" }
}
