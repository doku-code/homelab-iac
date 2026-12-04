# Read by the orchestrator after apply (`tofu output -json ansible_inventory`): exactly the leased host.
output "ansible_inventory" {
  description = "Ansible inventory with the one disposable host; ansible_host is the bare address."
  value = {
    all = {
      children = {
        disposable = {
          hosts = {
            (var.name) = {
              ansible_host               = split("/", local.address)[0]
              ansible_user               = "debian"
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = var.node
              vm_id                      = var.vmid
            }
          }
        }
      }
    }
  }
}

output "vm" {
  description = "The proxmox_virtual_environment_vm object, as the module's vm output."
  # The object holds the provider's sensitive cloud-init attributes (user_account password), so a root output must
  # be marked; `tofu output -json vm` still prints it. The orchestrator reads only ansible_inventory.
  value     = module.vm.vm
  sensitive = true
}
