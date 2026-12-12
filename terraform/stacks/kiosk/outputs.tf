output "address" {
  description = "The guest's IPv4 address (no prefix)."
  value       = split("/", var.ipv4)[0]
}

# Consumed by the kiosk role's playbook (#466) and scripts/netbox-sync.py (written to .local/, never committed).
output "ansible_inventory" {
  description = "Inventory of the kiosk's playbook, group kiosk."
  value = {
    all = {
      children = {
        kiosk = {
          hosts = {
            (var.name) = merge({
              ansible_host               = split("/", var.ipv4)[0]
              ansible_user               = "debian"
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = var.node
              vm_id                      = var.vm_id
              # The role's display variables (#538): the adapter passed through, with the output it drives, or the
              # VM's virtual display. Nothing to pass with -e by hand.
              kiosk_display = var.display_mapping == null ? "virtual" : "passthrough"
              }, var.display_connector == null ? {} : {
              kiosk_connector = var.display_connector
            })
          }
        }
      }
    }
  }
}

output "hardware" {
  description = "What the VM is given of its host: nothing ([], [], seabios, no hook) until the second stage."
  value       = local.hardware
}

output "vm" {
  description = "The proxmox_virtual_environment_vm object, as the module's vm output."
  value       = module.guest.vm
  sensitive   = true
}
