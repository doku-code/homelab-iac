output "addresses" {
  value = { (var.vm.name) = split("/", var.vm.ipv4)[0] }
}

# Consumed by `make provisioning-configure` and `make provisioning-hostkeys` (written to .local/, never committed).
output "ansible_inventory" {
  value = {
    all = {
      children = {
        provisioning = {
          hosts = {
            (var.vm.name) = {
              ansible_host               = split("/", var.vm.ipv4)[0]
              ansible_user               = var.admin_username
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = var.vm.node
              vm_id                      = var.vm.vm_id
            }
          }
        }
      }
    }
  }
}
