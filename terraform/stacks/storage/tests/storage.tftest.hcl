mock_provider "proxmox" {
  mock_resource "proxmox_download_file" {
    defaults = {
      id = "mock-images:import/debian.qcow2"
    }
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  profile          = { node = "pve-core", vm_id = 350, name = "storage-01", ipv4 = "192.168.0.50/24", cores = 2, memory = 2048, os_disk_gb = 16, data_disk_gb = 300 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  ssh_public_key = null
}

run "storage_vm_contract" {
  command = plan
  assert {
    condition = (
      module.storage.vm.node_name == "pve-core" && module.storage.vm.vm_id == 350 &&
      module.storage.vm.started && module.storage.vm.on_boot &&
      length(module.storage.vm.disk) == 2 &&
      module.storage.vm.disk[0].interface == "scsi0" && module.storage.vm.disk[0].size == 16 &&
      module.storage.vm.disk[1].interface == "scsi1" && module.storage.vm.disk[1].size == 300 &&
      module.storage.vm.disk[1].discard == "on" &&
      output.address == "192.168.0.50"
    )
    error_message = "storage-01 is VM 350 on pve-core with a 16 GiB OS disk and a separate 300 GiB data disk."
  }
}

run "accepts_pve_compute_and_its_second_disk" {
  command = plan
  variables {
    profile        = { node = "pve-compute", vm_id = 350, name = "storage-01", ipv4 = "192.168.0.50/24", cores = 2, memory = 2048, os_disk_gb = 16, data_disk_gb = 300 }
    disk_datastore = "lab-vms"
  }
  assert {
    condition = (
      module.storage.vm.node_name == "pve-compute" &&
      alltrue([for d in module.storage.vm.disk : d.datastore_id == "lab-vms"]) &&
      module.storage.vm.initialization[0].datastore_id == "lab-vms"
    )
    error_message = "On pve-compute both disks and the cloud-init drive are on lab-vms."
  }
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_other_nodes_ranges_and_oversized_disks" {
  command = plan
  variables {
    profile = { node = "pve-lab", vm_id = 310, name = "x", ipv4 = "192.168.0.40/24", cores = 2, memory = 2048, os_disk_gb = 16, data_disk_gb = 900 }
  }
  expect_failures = [var.profile]
}

run "rejects_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    disk_datastore = "lab-vms"
  }
  expect_failures = [var.disk_datastore]
}

# WP #353: the module renders what the former inline resource set, so the move plans no change of the guest.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      toset(module.storage.vm.tags) == toset(["storage", "terraform"]) &&
      module.storage.vm.description == "Shared NFS storage for k3s user data (homelab-iac terraform/stacks/storage, M006). Holds data: never recreate." &&
      module.storage.vm.agent[0].timeout == "2m" && module.storage.vm.cpu[0].type == "x86-64-v3" &&
      module.storage.vm.disk[0].discard == "on" && module.storage.vm.disk[0].ssd && module.storage.vm.disk[0].iothread &&
      module.storage.vm.disk[1].file_format == "raw" && module.storage.vm.disk[1].datastore_id == "local-lvm" &&
      module.storage.vm.disk[1].ssd && module.storage.vm.disk[1].iothread &&
      !module.storage.vm.network_device[0].firewall && module.storage.vm.network_device[0].queues == 2
    )
    error_message = "The module call must render every argument the former inline storage VM set (no plan change on the move)."
  }
}
