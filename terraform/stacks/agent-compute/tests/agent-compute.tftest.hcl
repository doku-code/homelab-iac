mock_provider "proxmox" {}

override_resource {
  target = proxmox_download_file.ubuntu
  values = {
    id = "local:import/agent-compute-20261212-ubuntu-26.04-server-cloudimg-amd64.qcow2"
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  available_mib    = 16384
  image = {
    url    = "https://cloud-images.ubuntu.com/releases/resolute/release-20261212/ubuntu-26.04-server-cloudimg-amd64.img"
    sha256 = "3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0"
  }
}

run "one_headless_vm_as_the_operator_asked" {
  command = plan
  assert {
    condition = (
      module.agent_compute.vm.name == "agent-compute-01" &&
      module.agent_compute.vm.vm_id == 300 &&
      module.agent_compute.vm.node_name == "pve-compute" &&
      module.agent_compute.vm.cpu[0].cores == 16 &&
      module.agent_compute.vm.memory[0].dedicated == 8192 &&
      module.agent_compute.vm.disk[0].size == 96 &&
      module.agent_compute.vm.disk[0].datastore_id == "lab-vms" &&
      module.agent_compute.vm.disk[0].discard == "on" &&
      module.agent_compute.vm.initialization[0].datastore_id == "lab-vms" &&
      module.agent_compute.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.30/24" &&
      module.agent_compute.vm.initialization[0].user_account[0].username == "ubuntu" &&
      module.agent_compute.vm.started && module.agent_compute.vm.on_boot &&
      !module.agent_compute.vm.network_device[0].firewall &&
      contains(module.agent_compute.vm.tags, "agent-compute")
    )
    error_message = "agent-compute-01 is VM 300 at .30 on pve-compute (lab-vms), 16 vCPU, 8192 MiB, 96 GB with TRIM, user ubuntu, started at boot."
  }
}

run "own_copy_of_the_verified_ubuntu_image" {
  command = plan
  assert {
    condition = (
      proxmox_download_file.ubuntu.node_name == "pve-compute" &&
      proxmox_download_file.ubuntu.content_type == "import" &&
      proxmox_download_file.ubuntu.file_name == "agent-compute-20261212-ubuntu-26.04-server-cloudimg-amd64.qcow2" &&
      proxmox_download_file.ubuntu.checksum_algorithm == "sha256" &&
      proxmox_download_file.ubuntu.checksum == "3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0" &&
      !proxmox_download_file.ubuntu.overwrite
    )
    error_message = "The root downloads its own dated, checksummed copy of the image, named .qcow2 for Proxmox's import content."
  }
}

run "inventory_for_the_playbook" {
  command = plan
  assert {
    condition = (
      output.address == "192.168.0.30" &&
      output.ansible_inventory.all.children.agent_compute.hosts["agent-compute-01"].ansible_host == "192.168.0.30" &&
      output.ansible_inventory.all.children.agent_compute.hosts["agent-compute-01"].ansible_user == "ubuntu" &&
      output.ansible_inventory.all.children.agent_compute.hosts["agent-compute-01"].proxmox_node == "pve-compute" &&
      output.ansible_inventory.all.children.agent_compute.hosts["agent-compute-01"].vm_id == 300
    )
    error_message = "The inventory output names the group agent_compute, the address and the admin user the playbook uses."
  }
}

run "a_later_resize_is_a_new_plan" {
  command = plan
  variables {
    memory_mib = 12288
    disk_gb    = 128
  }
  assert {
    condition     = module.agent_compute.vm.memory[0].dedicated == 12288 && module.agent_compute.vm.disk[0].size == 128
    error_message = "Memory is raised to one of the chosen sizes, the disk grows."
  }
}

run "refuses_overcommitting_pve_compute" {
  command = plan
  variables {
    available_mib = 10240
  }
  expect_failures = [var.memory_mib]
}

# A later raise while the VM runs: MemAvailable no longer includes its 8 GiB, only the 4 GiB added count.
run "a_raise_counts_only_the_increase" {
  command = plan
  variables {
    memory_mib         = 12288
    running_memory_mib = 8192
    available_mib      = 7200
  }
}

run "the_same_raise_counted_whole_is_refused" {
  command = plan
  variables {
    memory_mib    = 12288
    available_mib = 7200
  }
  expect_failures = [var.memory_mib]
}

run "refuses_an_unchosen_size" {
  command = plan
  variables {
    memory_mib = 4096
    cores      = 32
    disk_gb    = 64
  }
  expect_failures = [var.memory_mib, var.cores, var.disk_gb]
}

run "refuses_another_slot_or_node" {
  command = plan
  variables {
    vm_id = 306
    ipv4  = "192.168.0.36/24"
    node  = "pve-core"
  }
  expect_failures = [var.vm_id, var.ipv4, var.node]
}

run "refuses_an_undated_or_foreign_image" {
  command = plan
  variables {
    image = {
      url    = "https://cloud-images.ubuntu.com/releases/resolute/release/ubuntu-26.04-server-cloudimg-amd64.img"
      sha256 = "3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0"
    }
  }
  expect_failures = [var.image]
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}
