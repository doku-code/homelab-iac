# Mocked plans only: no credentials, no network to Proxmox. The runs prove the plan shape the orchestrator's guard
# (plan_violations in scripts/disposable-vm.py) accepts, the inventory output it reads, and that the root refuses
# every input outside the slot table on its own.
mock_provider "proxmox" {}

variables {
  name           = "lab-disp-02"
  vmid           = 902
  address        = "192.168.0.242"
  node           = "pve-lab"
  size           = "small"
  lease_id       = "0f3c2a9e-test-lease"
  image_id       = "media:import/20261201-debian-13-genericcloud-amd64.qcow2"
  ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyForTestsOnlyMockKeyForTestsOnly test@example.invalid"
}

run "small_plan_matches_the_lease" {
  command = plan

  assert {
    condition = (
      module.vm.vm.node_name == "pve-lab" &&
      module.vm.vm.vm_id == 902 &&
      module.vm.vm.name == "lab-disp-02"
    )
    error_message = "Placement must be the lease's: pve-lab, its VMID and its name."
  }

  assert {
    condition     = contains(module.vm.vm.tags, "disposable")
    error_message = "The VM must carry the disposable tag the down guard looks for."
  }

  assert {
    condition     = module.vm.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.242/24"
    error_message = "The lease address must be in initialization.ip_config, normalised to /24."
  }

  assert {
    condition = (
      module.vm.vm.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      module.vm.vm.initialization[0].user_account[0].username == "debian" &&
      module.vm.vm.network_device[0].bridge == "vmbr0"
    )
    error_message = "The VM must sit on vmbr0 behind 192.168.0.1 with user debian."
  }

  assert {
    condition = (
      module.vm.vm.cpu[0].cores == 1 &&
      module.vm.vm.memory[0].dedicated == 1024 &&
      module.vm.vm.disk[0].size == 8 &&
      module.vm.vm.disk[0].import_from == "media:import/20261201-debian-13-genericcloud-amd64.qcow2" &&
      module.vm.vm.disk[0].datastore_id == "local-lvm"
    )
    error_message = "small is 1 core, 1 GiB and an 8 GB disk imported from the existing image on local-lvm."
  }

  assert {
    condition     = module.vm.vm.started && !module.vm.vm.on_boot
    error_message = "The VM starts once (the orchestrator verifies it running) and never on boot."
  }

  assert {
    condition     = length(module.vm.vm.serial_device) == 1 && module.vm.vm.serial_device[0].device == "socket"
    error_message = "The VM must have one serial device, or serial-getty@ttyS0 restarts every 10 seconds on it."
  }

  assert {
    condition = output.ansible_inventory == {
      all = { children = { disposable = { hosts = { "lab-disp-02" = {
        ansible_host               = "192.168.0.242"
        ansible_user               = "debian"
        ansible_python_interpreter = "/usr/bin/python3"
        proxmox_node               = "pve-lab"
        vm_id                      = 902
      } } } } }
    }
    error_message = "ansible_inventory must hold exactly the leased host with its bare address."
  }

}

# The up guard and the down guard (on the live VM) look for the lease id in the description.
run "description_carries_the_lease_id" {
  command = plan

  assert {
    condition     = strcontains(module.vm.vm.description, "lease 0f3c2a9e-test-lease")
    error_message = "The planned VM description must contain the lease id."
  }
}

run "medium_with_cidr_address" {
  command = plan

  variables {
    name    = "lab-disp-04"
    vmid    = 904
    address = "192.168.0.244/24"
    size    = "medium"
  }

  assert {
    condition = (
      module.vm.vm.cpu[0].cores == 2 && module.vm.vm.memory[0].dedicated == 2048 && module.vm.vm.disk[0].size == 16 &&
      module.vm.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.244/24" &&
      output.ansible_inventory.all.children.disposable.hosts["lab-disp-04"].ansible_host == "192.168.0.244"
    )
    error_message = "medium is 2 cores, 2 GiB, 16 GB; an address given with /24 stays host/24 and bare in the inventory."
  }
}

run "rejects_name_outside_the_slots" {
  command = plan
  variables {
    name = "lab-disp-05"
  }
  expect_failures = [var.name]
}

run "rejects_vmid_outside_the_range" {
  command = plan
  variables {
    vmid = 905
  }
  expect_failures = [var.vmid]
}

run "rejects_vmid_of_another_slot" {
  command = plan
  variables {
    vmid = 901
  }
  expect_failures = [var.vmid]
}

run "rejects_address_outside_the_slots" {
  command = plan
  variables {
    address = "192.168.0.240"
  }
  expect_failures = [var.address]
}

run "rejects_other_prefix" {
  command = plan
  variables {
    address = "192.168.0.242/16"
  }
  expect_failures = [var.address]
}

run "rejects_address_of_another_slot" {
  command = plan
  variables {
    address = "192.168.0.241"
  }
  expect_failures = [var.address]
}

run "rejects_other_node" {
  command = plan
  variables {
    node = "pve-core"
  }
  expect_failures = [var.node]
}

run "rejects_other_size" {
  command = plan
  variables {
    size = "large"
  }
  expect_failures = [var.size]
}

run "rejects_empty_lease_id" {
  command = plan
  variables {
    lease_id = ""
  }
  expect_failures = [var.lease_id]
}

run "rejects_too_long_lease_id" {
  command = plan
  variables {
    lease_id = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0"
  }
  expect_failures = [var.lease_id]
}

run "rejects_lease_id_with_invalid_characters" {
  command = plan
  variables {
    lease_id = "0f3c2a9e lease\"; x"
  }
  expect_failures = [var.lease_id]
}

run "rejects_other_image" {
  command = plan
  variables {
    image_id = "local:import/debian-12-genericcloud-amd64.qcow2"
  }
  expect_failures = [var.image_id]
}

run "rejects_non_ed25519_key" {
  command = plan
  variables {
    ssh_public_key = "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ test@example.invalid"
  }
  expect_failures = [var.ssh_public_key]
}

run "rejects_private_key" {
  command = plan
  variables {
    ssh_public_key = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----"
  }
  expect_failures = [var.ssh_public_key]
}

run "rejects_two_key_lines" {
  command = plan
  variables {
    ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyForTestsOnly a@example.invalid\nssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyForTestsOnly b@example.invalid"
  }
  expect_failures = [var.ssh_public_key]
}

# TASK-067: new VMs come from media:import (the orchestrator's preflight refuses local:import for `up`); the root still
# accepts the stored tfvars of a lease created before, so `down` can plan its destroy.
run "accepts_a_lease_created_before_the_media_storage" {
  command = plan
  variables {
    image_id = "local:import/20261201-debian-13-genericcloud-amd64.qcow2"
  }
  assert {
    condition     = module.vm.vm.disk[0].import_from == "local:import/20261201-debian-13-genericcloud-amd64.qcow2"
    error_message = "An old lease's tfvars must still plan, so its VM can be destroyed."
  }
}

run "rejects_a_node_local_media_datastore" {
  command = plan
  variables {
    media_datastore = "local"
    image_id        = "local:import/20261201-debian-13-genericcloud-amd64.qcow2"
  }
  expect_failures = [var.media_datastore]
}

# The standard machine renders what it rendered before the machine input: SeaBIOS, the OS disk only, no EFI disk.
run "standard_machine_is_unchanged" {
  command = plan

  assert {
    condition = (
      module.vm.vm.bios == "seabios" && length(module.vm.vm.efi_disk) == 0 &&
      length(module.vm.vm.disk) == 1 && module.vm.vm.disk[0].interface == "scsi0"
    )
    error_message = "standard is SeaBIOS with the OS disk only."
  }
}

# live-discovery (#1107 step 3): UEFI, an EFI disk without enrolled keys, the old disk on scsi1 and the stick on scsi2.
run "live_discovery_machine" {
  command = plan
  variables {
    size    = "medium"
    machine = "live-discovery"
  }

  assert {
    condition = (
      module.vm.vm.bios == "ovmf" && length(module.vm.vm.efi_disk) == 1 &&
      module.vm.vm.efi_disk[0].datastore_id == "local-lvm" && !module.vm.vm.efi_disk[0].pre_enrolled_keys
    )
    error_message = "live-discovery is UEFI with an EFI disk on local-lvm and no enrolled keys."
  }

  assert {
    condition = (
      [for d in module.vm.vm.disk : [d.interface, d.size, d.datastore_id]] ==
      [["scsi0", 16, "local-lvm"], ["scsi1", 8, "local-lvm"], ["scsi2", 1, "local-lvm"]]
    )
    error_message = "live-discovery has the 16 GB OS disk, an 8 GB old disk on scsi1 and a 1 GB stick on scsi2, all on local-lvm."
  }

  assert {
    condition     = length(module.vm.vm.serial_device) == 1 && module.vm.vm.started && !module.vm.vm.on_boot
    error_message = "live-discovery keeps the serial device (the run's console) and starts as any disposable VM."
  }
}

# installer (#1107 step 3): UEFI as live-discovery, 4 GiB, the 32 GB target on scsi1 and the 4 GB kept disk on scsi2.
run "installer_machine" {
  command = plan
  variables {
    size    = "medium"
    machine = "installer"
  }

  assert {
    condition = (
      module.vm.vm.bios == "ovmf" && length(module.vm.vm.efi_disk) == 1 &&
      module.vm.vm.efi_disk[0].datastore_id == "local-lvm" && !module.vm.vm.efi_disk[0].pre_enrolled_keys
    )
    error_message = "installer is UEFI with an EFI disk on local-lvm and no enrolled keys."
  }

  assert {
    condition = (
      [for d in module.vm.vm.disk : [d.interface, d.size, d.datastore_id]] ==
      [["scsi0", 16, "local-lvm"], ["scsi1", 32, "local-lvm"], ["scsi2", 4, "local-lvm"]]
    )
    error_message = "installer has the 16 GB OS disk, a 32 GB target on scsi1 and a 4 GB kept disk on scsi2, all on local-lvm."
  }

  assert {
    condition     = module.vm.vm.memory[0].dedicated == 4096 && module.vm.vm.cpu[0].cores == 2
    error_message = "installer has 2 cores and 4 GiB (the Proxmox VE installer runs in memory)."
  }

  assert {
    condition     = length(module.vm.vm.serial_device) == 1 && module.vm.vm.started && !module.vm.vm.on_boot
    error_message = "installer keeps the serial device and starts as any disposable VM."
  }
}

# single-stick (#1236): the installer's shape with 6 GiB (the Proxmox VE installer image is held in memory).
run "single_stick_machine" {
  command = plan
  variables {
    size    = "medium"
    machine = "single-stick"
  }

  assert {
    condition = (
      module.vm.vm.bios == "ovmf" && length(module.vm.vm.efi_disk) == 1 &&
      module.vm.vm.efi_disk[0].datastore_id == "local-lvm" && !module.vm.vm.efi_disk[0].pre_enrolled_keys
    )
    error_message = "single-stick is UEFI with an EFI disk on local-lvm and no enrolled keys (Secure Boot off)."
  }

  assert {
    condition = (
      [for d in module.vm.vm.disk : [d.interface, d.size, d.datastore_id]] ==
      [["scsi0", 16, "local-lvm"], ["scsi1", 32, "local-lvm"], ["scsi2", 4, "local-lvm"]]
    )
    error_message = "single-stick has the installer's disks."
  }

  assert {
    condition     = module.vm.vm.memory[0].dedicated == 6144 && module.vm.vm.cpu[0].cores == 2
    error_message = "single-stick has 2 cores and 6 GiB."
  }

  assert {
    condition     = length(module.vm.vm.serial_device) == 1 && module.vm.vm.started && !module.vm.vm.on_boot
    error_message = "single-stick keeps the serial device and starts as any disposable VM."
  }
}

run "medium_keeps_its_memory" {
  command = plan
  variables {
    size    = "medium"
    machine = "live-discovery"
  }

  assert {
    condition     = module.vm.vm.memory[0].dedicated == 2048
    error_message = "only the installer and single-stick machines change the memory of their size."
  }
}

run "rejects_other_machine" {
  command = plan
  variables {
    machine = "netboot"
  }
  expect_failures = [var.machine]
}

run "rejects_small_live_discovery" {
  command = plan
  variables {
    machine = "live-discovery"
  }
  expect_failures = [var.machine]
}

run "rejects_small_installer" {
  command = plan
  variables {
    machine = "installer"
  }
  expect_failures = [var.machine]
}

run "rejects_small_single_stick" {
  command = plan
  variables {
    machine = "single-stick"
  }
  expect_failures = [var.machine]
}
