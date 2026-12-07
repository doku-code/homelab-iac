mock_provider "proxmox" {}

override_resource {
  target = proxmox_download_file.debian
  values = {
    id = "local:import/phase-debian-13-genericcloud-amd64-20261116-2664.qcow2"
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  vm               = { node = "pve-compute", vm_id = 308, name = "mgmt-secrets-01", ipv4 = "192.168.0.38/24", cores = 2, memory = 4096, os_disk_gb = 20 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_vm_for_the_secret_store" {
  command = plan
  assert {
    condition = (
      proxmox_virtual_environment_vm.phase.name == "mgmt-secrets-01" &&
      proxmox_virtual_environment_vm.phase.vm_id == 308 &&
      proxmox_virtual_environment_vm.phase.node_name == "pve-compute" &&
      proxmox_virtual_environment_vm.phase.on_boot &&
      !proxmox_virtual_environment_vm.phase.network_device[0].firewall &&
      proxmox_virtual_environment_vm.phase.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.38/24" &&
      proxmox_download_file.debian.file_name == "phase-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.phase.hosts["mgmt-secrets-01"].ansible_host == "192.168.0.38" &&
      output.ansible_inventory.all.children.phase.hosts["mgmt-secrets-01"].ansible_user == "debian"
    )
    error_message = "mgmt-secrets-01 is VM 308 at .38, started at boot, without the Proxmox firewall bridge, from this root's own image copy."
  }
}

run "rejects_another_address_or_a_small_vm" {
  command = plan
  variables {
    vm = { node = "pve-compute", vm_id = 309, name = "phase", ipv4 = "192.168.0.45/24", cores = 1, memory = 1024, os_disk_gb = 8 }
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

run "lab_vms_on_pve_compute" {
  command = plan
  variables {
    disk_datastore = "lab-vms"
  }
  assert {
    condition     = proxmox_virtual_environment_vm.phase.disk[0].datastore_id == "lab-vms" && proxmox_virtual_environment_vm.phase.initialization[0].datastore_id == "lab-vms"
    error_message = "The disk and the cloud-init drive follow var.disk_datastore."
  }
}

run "rejects_core_vms_outside_pve_core" {
  command = plan
  variables {
    disk_datastore = "core-vms"
  }
  expect_failures = [var.disk_datastore]
}
