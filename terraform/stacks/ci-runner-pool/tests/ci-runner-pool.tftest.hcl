# Mocked plans only: no credentials, no network to Proxmox. The runs prove the pool's placement and size, the
# inventory the playbook and the agents read, and that the root refuses an allocation outside the runner block.
mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  runners = {
    "ci-runner-02" = { node = "pve-lab", vm_id = 304, ipv4 = "192.168.0.34/24", cores = 4, memory = 5120, disk_gb = 48 }
  }
  image_id       = "local:import/20261201-debian-13-genericcloud-amd64.qcow2"
  ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyForTestsOnlyMockKeyForTestsOnly test@example.invalid"
}

run "ci_runner_02_on_pve_lab" {
  command = plan

  assert {
    condition = (
      module.runner["ci-runner-02"].vm.node_name == "pve-lab" &&
      module.runner["ci-runner-02"].vm.vm_id == 304 &&
      module.runner["ci-runner-02"].vm.name == "ci-runner-02"
    )
    error_message = "ci-runner-02 is VM 304 on pve-lab."
  }

  assert {
    condition = (
      module.runner["ci-runner-02"].vm.cpu[0].cores == 4 &&
      module.runner["ci-runner-02"].vm.memory[0].dedicated == 5120 &&
      module.runner["ci-runner-02"].vm.disk[0].size == 48 &&
      module.runner["ci-runner-02"].vm.disk[0].datastore_id == "local-lvm" &&
      module.runner["ci-runner-02"].vm.disk[0].discard == "on" &&
      module.runner["ci-runner-02"].vm.disk[0].import_from == "local:import/20261201-debian-13-genericcloud-amd64.qcow2"
    )
    error_message = "ADR-025 size: 4 cores, 5 GiB (2 slots), 48 GB on pve-lab's NVMe thin pool, TRIM passed through, from the existing image."
  }

  assert {
    condition = (
      module.runner["ci-runner-02"].vm.started && module.runner["ci-runner-02"].vm.on_boot &&
      contains(module.runner["ci-runner-02"].vm.tags, "ci-runner") &&
      strcontains(module.runner["ci-runner-02"].vm.description, "no infrastructure or publication credential")
    )
    error_message = "A pool runner starts with its node, carries the ci-runner tag and says what it must never hold."
  }

  assert {
    condition = (
      module.runner["ci-runner-02"].vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.34/24" &&
      module.runner["ci-runner-02"].vm.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      module.runner["ci-runner-02"].vm.initialization[0].dns[0].servers[0] == "192.168.0.20" &&
      module.runner["ci-runner-02"].vm.initialization[0].user_account[0].username == "debian" &&
      module.runner["ci-runner-02"].vm.network_device[0].bridge == "vmbr0"
    )
    error_message = "Static .34 on vmbr0 behind 192.168.0.1, the LAN resolver (git.doku-lab.net), user debian."
  }

  assert {
    condition = output.ansible_inventory == {
      all = { children = { ci_runner = { hosts = { "ci-runner-02" = {
        ansible_host               = "192.168.0.34"
        ansible_user               = "debian"
        ansible_python_interpreter = "/usr/bin/python3"
        proxmox_node               = "pve-lab"
        vm_id                      = 304
      } } } } }
    }
    error_message = "The inventory holds the pool runner in group ci_runner, the playbook's group, with its bare address."
  }
}

run "the_repository_key_by_default" {
  command = plan
  variables {
    ssh_public_key = null
  }
  assert {
    condition     = startswith(module.runner["ci-runner-02"].vm.initialization[0].user_account[0].keys[0], "ssh-ed25519 ")
    error_message = "Without a key the workstation's public key from keys/ is used."
  }
}

run "second_runner_in_the_block" {
  command = plan
  variables {
    runners = {
      "ci-runner-02" = { node = "pve-lab", vm_id = 304, ipv4 = "192.168.0.34/24", cores = 4, memory = 5120, disk_gb = 48 }
      "ci-runner-03" = { node = "pve-core", vm_id = 305, ipv4 = "192.168.0.35/24", cores = 2, memory = 4096, disk_gb = 32 }
    }
  }
  assert {
    condition = (
      length(output.ansible_inventory.all.children.ci_runner.hosts) == 2 &&
      output.addresses == { "ci-runner-02" = "192.168.0.34", "ci-runner-03" = "192.168.0.35" } &&
      module.runner["ci-runner-03"].vm.vm_id == 305
    )
    error_message = "Capacity expansion is one more entry: ci-runner-03 at 305/.35."
  }
}

run "rejects_ci_runner_01" {
  command = plan
  variables {
    runners = { "ci-runner-01" = { node = "pve-lab", vm_id = 303, ipv4 = "192.168.0.33/24", cores = 4, memory = 5120, disk_gb = 48 } }
  }
  expect_failures = [var.runners]
}

run "rejects_the_vmid_of_another_name" {
  command = plan
  variables {
    runners = { "ci-runner-02" = { node = "pve-lab", vm_id = 305, ipv4 = "192.168.0.34/24", cores = 4, memory = 5120, disk_gb = 48 } }
  }
  expect_failures = [var.runners]
}

run "rejects_the_address_of_another_name" {
  command = plan
  variables {
    runners = { "ci-runner-02" = { node = "pve-lab", vm_id = 304, ipv4 = "192.168.0.32/24", cores = 4, memory = 5120, disk_gb = 48 } }
  }
  expect_failures = [var.runners]
}

run "rejects_the_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_another_node" {
  command = plan
  variables {
    runners = { "ci-runner-02" = { node = "pve", vm_id = 304, ipv4 = "192.168.0.34/24", cores = 4, memory = 5120, disk_gb = 48 } }
  }
  expect_failures = [var.runners]
}

run "rejects_small_sizes" {
  command = plan
  variables {
    runners = { "ci-runner-02" = { node = "pve-lab", vm_id = 304, ipv4 = "192.168.0.34/24", cores = 1, memory = 2048, disk_gb = 16 } }
  }
  expect_failures = [var.runners]
}

run "rejects_memory_outside_whole_gib" {
  command = plan
  variables {
    runners = { "ci-runner-02" = { node = "pve-lab", vm_id = 304, ipv4 = "192.168.0.34/24", cores = 4, memory = 6000, disk_gb = 48 } }
  }
  expect_failures = [var.runners]
}

run "rejects_another_image" {
  command = plan
  variables {
    image_id = "local:import/debian-12-genericcloud-amd64.qcow2"
  }
  expect_failures = [var.image_id]
}

run "core_vms_on_pve_core" {
  command = plan
  variables {
    runners = {
      "ci-runner-02" = { node = "pve-core", vm_id = 304, ipv4 = "192.168.0.34/24", cores = 4, memory = 5120, disk_gb = 48 }
    }
    disk_datastore = "core-vms"
  }
  assert {
    condition     = module.runner["ci-runner-02"].vm.disk[0].datastore_id == "core-vms" && module.runner["ci-runner-02"].vm.initialization[0].datastore_id == "core-vms"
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
