output "address" {
  description = "The guest's IPv4 address (no prefix)."
  value       = split("/", var.ipv4)[0]
}

# Consumed by `make validation-guest-configure`, `make validation-guest-hostkeys` and scripts/netbox-sync.py (written
# to .local/, never committed).
output "ansible_inventory" {
  description = "Inventory of ansible/playbooks/configure-validation-guest.yml, group validation_guest."
  value = {
    all = {
      children = {
        validation_guest = {
          hosts = {
            (var.name) = {
              ansible_host               = split("/", var.ipv4)[0]
              ansible_user               = "debian"
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = var.node
              vm_id                      = var.vm_id
            }
          }
        }
      }
    }
  }
}

output "vm" {
  description = "The proxmox_virtual_environment_vm object, as the module's vm output."
  # The object holds the provider's sensitive cloud-init attributes, so a root output must be marked.
  value     = module.guest.vm
  sensitive = true
}
