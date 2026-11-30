output "address" {
  value = split("/", var.profile.ipv4)[0]
}

output "url" {
  value = "http://${split("/", var.profile.ipv4)[0]}:8123"
}

# Consumed by `make home-assistant-network` and by the NetBox reconciliation (scripts/netbox-sync.py). Not an
# Ansible target: Home Assistant OS has no SSH user and is not configured by Ansible.
output "ansible_inventory" {
  value = {
    all = {
      children = {
        home_assistant = {
          hosts = {
            (var.profile.name) = {
              ansible_host = split("/", var.profile.ipv4)[0]
              proxmox_node = var.profile.node
              vm_id        = var.profile.vm_id
            }
          }
        }
      }
    }
  }
}

output "network" {
  value = {
    node    = var.profile.node
    vm_id   = var.profile.vm_id
    ipv4    = var.profile.ipv4
    gateway = var.gateway
    dns     = var.dns_servers
  }
}
