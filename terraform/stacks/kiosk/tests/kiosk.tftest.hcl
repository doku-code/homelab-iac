# Mocked plans only: no credentials, no network to Proxmox. The runs prove the guest's placement and size, the
# allocation's bounds, that with the defaults the VM is given nothing of its host, and that the second stage is
# refused until the shared module can express it.
mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  vm_id            = 356
  ipv4             = "192.168.0.56/24"
  image_id         = "media:import/debian-13-generic-amd64-20261116-2664.qcow2"
  ssh_public_key   = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyForTestsOnlyMockKeyForTestsOnly test@example.invalid"
}

run "infra_kiosk_01_on_pve_lab" {
  command = plan

  assert {
    condition = (
      module.guest.vm.node_name == "pve-lab" &&
      module.guest.vm.vm_id == 356 &&
      module.guest.vm.name == "infra-kiosk-01" &&
      module.guest.vm.machine == "q35"
    )
    error_message = "infra-kiosk-01 is the proposed VM 356 on pve-lab, q35."
  }

  assert {
    condition = (
      module.guest.vm.cpu[0].cores == 2 &&
      module.guest.vm.memory[0].dedicated == 2048 &&
      module.guest.vm.disk[0].size == 16 &&
      module.guest.vm.disk[0].datastore_id == "local-lvm" &&
      module.guest.vm.disk[0].import_from == "media:import/debian-13-generic-amd64-20261116-2664.qcow2"
    )
    error_message = "Directive AE's size: 2 vCPUs, 2 GiB, 16 GB on local-lvm, from the shared Debian 13 image."
  }

  assert {
    condition = (
      module.guest.vm.started && !module.guest.vm.on_boot &&
      module.guest.vm.agent[0].enabled &&
      length(module.guest.vm.serial_device) == 1 &&
      contains(module.guest.vm.tags, "kiosk")
    )
    error_message = "Created running for the role, never started with its node until validated; guest agent and serial console."
  }

  assert {
    condition = (
      module.guest.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.56/24" &&
      module.guest.vm.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      module.guest.vm.initialization[0].dns[0].servers[0] == "192.168.0.20" &&
      module.guest.vm.initialization[0].user_account[0].username == "debian" &&
      module.guest.vm.network_device[0].bridge == "vmbr0"
    )
    error_message = "The usual network and SSH access: static address, LAN gateway and resolver, user debian, vmbr0."
  }

  # With the defaults the VM's configuration holds no device of any host: no PCI, no USB, the module's firmware.
  assert {
    condition = (
      length(module.guest.vm.hostpci) == 0 &&
      length(module.guest.vm.usb) == 0 &&
      length(output.hardware.hostpci) == 0 &&
      length(output.hardware.usb) == 0 &&
      output.hardware.firmware == "seabios" &&
      output.hardware.hook_script == null
    )
    error_message = "No host-specific identifier while the mappings are null."
  }

  assert {
    condition = (
      output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"].ansible_host == "192.168.0.56" &&
      output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"].proxmox_node == "pve-lab"
    )
    error_message = "The inventory the role reads: group kiosk, the guest's address."
  }
}

# With the hook, only the module's missing inputs refuse the display (tests/kiosk-vm.py checks the two hostpci entries).
run "the_display_waits_for_the_module" {
  command = plan
  variables {
    display_mapping = "kiosk-display"
    hook_script     = "local:snippets/kiosk-display.sh"
  }
  expect_failures = [terraform_data.hardware_stage]
}

run "the_display_needs_the_hook" {
  command = plan
  variables {
    display_mapping = "kiosk-display"
  }
  expect_failures = [terraform_data.hardware_stage, terraform_data.display_needs_hook]
}

run "a_hook_elsewhere_is_refused" {
  command = plan
  variables {
    hook_script = "local:snippets/other.sh"
  }
  expect_failures = [var.hook_script]
}

run "the_cloud_kernel_image_is_refused" {
  command = plan
  variables {
    image_id = "media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"
  }
  expect_failures = [var.image_id]
}

run "the_second_stage_applies_on_a_stopped_vm" {
  command = plan
  variables {
    started = false
  }

  assert {
    condition     = !module.guest.vm.started
    error_message = "started = false keeps the VM stopped for the second stage's apply."
  }
}

run "the_touch_devices_wait_for_the_module" {
  command = plan
  variables {
    touch_mappings = ["kiosk-touch", "kiosk-hid"]
  }
  expect_failures = [terraform_data.hardware_stage]
}

run "uefi_waits_for_the_module" {
  command = plan
  variables {
    firmware = "ovmf"
  }
  expect_failures = [terraform_data.hardware_stage]
}

run "a_host_address_is_not_a_mapping" {
  command = plan
  variables {
    display_mapping = "0000:64:00.0"
  }
  expect_failures = [var.display_mapping]
}

run "a_taken_slot_is_refused" {
  command = plan
  variables {
    vm_id = 355
    ipv4  = "192.168.0.55/24"
  }
  expect_failures = [var.vm_id]
}

run "another_node_is_a_migration" {
  command = plan
  variables {
    node = "pve-core"
  }
  expect_failures = [var.node]
}

run "vmid_and_address_are_one_slot" {
  command = plan
  variables {
    vm_id = 357
    ipv4  = "192.168.0.56/24"
  }
  expect_failures = [var.ipv4]
}
