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
  disk_datastore   = "mgmt-vms"
  container        = { node = "pve-management", vm_id = 309, name = "mgmt-vault-01", ipv4 = "192.168.0.31/24", cores = 1, memory = 512, swap = 256, disk_gb = 6 }
  template = {
    url    = "http://download.proxmox.com/images/system/debian-13-standard_13.6-1_amd64.tar.zst"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_container_for_the_password_manager" {
  command = plan
  assert {
    condition = (
      module.vault.container.vm_id == 309 &&
      module.vault.container.node_name == "pve-management" &&
      module.vault.container.disk[0].datastore_id == "mgmt-vms" &&
      module.vault.container.unprivileged &&
      module.vault.container.start_on_boot &&
      module.vault.container.features[0].nesting &&
      !module.vault.container.network_interface[0].firewall &&
      module.vault.container.initialization[0].hostname == "mgmt-vault-01" &&
      proxmox_download_file.template.file_name == "vault-debian-13-standard_13.6-1_amd64.tar.zst" &&
      output.ansible_inventory.all.children.vaultwarden.hosts["mgmt-vault-01"].ansible_host == "192.168.0.31"
    )
    error_message = "mgmt-vault-01 is the unprivileged container 309 at .31 on pve-management (mgmt-vms), started at boot, from this root's own template copy."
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
    container      = { node = "pve-compute", vm_id = 309, name = "mgmt-vault-01", ipv4 = "192.168.0.31/24", cores = 1, memory = 512, swap = 256, disk_gb = 6 }
    disk_datastore = "lab-vms"
  }
  assert {
    condition     = module.vault.container.disk[0].datastore_id == "lab-vms"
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

run "rejects_mgmt_vms_outside_pve_management" {
  command = plan
  variables {
    container = { node = "pve-compute", vm_id = 309, name = "mgmt-vault-01", ipv4 = "192.168.0.31/24", cores = 1, memory = 512, swap = 256, disk_gb = 6 }
  }
  expect_failures = [var.disk_datastore]
}

run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      module.vault.container.tags == tolist(["terraform", "vault"]) &&
      module.vault.container.description == "mgmt-vault-01: Vaultwarden, the password manager (homelab-iac terraform/stacks/vaultwarden, ADR-020). The vault is in the shared PostgreSQL; signing key and attachments on its disk." &&
      module.vault.container.started &&
      module.vault.container.cpu[0].cores == 1 &&
      module.vault.container.memory[0].dedicated == 512 && module.vault.container.memory[0].swap == 256 &&
      module.vault.container.disk[0].size == 6 &&
      module.vault.container.network_interface[0].name == "eth0" &&
      module.vault.container.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.31/24" &&
      module.vault.container.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      startswith(module.vault.container.initialization[0].user_account[0].keys[0], "ssh-ed25519 ") &&
      module.vault.container.operating_system[0].template_file_id == "local:vztmpl/vault-debian-13-standard_13.6-1_amd64.tar.zst" &&
      module.vault.container.operating_system[0].type == "debian"
    )
    error_message = "The module call must render every argument the former inline Vaultwarden container set (no plan change on the move)."
  }
}
