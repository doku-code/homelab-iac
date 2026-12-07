mock_provider "proxmox" {
  mock_resource "proxmox_download_file" {
    defaults = {
      id = "mock-images:import/dns-debian-13-genericcloud-amd64-20261116-2664.qcow2"
    }
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  profile          = { node = "pve-infra", vm_id = 370, name = "dns-01", ipv4 = "192.168.0.70/24", cores = 1, memory = 1024, os_disk_gb = 10 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  ssh_public_key = null
}

run "dns_vm_contract" {
  command = plan
  assert {
    condition = (
      proxmox_virtual_environment_vm.dns["dns-01"].node_name == "pve-infra" &&
      proxmox_virtual_environment_vm.dns["dns-01"].vm_id == 370 &&
      proxmox_virtual_environment_vm.dns["dns-01"].on_boot &&
      length(proxmox_virtual_environment_vm.dns["dns-01"].disk) == 1 &&
      proxmox_virtual_environment_vm.dns["dns-01"].initialization[0].ip_config[0].ipv4[0].address == "192.168.0.70/24" &&
      proxmox_virtual_environment_vm.dns["dns-01"].initialization[0].dns[0].servers[0] == "9.9.9.9" &&
      proxmox_download_file.debian["pve-infra"].file_name == "dns-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.dns.hosts["dns-01"].ansible_host == "192.168.0.70"
    )
    error_message = "dns-01 is VM 370 on pve-infra at .70 with its own image copy and public resolvers for itself."
  }
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_the_service_address_and_other_ranges" {
  command = plan
  variables {
    profile = { node = "pve-management", vm_id = 200, name = "dns-01", ipv4 = "192.168.0.20/24", cores = 1, memory = 512, os_disk_gb = 8 }
  }
  expect_failures = [var.profile]
}

run "standby_on_another_host" {
  command = plan
  variables {
    standby = { node = "pve-lab", vm_id = 371, name = "dns-02", ipv4 = "192.168.0.71/24", cores = 1, memory = 1024, os_disk_gb = 10 }
  }
  assert {
    condition = (
      length(proxmox_virtual_environment_vm.dns) == 2 &&
      proxmox_virtual_environment_vm.dns["dns-02"].node_name == "pve-lab" &&
      proxmox_virtual_environment_vm.dns["dns-02"].vm_id == 371 &&
      length(proxmox_download_file.debian) == 2 &&
      output.ansible_inventory.all.children.dns.hosts["dns-01"].adguard_vrrp_priority > output.ansible_inventory.all.children.dns.hosts["dns-02"].adguard_vrrp_priority &&
      output.addresses["dns-02"] == "192.168.0.71"
    )
    error_message = "The standby is a second VM on another host, with a lower priority for the shared address."
  }
}

run "rejects_a_standby_on_the_same_host" {
  command = plan
  variables {
    standby = { node = "pve-infra", vm_id = 371, name = "dns-02", ipv4 = "192.168.0.71/24", cores = 1, memory = 1024, os_disk_gb = 10 }
  }
  expect_failures = [var.standby]
}

run "each_vm_names_its_own_disk_datastore" {
  command = plan
  variables {
    profile = { node = "pve-core", vm_id = 370, name = "dns-01", ipv4 = "192.168.0.70/24", cores = 1, memory = 1024, os_disk_gb = 16, disk_datastore = "core-vms" }
    standby = { node = "pve-lab", vm_id = 371, name = "dns-02", ipv4 = "192.168.0.71/24", cores = 1, memory = 1024, os_disk_gb = 16 }
  }
  assert {
    condition = (
      proxmox_virtual_environment_vm.dns["dns-01"].disk[0].datastore_id == "core-vms" &&
      proxmox_virtual_environment_vm.dns["dns-01"].initialization[0].datastore_id == "core-vms" &&
      proxmox_virtual_environment_vm.dns["dns-02"].disk[0].datastore_id == "local-lvm" &&
      proxmox_virtual_environment_vm.dns["dns-02"].initialization[0].datastore_id == "local-lvm"
    )
    error_message = "A VM's own disk_datastore holds its disk and cloud-init drive; the other keeps var.disk_datastore."
  }
}

run "rejects_core_vms_outside_pve_core" {
  command = plan
  variables {
    profile = { node = "pve-lab", vm_id = 370, name = "dns-01", ipv4 = "192.168.0.70/24", cores = 1, memory = 1024, os_disk_gb = 16, disk_datastore = "core-vms" }
  }
  expect_failures = [var.profile]
}

run "rejects_a_standby_on_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    standby = { node = "pve-lab", vm_id = 371, name = "dns-02", ipv4 = "192.168.0.71/24", cores = 1, memory = 1024, os_disk_gb = 16, disk_datastore = "lab-vms" }
  }
  expect_failures = [var.standby]
}
