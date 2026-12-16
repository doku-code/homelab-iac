mock_provider "proxmox" {
  mock_resource "proxmox_download_file" {
    defaults = {
      id = "mock-images:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    }
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  nodes = {
    "k3s-server-01" = { node = "pve-lab", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 6, memory = 12288, disk_gb = 64 }
  }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  ssh_public_key = null # explicit: a local terraform.tfvars must not change the tests
}

run "first_server_contract" {
  command = plan
  assert {
    condition = (
      module.node["k3s-server-01"].vm.node_name == "pve-lab" &&
      module.node["k3s-server-01"].vm.vm_id == 310 &&
      module.node["k3s-server-01"].vm.started &&
      module.node["k3s-server-01"].vm.on_boot &&
      module.node["k3s-server-01"].vm.cpu[0].cores == 6 &&
      module.node["k3s-server-01"].vm.memory[0].dedicated == 12288 &&
      module.node["k3s-server-01"].vm.disk[0].size == 64 &&
      module.node["k3s-server-01"].vm.disk[0].import_from == "mock-images:import/debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      module.node["k3s-server-01"].vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.40/24" &&
      startswith(module.node["k3s-server-01"].vm.initialization[0].user_account[0].keys[0], "ssh-ed25519 ") &&
      contains(module.node["k3s-server-01"].vm.tags, "k3s-server") &&
      length(proxmox_download_file.debian) == 1
    )
    error_message = "The first k3s server must be VM 310 on pve-lab, 6 vCPU / 12 GiB / 64 GiB, .40, workstation key."
  }
  assert {
    condition     = output.api_endpoint == "https://192.168.0.40:6443" && output.ansible_inventory.all.children.k3s_cluster.vars.k3s_init_node == "k3s-server-01"
    error_message = "The API endpoint and the cluster-init node come from the first server."
  }
}

run "one_image_per_proxmox_node" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-lab", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 6, memory = 12288, disk_gb = 64 }
      "k3s-server-02" = { node = "pve-core", vm_id = 311, role = "server", ipv4 = "192.168.0.41/24", cores = 4, memory = 8192, disk_gb = 64 }
      "k3s-agent-01"  = { node = "pve-lab", vm_id = 320, role = "agent", ipv4 = "192.168.0.42/24", cores = 2, memory = 4096, disk_gb = 32 }
    }
  }
  assert {
    condition     = length(proxmox_download_file.debian) == 2 && output.ansible_inventory.all.children.k3s_cluster.vars.k3s_init_node == "k3s-server-01"
    error_message = "Each hosting Proxmox node gets one image; the first server by name initialises etcd."
  }
  assert {
    condition = (
      proxmox_download_file.debian["pve-lab"].file_name == "debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      proxmox_download_file.debian["pve-core"].file_name == "k3s-debian-13-genericcloud-amd64-20261116-2664.qcow2"
    )
    error_message = "pve-lab keeps the image name of the running first server; other nodes get this root's own prefixed copy."
  }
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_foreign_node_dhcp_range_and_ci_vmids" {
  command = plan
  variables {
    nodes = {
      "bad" = { node = "pve-old", vm_id = 9901, role = "server", ipv4 = "192.168.0.150/24", cores = 1, memory = 1024, disk_gb = 8 }
    }
  }
  expect_failures = [var.nodes]
}

run "rejects_a_node_outside_doku_lab" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-old", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 4, memory = 8192, disk_gb = 64 }
    }
  }
  expect_failures = [var.nodes]
}

# WP #594: k3s-server-01 runs on pve-management since 2026-12-15, on mgmt-vms, and keeps x86-64-v3 (AVX2 there).
run "server_on_pve_management_with_mgmt_vms" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-management", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 6, memory = 8192, disk_gb = 64, cpu_type = "x86-64-v3", nic_queues = 6, nic_firewall = false, disk_datastore = "mgmt-vms" }
      "k3s-server-02" = { node = "pve-core", vm_id = 311, role = "server", ipv4 = "192.168.0.41/24", cores = 4, memory = 12288, disk_gb = 64, cpu_type = "x86-64-v3", nic_queues = 4, nic_firewall = false, disk_datastore = "core-vms" }
    }
  }
  assert {
    condition = (
      module.node["k3s-server-01"].vm.node_name == "pve-management" &&
      module.node["k3s-server-01"].vm.cpu[0].type == "x86-64-v3" &&
      module.node["k3s-server-01"].vm.disk[0].datastore_id == "mgmt-vms" &&
      module.node["k3s-server-01"].vm.initialization[0].datastore_id == "mgmt-vms" &&
      proxmox_download_file.debian["pve-management"].file_name == "k3s-debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.k3s_cluster.vars.k3s_init_node == "k3s-server-01"
    )
    error_message = "k3s-server-01 on pve-management: x86-64-v3, disk and cloud-init drive on mgmt-vms, this root's prefixed image copy."
  }
}

run "rejects_mgmt_vms_outside_pve_management" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-compute", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 4, memory = 8192, disk_gb = 64, disk_datastore = "mgmt-vms" }
    }
  }
  expect_failures = [var.nodes]
}

run "requires_a_server" {
  command = plan
  variables {
    nodes = {
      "k3s-agent-01" = { node = "pve-lab", vm_id = 320, role = "agent", ipv4 = "192.168.0.42/24", cores = 2, memory = 4096, disk_gb = 32 }
    }
  }
  expect_failures = [var.nodes]
}

run "a_node_names_its_own_disk_datastore" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-compute", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 4, memory = 8192, disk_gb = 64, disk_datastore = "lab-vms" }
      "k3s-server-02" = { node = "pve-core", vm_id = 311, role = "server", ipv4 = "192.168.0.41/24", cores = 4, memory = 8192, disk_gb = 64, disk_datastore = "core-vms" }
      "k3s-server-03" = { node = "pve-lab", vm_id = 312, role = "server", ipv4 = "192.168.0.42/24", cores = 4, memory = 6144, disk_gb = 64 }
    }
  }
  assert {
    condition = (
      module.node["k3s-server-01"].vm.disk[0].datastore_id == "lab-vms" &&
      module.node["k3s-server-01"].vm.initialization[0].datastore_id == "lab-vms" &&
      module.node["k3s-server-02"].vm.disk[0].datastore_id == "core-vms" &&
      module.node["k3s-server-02"].vm.initialization[0].datastore_id == "core-vms" &&
      module.node["k3s-server-03"].vm.disk[0].datastore_id == "local-lvm" &&
      module.node["k3s-server-03"].vm.initialization[0].datastore_id == "local-lvm"
    )
    error_message = "A node's own disk_datastore holds its disk and cloud-init drive; the others keep var.disk_datastore."
  }
}

run "rejects_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-lab", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 4, memory = 8192, disk_gb = 64, disk_datastore = "lab-vms" }
    }
  }
  expect_failures = [var.nodes]
}

run "rejects_core_vms_outside_pve_core" {
  command = plan
  variables {
    nodes = {
      "k3s-server-01" = { node = "pve-compute", vm_id = 310, role = "server", ipv4 = "192.168.0.40/24", cores = 4, memory = 8192, disk_gb = 64, disk_datastore = "core-vms" }
    }
  }
  expect_failures = [var.nodes]
}

# WP #353: the module renders what the former inline resource set, so the move plans no change of the guests.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      toset(module.node["k3s-server-01"].vm.tags) == toset(["k3s", "k3s-server", "terraform"]) &&
      module.node["k3s-server-01"].vm.description == "k3s server (homelab-iac terraform/stacks/k3s, M004). Rebuildable: no data on this disk." &&
      module.node["k3s-server-01"].vm.agent[0].timeout == "2m" && module.node["k3s-server-01"].vm.cpu[0].type == "x86-64-v2-AES" &&
      length(module.node["k3s-server-01"].vm.disk) == 1 && module.node["k3s-server-01"].vm.disk[0].discard == "on" && module.node["k3s-server-01"].vm.disk[0].ssd && module.node["k3s-server-01"].vm.disk[0].iothread &&
      module.node["k3s-server-01"].vm.network_device[0].firewall && module.node["k3s-server-01"].vm.network_device[0].queues == 0
    )
    error_message = "The module call must render every argument the former inline k3s VM set (no plan change on the move)."
  }
}
