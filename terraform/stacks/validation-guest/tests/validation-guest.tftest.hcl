# Mocked plans only: no credentials, no network to Proxmox. The runs prove the guest's placement and size, that the
# root refuses to overcommit pve-compute (available_mib), the inventory the playbook reads, and the allocation.
mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  image_id         = "local:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"
  available_mib    = 5939 # the lead's read of 2026-12-08 19:12Z: 5.8 GiB available
  ssh_public_key   = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyForTestsOnlyMockKeyForTestsOnly test@example.invalid"
}

run "validation_01_on_pve_compute" {
  command = plan

  assert {
    condition = (
      module.guest.vm.node_name == "pve-compute" &&
      module.guest.vm.vm_id == 305 &&
      module.guest.vm.name == "validation-01"
    )
    error_message = "validation-01 is VM 305 on pve-compute."
  }

  assert {
    condition = (
      module.guest.vm.cpu[0].cores == 12 &&
      module.guest.vm.memory[0].dedicated == 3500 &&
      module.guest.vm.disk[0].size == 32 &&
      module.guest.vm.disk[0].datastore_id == "lab-vms" &&
      module.guest.vm.initialization[0].datastore_id == "lab-vms" &&
      module.guest.vm.disk[0].discard == "on" &&
      module.guest.vm.disk[0].import_from == "local:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    )
    error_message = "TASK-118 size: 12 vCPUs, 3500 MiB, 32 GB on lab-vms, TRIM passed through, from the existing image."
  }

  assert {
    # The module sets only `dedicated`: no floating (balloon) memory is configured by this root.
    condition     = try(module.guest.vm.memory[0].floating, null) == null || try(module.guest.vm.memory[0].floating, 0) == 0
    error_message = "No ballooning: the root configures no floating memory."
  }

  assert {
    condition = (
      module.guest.vm.started && module.guest.vm.on_boot &&
      contains(module.guest.vm.tags, "validation-guest") &&
      strcontains(module.guest.vm.description, "Holds no credential")
    )
    error_message = "The guest starts with its node, carries its tag and says what it must never hold."
  }

  assert {
    condition = (
      module.guest.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.35/24" &&
      module.guest.vm.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      length(module.guest.vm.initialization[0].dns[0].servers) == 1 &&
      module.guest.vm.initialization[0].dns[0].servers[0] == "192.168.0.20" &&
      module.guest.vm.initialization[0].user_account[0].username == "debian" &&
      module.guest.vm.network_device[0].bridge == "vmbr0"
    )
    error_message = "Static .35 on vmbr0 behind 192.168.0.1, the LAN resolver (git.doku-lab.net), administrative user debian."
  }

  assert {
    condition = output.ansible_inventory == {
      all = { children = { validation_guest = { hosts = { "validation-01" = {
        ansible_host               = "192.168.0.35"
        ansible_user               = "debian"
        ansible_python_interpreter = "/usr/bin/python3"
        proxmox_node               = "pve-compute"
        vm_id                      = 305
      } } } } }
    }
    error_message = "The inventory holds validation-01 in group validation_guest, the playbook's group, with its bare address."
  }

  assert {
    condition     = output.address == "192.168.0.35"
    error_message = "The address output is the bare address."
  }
}

run "the_repository_key_by_default" {
  command = plan
  variables {
    ssh_public_key = null
  }
  assert {
    condition     = startswith(module.guest.vm.initialization[0].user_account[0].keys[0], "ssh-ed25519 ")
    error_message = "Without a key the workstation's public key from keys/ is used for debian."
  }
}

run "fits_exactly" {
  command = plan
  variables {
    available_mib = 4524
  }
  assert {
    condition     = module.guest.vm.memory[0].dedicated == 3500
    error_message = "3500 MiB plus the 1024 MiB reserve fits 4524 MiB available."
  }
}

run "the_smallest_guest" {
  command = plan
  variables {
    memory_mib    = 2560
    available_mib = 3584
  }
  assert {
    condition     = module.guest.vm.memory[0].dedicated == 2560
    error_message = "2560 MiB is the smallest guest the lead may pass."
  }
}

run "refuses_to_overcommit_the_host" {
  command = plan
  variables {
    available_mib = 4523
  }
  expect_failures = [var.memory_mib]
}

run "refuses_less_than_2560" {
  command = plan
  variables {
    memory_mib = 2559
  }
  expect_failures = [var.memory_mib]
}

run "refuses_more_memory_than_available" {
  command = plan
  variables {
    memory_mib = 8192
  }
  expect_failures = [var.memory_mib]
}

run "refuses_a_smaller_reserve" {
  command = plan
  variables {
    host_reserve_mib = 0
    available_mib    = 4096
  }
  expect_failures = [var.host_reserve_mib]
}

run "refuses_another_node" {
  command = plan
  variables {
    node = "pve-core"
  }
  expect_failures = [var.node]
}

run "refuses_the_pool_slot" {
  command = plan
  variables {
    vm_id = 304
    ipv4  = "192.168.0.34/24"
  }
  expect_failures = [var.vm_id, var.ipv4]
}

run "refuses_another_name" {
  command = plan
  variables {
    name = "ci-runner-03"
  }
  expect_failures = [var.name]
}

run "refuses_too_many_cores" {
  command = plan
  variables {
    cores = 32
  }
  expect_failures = [var.cores]
}

run "refuses_a_fraction_of_a_mib" {
  command = plan
  variables {
    memory_mib = 3500.5
  }
  expect_failures = [var.memory_mib]
}

run "refuses_another_datastore" {
  command = plan
  variables {
    disk_datastore = "local-lvm"
  }
  expect_failures = [var.disk_datastore]
}

run "refuses_another_image" {
  command = plan
  variables {
    image_id = "local:import/debian-12-genericcloud-amd64.qcow2"
  }
  expect_failures = [var.image_id]
}

run "refuses_the_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}
