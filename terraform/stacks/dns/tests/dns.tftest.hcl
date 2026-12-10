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
      module.dns["dns-01"].vm.node_name == "pve-infra" &&
      module.dns["dns-01"].vm.vm_id == 370 &&
      module.dns["dns-01"].vm.on_boot &&
      length(module.dns["dns-01"].vm.disk) == 1 &&
      module.dns["dns-01"].vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.70/24" &&
      module.dns["dns-01"].vm.initialization[0].dns[0].servers[0] == "9.9.9.9" &&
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
      length(module.dns) == 2 &&
      module.dns["dns-02"].vm.node_name == "pve-lab" &&
      module.dns["dns-02"].vm.vm_id == 371 &&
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
      module.dns["dns-01"].vm.disk[0].datastore_id == "core-vms" &&
      module.dns["dns-01"].vm.initialization[0].datastore_id == "core-vms" &&
      module.dns["dns-02"].vm.disk[0].datastore_id == "local-lvm" &&
      module.dns["dns-02"].vm.initialization[0].datastore_id == "local-lvm"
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

# WP #353: the module renders what the former inline resource set, so the move plans no change of the guests.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      toset(module.dns["dns-01"].vm.tags) == toset(["dns", "terraform"]) &&
      module.dns["dns-01"].vm.description == "AdGuard Home, LAN DNS (homelab-iac terraform/stacks/dns, TASK-022). Rebuildable from Git." &&
      module.dns["dns-01"].vm.started && module.dns["dns-01"].vm.on_boot &&
      module.dns["dns-01"].vm.agent[0].timeout == "2m" &&
      module.dns["dns-01"].vm.cpu[0].type == "x86-64-v2-AES" &&
      module.dns["dns-01"].vm.disk[0].discard == "on" && module.dns["dns-01"].vm.disk[0].ssd && module.dns["dns-01"].vm.disk[0].iothread &&
      module.dns["dns-01"].vm.network_device[0].firewall && module.dns["dns-01"].vm.network_device[0].queues == 0 &&
      module.dns["dns-01"].vm.initialization[0].user_account[0].username == "debian"
    )
    error_message = "The module call must render every argument the former inline DNS VM set (no plan change on the move)."
  }
}
