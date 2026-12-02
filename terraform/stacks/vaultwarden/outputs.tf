output "addresses" {
  value = { (var.container.name) = split("/", var.container.ipv4)[0] }
}

# Consumed by `make vaultwarden-configure` and `make vaultwarden-hostkeys` (written to .local/, never committed).
output "ansible_inventory" {
  value = {
    all = {
      children = {
        vaultwarden = {
          hosts = {
            (var.container.name) = {
              ansible_host               = split("/", var.container.ipv4)[0]
              ansible_user               = "root"
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = var.container.node
              vm_id                      = var.container.vm_id
            }
          }
        }
      }
    }
  }
}
