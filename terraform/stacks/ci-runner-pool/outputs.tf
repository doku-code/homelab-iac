output "addresses" {
  description = "Runner name -> bare address."
  value       = { for name, runner in var.runners : name => split("/", runner.ipv4)[0] }
}

# Consumed by `make ci-runner-pool-configure`, `make ci-runner-pool-hostkeys`, `make observability-agents` and
# scripts/netbox-sync.py (written to .local/, never committed). Same group as ci-runner-01: one playbook for the pool.
output "ansible_inventory" {
  description = "Ansible inventory of the pool runners, group ci_runner."
  value = {
    all = {
      children = {
        ci_runner = {
          hosts = {
            for name, runner in var.runners : name => {
              ansible_host               = split("/", runner.ipv4)[0]
              ansible_user               = "debian"
              ansible_python_interpreter = "/usr/bin/python3"
              proxmox_node               = runner.node
              vm_id                      = runner.vm_id
            }
          }
        }
      }
    }
  }
}

output "vm" {
  description = "Runner name -> the proxmox_virtual_environment_vm object, as the module's vm output."
  # The object holds the provider's sensitive cloud-init attributes, so a root output must be marked.
  value     = { for name, runner in module.runner : name => runner.vm }
  sensitive = true
}
