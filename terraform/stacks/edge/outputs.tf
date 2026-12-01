output "addresses" {
  value = merge({ for name, c in var.containers : name => split("/", c.ipv4)[0] }, { shared = var.service_address })
}

# Consumed by `make edge-configure`, `make edge-hostkeys` and `make edge-status` (written to .local/, never
# committed). The first container in name order has the higher priority for the shared address.
output "ansible_inventory" {
  value = {
    all = {
      children = {
        edge = {
          hosts = {
            for name, c in var.containers : name => {
              ansible_host               = split("/", c.ipv4)[0]
              ansible_user               = "root"
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = c.node
              vm_id                      = c.vm_id
              edge_service_address       = var.service_address
              edge_vrrp_priority         = name == sort(keys(var.containers))[0] ? 150 : 100
            }
          }
        }
      }
    }
  }
}
