mock_provider "proxmox" {
  # No VM on the node: every run is a creation unless it says otherwise.
  mock_data "proxmox_virtual_environment_vms" {
    defaults = { vms = [] }
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  profile          = { node = "pve-core", vm_id = 390, name = "home-assistant-01", ipv4 = "192.168.0.91/24", cores = 2, memory = 4096, disk_gb = 64 }
  haos_version     = "18.4"
  # What a healthy pve-core reports (a mocked provider cannot fill the data source's list).
  media_observed = [{ id = "media", active = true, shared = true, content_types = ["iso", "vztmpl", "import"] }]
}

run "appliance_contract" {
  command = plan
  assert {
    condition = (
      proxmox_virtual_environment_vm.home_assistant.node_name == "pve-core" &&
      proxmox_virtual_environment_vm.home_assistant.disk[0].datastore_id == "core-vms" &&
      proxmox_virtual_environment_vm.home_assistant.efi_disk[0].datastore_id == "core-vms" &&
      proxmox_virtual_environment_vm.home_assistant.vm_id == 390 &&
      proxmox_virtual_environment_vm.home_assistant.bios == "ovmf" &&
      proxmox_virtual_environment_vm.home_assistant.machine == "q35" &&
      proxmox_virtual_environment_vm.home_assistant.scsi_hardware == "virtio-scsi-single" &&
      proxmox_virtual_environment_vm.home_assistant.on_boot &&
      proxmox_virtual_environment_vm.home_assistant.protection &&
      proxmox_virtual_environment_vm.home_assistant.agent[0].enabled &&
      proxmox_virtual_environment_vm.home_assistant.efi_disk[0].pre_enrolled_keys == false &&
      proxmox_virtual_environment_vm.home_assistant.memory[0].dedicated == 4096 &&
      proxmox_virtual_environment_vm.home_assistant.memory[0].floating == 0 &&
      proxmox_virtual_environment_vm.home_assistant.cpu[0].cores == 2 &&
      proxmox_virtual_environment_vm.home_assistant.disk[0].size == 64 &&
      proxmox_virtual_environment_vm.home_assistant.disk[0].import_from == "media:import/haos_ova-18.4.qcow2" &&
      proxmox_virtual_environment_vm.home_assistant.network_device[0].model == "virtio" &&
      proxmox_virtual_environment_vm.home_assistant.network_device[0].firewall == false &&
      length(proxmox_virtual_environment_vm.home_assistant.initialization) == 0 &&
      output.url == "http://192.168.0.91:8123" &&
      output.ansible_inventory.all.children.home_assistant.hosts["home-assistant-01"].vm_id == 390
    )
    error_message = "home-assistant-01 is VM 390 on pve-core (core-vms): UEFI without Secure Boot, q35, 2 cores, 4 GiB without ballooning, 64 GiB from the pinned image, unfiltered virtio port, no cloud-init."
  }
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_another_host_and_other_ranges" {
  command = plan
  variables {
    profile = { node = "pve-lab", vm_id = 370, name = "home-assistant-01", ipv4 = "192.168.0.90/24", cores = 1, memory = 1024, disk_gb = 16 }
  }
  expect_failures = [var.profile]
}

# The hosts it left: pve-management on 2026-12-14 (WP #594), pve-infra on 2026-12-30 (#1100).
run "rejects_the_former_host" {
  command = plan
  variables {
    profile = { node = "pve-management", vm_id = 390, name = "home-assistant-01", ipv4 = "192.168.0.91/24", cores = 2, memory = 4096, disk_gb = 64 }
  }
  expect_failures = [var.profile]
}

run "rejects_pve_infra_and_its_storage" {
  command = plan
  variables {
    profile        = { node = "pve-infra", vm_id = 390, name = "home-assistant-01", ipv4 = "192.168.0.91/24", cores = 2, memory = 4096, disk_gb = 64 }
    disk_datastore = "local-lvm"
  }
  expect_failures = [var.profile, var.disk_datastore]
}

run "rejects_a_development_build" {
  command = plan
  variables {
    haos_version = "18.5.rc1"
  }
  expect_failures = [var.haos_version]
}

run "rejects_node_local_image_storage" {
  command = plan
  variables {
    media_datastore = "local"
  }
  expect_failures = [var.media_datastore]
}

# Creating the VM (none with its ID on the node) needs media: no fallback to local.
run "refuses_to_create_when_media_is_unusable" {
  command = plan
  variables {
    media_observed = [{ id = "media", active = false, shared = true, content_types = ["import"] }]
  }
  expect_failures = [proxmox_virtual_environment_vm.home_assistant]
}

# The VM exists (NAS down, or the token lacks Datastore.Audit): a change to the running hub can still be planned.
run "existing_vm_plans_with_media_unusable" {
  command = plan
  variables {
    media_observed = [{ id = "media", active = false, shared = true, content_types = ["import"] }]
    profile        = { node = "pve-core", vm_id = 390, name = "home-assistant-01", ipv4 = "192.168.0.91/24", cores = 4, memory = 6144, disk_gb = 64 }
  }
  override_data {
    target = data.proxmox_virtual_environment_vms.existing
    values = {
      vms = [{ name = "home-assistant-01", node_name = "pve-core", status = "running", tags = ["home-assistant", "terraform"], template = false, vm_id = 390 }]
    }
  }
  assert {
    condition     = local.vm_exists && proxmox_virtual_environment_vm.home_assistant.memory[0].dedicated == 6144
    error_message = "An existing VM plans its change even when media is unusable."
  }
}

# Another VM on the node does not count as this one.
run "another_vm_on_the_node_is_not_this_one" {
  command = plan
  variables {
    media_observed = [{ id = "media", active = false, shared = true, content_types = ["import"] }]
  }
  override_data {
    target = data.proxmox_virtual_environment_vms.existing
    values = {
      vms = [{ name = "infra-edge-02", node_name = "pve-core", status = "running", tags = [], template = false, vm_id = 373 }]
    }
  }
  expect_failures = [proxmox_virtual_environment_vm.home_assistant]
}
