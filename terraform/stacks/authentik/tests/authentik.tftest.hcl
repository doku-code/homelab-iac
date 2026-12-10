mock_provider "proxmox" {}

override_resource {
  target = proxmox_download_file.debian
  values = {
    id = "local:import/identity-debian-13-genericcloud-amd64-20261116-2664.qcow2"
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  vm               = { node = "pve-lab", vm_id = 354, name = "infra-identity-01", ipv4 = "192.168.0.54/24", cores = 2, memory = 4096, os_disk_gb = 20 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_vm_for_single_sign_on" {
  command = plan
  assert {
    condition = (
      module.identity.vm.name == "infra-identity-01" &&
      module.identity.vm.vm_id == 354 &&
      module.identity.vm.node_name == "pve-lab" &&
      module.identity.vm.on_boot &&
      !module.identity.vm.network_device[0].firewall &&
      module.identity.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.54/24" &&
      proxmox_download_file.debian.file_name == "identity-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.authentik.hosts["infra-identity-01"].ansible_host == "192.168.0.54" &&
      output.ansible_inventory.all.children.authentik.hosts["infra-identity-01"].ansible_user == "debian"
    )
    error_message = "infra-identity-01 is VM 354 at .54, started at boot, without the Proxmox firewall bridge, from this root's own image copy."
  }
}

run "rejects_another_address_or_a_small_vm" {
  command = plan
  variables {
    vm = { node = "pve-lab", vm_id = 355, name = "authentik", ipv4 = "192.168.0.45/24", cores = 1, memory = 1024, os_disk_gb = 8 }
  }
  expect_failures = [var.vm]
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

# WP #353: the module renders what the former inline resource set, so the move plans no change of the guest.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      toset(module.identity.vm.tags) == toset(["identity", "terraform"]) &&
      module.identity.vm.description == "Authentik, single sign-on (homelab-iac terraform/stacks/authentik, ADR-020). Rebuildable from Git; its database is on the shared PostgreSQL." &&
      module.identity.vm.started && module.identity.vm.on_boot &&
      module.identity.vm.agent[0].timeout == "2m" &&
      module.identity.vm.cpu[0].type == "x86-64-v2-AES" &&
      length(module.identity.vm.disk) == 1 && module.identity.vm.disk[0].discard == "on" && module.identity.vm.disk[0].ssd && module.identity.vm.disk[0].iothread &&
      !module.identity.vm.network_device[0].firewall && module.identity.vm.network_device[0].queues == 0
    )
    error_message = "The module call must render every argument the former inline VM set (no plan change on the move)."
  }
}
