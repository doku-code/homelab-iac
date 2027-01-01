mock_provider "proxmox" {}

override_resource {
  target = proxmox_download_file.debian
  values = {
    id = "local:import/provisioning-debian-13-genericcloud-amd64-20261116-2664.qcow2"
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  vm               = { node = "pve-core", vm_id = 357, name = "infra-provisioning-01", ipv4 = "192.168.0.57/24", cores = 2, memory = 2048, os_disk_gb = 16 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_vm_for_network_boot" {
  command = plan
  assert {
    condition = (
      module.provisioning.vm.name == "infra-provisioning-01" &&
      module.provisioning.vm.vm_id == 357 &&
      module.provisioning.vm.node_name == "pve-core" &&
      module.provisioning.vm.on_boot &&
      !module.provisioning.vm.network_device[0].firewall &&
      module.provisioning.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.57/24" &&
      proxmox_download_file.debian.file_name == "provisioning-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.provisioning.hosts["infra-provisioning-01"].ansible_host == "192.168.0.57" &&
      output.ansible_inventory.all.children.provisioning.hosts["infra-provisioning-01"].ansible_user == "debian"
    )
    error_message = "infra-provisioning-01 is VM 357 at .57, started at boot, without the Proxmox firewall bridge, from this root's own image copy."
  }
}

run "rejects_another_address_or_a_small_vm" {
  command = plan
  variables {
    vm = { node = "pve-lab", vm_id = 355, name = "netboot", ipv4 = "192.168.0.45/24", cores = 1, memory = 512, os_disk_gb = 8 }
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
