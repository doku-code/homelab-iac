output "available" {
  description = "True when the storage is active, shared and has every requested content type on the node. The caller turns false into an error (a resource precondition with `message`): never into a fallback."
  value       = local.available
}

output "id" {
  description = "The datastore ID to put in volume IDs (<id>:<content>/<file>)."
  value       = var.datastore_id
}

output "message" {
  description = "Why the storage is not usable, for the caller's precondition."
  value       = "Storage ${var.datastore_id} is not usable on ${var.node_name}: it must be active, shared and hold ${join(", ", sort(var.content_types))}. No fallback to node-local storage. Check the NAS (192.168.0.13), `pvesm status --storage ${var.datastore_id}` on ${var.node_name}, and that the API token has Datastore.Audit on /storage/${var.datastore_id}."
}
