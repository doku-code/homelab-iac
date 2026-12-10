mock_provider "proxmox" {
  mock_resource "proxmox_download_file" {
    defaults = {
      id = "mock-images:import/ci-runner-debian-13-genericcloud-amd64-20261116-2664.qcow2"
    }
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  profile          = { node = "pve-core", vm_id = 303, name = "ci-runner-01", ipv4 = "192.168.0.33/24", cores = 4, memory = 6144, os_disk_gb = 48 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  ssh_public_key = null
}

run "runner_vm_contract" {
  command = plan
  assert {
    condition = (
      module.runner.vm.node_name == "pve-core" &&
      module.runner.vm.vm_id == 303 &&
      module.runner.vm.name == "ci-runner-01" &&
      module.runner.vm.on_boot &&
      module.runner.vm.disk[0].size == 48 &&
      module.runner.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.33/24" &&
      module.runner.vm.initialization[0].dns[0].servers[0] == "192.168.0.20" &&
      proxmox_download_file.debian.file_name == "ci-runner-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.ci_runner.hosts["ci-runner-01"].ansible_host == "192.168.0.33"
    )
    error_message = "ci-runner-01 is VM 303 on pve-core at .33 with its own image copy and the LAN resolver."
  }
}

# WP #350: the module renders exactly what the former inline resource proxmox_virtual_environment_vm.runner set, so the
# move (main.tf `moved`) plans no change of the guest.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      module.runner.vm.description == "Forgejo Actions validation runner (homelab-iac terraform/stacks/ci-runner, TASK-033). Holds no infrastructure credentials. Rebuildable from Git." &&
      toset(module.runner.vm.tags) == toset(["ci-runner", "terraform"]) &&
      module.runner.vm.started && module.runner.vm.on_boot && !module.runner.vm.reboot_after_update &&
      module.runner.vm.machine == "q35" && module.runner.vm.scsi_hardware == "virtio-scsi-single" &&
      module.runner.vm.boot_order == tolist(["scsi0"]) &&
      module.runner.vm.agent[0].enabled && module.runner.vm.agent[0].timeout == "2m" &&
      module.runner.vm.cpu[0].cores == 4 && module.runner.vm.cpu[0].type == "x86-64-v2-AES" &&
      module.runner.vm.memory[0].dedicated == 6144 &&
      length(module.runner.vm.disk) == 1 &&
      module.runner.vm.disk[0].interface == "scsi0" &&
      module.runner.vm.disk[0].datastore_id == "local-lvm" &&
      module.runner.vm.disk[0].import_from == "mock-images:import/ci-runner-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      module.runner.vm.disk[0].discard == "on" && module.runner.vm.disk[0].ssd && module.runner.vm.disk[0].iothread &&
      length(module.runner.vm.network_device) == 1 &&
      module.runner.vm.network_device[0].bridge == "vmbr0" && module.runner.vm.network_device[0].model == "virtio" &&
      module.runner.vm.network_device[0].firewall &&
      module.runner.vm.initialization[0].datastore_id == "local-lvm" &&
      module.runner.vm.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      module.runner.vm.initialization[0].user_account[0].username == "debian" &&
      startswith(module.runner.vm.initialization[0].user_account[0].keys[0], "ssh-ed25519 ") &&
      module.runner.vm.operating_system[0].type == "l26"
    )
    error_message = "The module call must render every argument the former inline ci-runner VM set (no plan change on the move)."
  }
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_the_deployment_runner_allocation_and_small_sizes" {
  command = plan
  variables {
    profile = { node = "pve-core", vm_id = 302, name = "ci-runner-01", ipv4 = "192.168.0.32/24", cores = 1, memory = 2048, os_disk_gb = 16 }
  }
  expect_failures = [var.profile]
}

run "lab_vms_on_pve_compute" {
  command = plan
  variables {
    profile        = { node = "pve-compute", vm_id = 303, name = "ci-runner-01", ipv4 = "192.168.0.33/24", cores = 4, memory = 6144, os_disk_gb = 48 }
    disk_datastore = "lab-vms"
  }
  assert {
    condition     = module.runner.vm.disk[0].datastore_id == "lab-vms" && module.runner.vm.initialization[0].datastore_id == "lab-vms"
    error_message = "The runner's disk and cloud-init drive follow var.disk_datastore."
  }
}

run "rejects_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    disk_datastore = "lab-vms"
  }
  expect_failures = [var.disk_datastore]
}
