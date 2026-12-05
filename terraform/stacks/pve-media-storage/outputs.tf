output "storage" {
  value = {
    id      = proxmox_storage_nfs.media.id
    server  = proxmox_storage_nfs.media.server
    export  = proxmox_storage_nfs.media.export
    options = proxmox_storage_nfs.media.options
    content = sort(tolist(proxmox_storage_nfs.media.content))
    nodes   = sort(tolist(proxmox_storage_nfs.media.nodes))
  }
}
