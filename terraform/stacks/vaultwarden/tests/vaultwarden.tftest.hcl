mock_provider "proxmox" {}

override_resource {
  target = proxmox_download_file.template
  values = {
    id = "local:vztmpl/vault-debian-13-standard_13.6-1_amd64.tar.zst"
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  container        = { node = "pve-compute", vm_id = 309, name = "mgmt-vault-01", ipv4 = "192.168.0.31/24", cores = 1, memory = 512, swap = 256, disk_gb = 6 }
  template = {
    url    = "http://download.proxmox.com/images/system/debian-13-standard_13.6-1_amd64.tar.zst"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_container_for_the_password_manager" {
  command = plan
  assert {
    condition = (
      proxmox_virtual_environment_container.vault.vm_id == 309 &&
      proxmox_virtual_environment_container.vault.node_name == "pve-compute" &&
      proxmox_virtual_environment_container.vault.unprivileged &&
      proxmox_virtual_environment_container.vault.start_on_boot &&
      proxmox_virtual_environment_container.vault.features[0].nesting &&
      !proxmox_virtual_environment_container.vault.network_interface[0].firewall &&
      proxmox_virtual_environment_container.vault.initialization[0].hostname == "mgmt-vault-01" &&
      proxmox_download_file.template.file_name == "vault-debian-13-standard_13.6-1_amd64.tar.zst" &&
      output.ansible_inventory.all.children.vaultwarden.hosts["mgmt-vault-01"].ansible_host == "192.168.0.31"
    )
    error_message = "mgmt-vault-01 is the unprivileged container 309 at .31, started at boot, from this root's own template copy."
  }
}

run "rejects_another_address_or_name" {
  command = plan
  variables {
    container = { node = "pve-compute", vm_id = 310, name = "vaultwarden", ipv4 = "192.168.0.45/24", cores = 1, memory = 256, swap = 0, disk_gb = 2 }
  }
  expect_failures = [var.container]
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
    condition     = proxmox_virtual_environment_container.vault.disk[0].datastore_id == "lab-vms"
    error_message = "The root filesystem follows var.disk_datastore."
  }
}

run "rejects_core_vms_outside_pve_core" {
  command = plan
  variables {
    disk_datastore = "core-vms"
  }
  expect_failures = [var.disk_datastore]
}
