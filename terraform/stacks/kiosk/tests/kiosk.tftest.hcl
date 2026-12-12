# Mocked plans only: no credentials, no network to Proxmox. The runs prove the guest's placement and size, the
# allocation's bounds, that with the defaults the VM is given nothing of its host (v1.4.0's resource: SeaBIOS, no EFI
# disk, vga, hostpci, usb or hook), and that the second stage plans the module's v1.5.0 passthrough arguments.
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
      length(module.guest.vm.efi_disk) == 0 &&
      length(module.guest.vm.vga) == 0 &&
      module.guest.vm.bios == "seabios" &&
      module.guest.vm.hook_script_file_id == null &&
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

# The second stage: applied to a stopped VM, every passthrough value through the module's v1.5.0 inputs.
run "the_passthrough_stage" {
  command = plan
  variables {
    started         = false
    firmware        = "ovmf"
    display_mapping = "kiosk-display"
    # The output the role drives (#538).
    display_connector = "DP-2"
    hook_script       = "local:snippets/kiosk-display.sh"
    touch_mappings    = ["kiosk-hid", "kiosk-touch"]
  }

  assert {
    condition = (
      !module.guest.vm.started &&
      module.guest.vm.bios == "ovmf" &&
      module.guest.vm.efi_disk[0].datastore_id == "local-lvm" &&
      !module.guest.vm.efi_disk[0].pre_enrolled_keys &&
      module.guest.vm.efi_disk[0].type == "4m" &&
      module.guest.vm.machine == "q35"
    )
    error_message = "UEFI with its EFI vars disk on the VM's datastore, no pre-enrolled keys, q35, applied stopped."
  }

  assert {
    condition = (
      length(module.guest.vm.hostpci) == 2 &&
      module.guest.vm.hostpci[0].device == "hostpci0" &&
      module.guest.vm.hostpci[0].mapping == "kiosk-display" &&
      module.guest.vm.hostpci[0].pcie &&
      module.guest.vm.hostpci[0].rom_file == "kiosk-680m-vbios.rom" &&
      !module.guest.vm.hostpci[0].xvga &&
      module.guest.vm.hostpci[1].device == "hostpci1" &&
      module.guest.vm.hostpci[1].mapping == "kiosk-display-audio" &&
      module.guest.vm.hostpci[1].pcie &&
      module.guest.vm.hostpci[1].rom_file == null
    )
    error_message = "Function 0 with the ROM, then its audio function, both by mapping and PCIe; never the slot, no xvga."
  }

  assert {
    condition = (
      length(module.guest.vm.vga) == 1 && module.guest.vm.vga[0].type == "std" &&
      length(module.guest.vm.usb) == 2 &&
      module.guest.vm.usb[0].mapping == "kiosk-hid" && module.guest.vm.usb[1].mapping == "kiosk-touch" &&
      module.guest.vm.hook_script_file_id == "local:snippets/kiosk-display.sh"
    )
    error_message = "The virtual display kept beside the adapter, the touch screen and the display's HID by mapping, the hand-over hook."
  }
}

# What the role is told (#538): with the adapter, passthrough and its connector; without, the virtual display and no
# connector. Nothing is passed with -e by hand.
run "the_passthrough_inventory" {
  command = plan
  variables {
    display_mapping   = "kiosk-display"
    display_connector = "DP-2"
    hook_script       = "local:snippets/kiosk-display.sh"
  }

  assert {
    condition = (
      output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"].kiosk_display == "passthrough" &&
      output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"].kiosk_connector == "DP-2" &&
      output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"].ansible_host == "192.168.0.56"
    )
    error_message = "With the adapter the inventory carries kiosk_display passthrough and kiosk_connector."
  }
}

run "the_virtual_inventory" {
  command = plan

  assert {
    condition = (
      output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"].kiosk_display == "virtual" &&
      !contains(keys(output.ansible_inventory.all.children.kiosk.hosts["infra-kiosk-01"]), "kiosk_connector")
    )
    error_message = "Without the adapter: kiosk_display virtual, no kiosk_connector."
  }
}

run "the_display_needs_the_hook" {
  command = plan
  variables {
    display_mapping   = "kiosk-display"
    display_connector = "DP-2"
  }
  expect_failures = [terraform_data.display_needs_hook]
}

run "the_display_needs_its_connector" {
  command = plan
  variables {
    display_mapping = "kiosk-display"
    hook_script     = "local:snippets/kiosk-display.sh"
  }
  expect_failures = [terraform_data.display_needs_hook]
}

run "a_connector_is_a_name" {
  command = plan
  variables {
    display_connector = "DP 2; rm"
  }
  expect_failures = [var.display_connector]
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

# Each part alone plans only its own arguments.
run "touch_devices_alone" {
  command = plan
  variables {
    touch_mappings = ["kiosk-touch"]
  }

  assert {
    condition     = length(module.guest.vm.usb) == 1 && length(module.guest.vm.hostpci) == 0 && length(module.guest.vm.vga) == 0 && module.guest.vm.bios == "seabios"
    error_message = "A touch mapping alone adds one usb block and nothing else."
  }
}

run "uefi_alone" {
  command = plan
  variables {
    firmware = "ovmf"
  }

  assert {
    condition     = module.guest.vm.bios == "ovmf" && length(module.guest.vm.efi_disk) == 1 && length(module.guest.vm.hostpci) == 0 && length(module.guest.vm.vga) == 0
    error_message = "ovmf alone adds the EFI disk and nothing else."
  }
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
