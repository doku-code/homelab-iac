mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  containers = {
    infra-edge-01 = { node = "pve-compute", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "lab-vms" }
    infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "core-vms" }
  }
  template = {
    url    = "http://download.proxmox.com/images/system/debian-13-standard_13.6-1_amd64.tar.zst"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "a_pair_on_two_nodes" {
  command = plan
  assert {
    condition = (
      length(module.edge) == 2 &&
      alltrue([for m in module.edge : m.container.unprivileged && m.container.start_on_boot && m.container.features[0].nesting && !m.container.network_interface[0].firewall]) &&
      module.edge["infra-edge-01"].container.node_name == "pve-compute" &&
      module.edge["infra-edge-01"].container.disk[0].datastore_id == "lab-vms" &&
      module.edge["infra-edge-02"].container.node_name == "pve-core" &&
      module.edge["infra-edge-02"].container.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.73/24" &&
      alltrue([for m in module.edge : m.container.operating_system[0].template_file_id == "media:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst"])
    )
    error_message = "Two unprivileged containers on two nodes, without the Proxmox firewall bridge, the template from the shared media storage."
  }
  assert {
    condition = (
      output.ansible_inventory.all.children.edge.hosts["infra-edge-01"].edge_vrrp_priority == 150 &&
      output.ansible_inventory.all.children.edge.hosts["infra-edge-02"].edge_vrrp_priority == 100 &&
      output.ansible_inventory.all.children.edge.hosts["infra-edge-02"].ansible_host == "192.168.0.73" &&
      output.ansible_inventory.all.children.edge.hosts["infra-edge-01"].edge_service_address == "192.168.0.21" &&
      output.addresses.shared == "192.168.0.21"
    )
    error_message = "The first container has the higher priority; both know the shared address."
  }
}

run "rejects_two_containers_on_one_node" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-lab", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
      infra-edge-02 = { node = "pve-lab", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
    }
  }
  expect_failures = [var.containers]
}

run "rejects_the_cluster_address_and_foreign_names" {
  command = plan
  variables {
    service_address = "192.168.0.45"
    containers = {
      proxy = { node = "pve-lab", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
    }
  }
  expect_failures = [var.service_address, var.containers]
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "a_container_names_its_own_disk_datastore" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-lab", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
      infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "core-vms" }
    }
  }
  assert {
    condition = (
      module.edge["infra-edge-02"].container.disk[0].datastore_id == "core-vms" &&
      module.edge["infra-edge-01"].container.disk[0].datastore_id == "local-lvm"
    )
    error_message = "A container's own disk_datastore holds its root filesystem; the other keeps var.disk_datastore."
  }
}

run "rejects_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-lab", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "lab-vms" }
      infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "core-vms" }
    }
  }
  expect_failures = [var.containers]
}

# #1101: on pve-compute and pve-core a container names its node's guest pool (a wrong one replaces it), and pve-infra,
# which leaves the cluster (#1100), is no node any more.
run "rejects_a_node_without_its_guest_pool" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-compute", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
      infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "core-vms" }
    }
  }
  expect_failures = [var.containers]
}

run "rejects_pve_infra_and_a_node_local_template_source" {
  command = plan
  variables {
    media_datastore = "local"
    containers = {
      infra-edge-01 = { node = "pve-infra", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
      infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "core-vms" }
    }
  }
  expect_failures = [var.containers, var.media_datastore]
}

run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      module.edge["infra-edge-01"].container.tags == tolist(["terraform", "edge"]) &&
      module.edge["infra-edge-01"].container.description == "infra-edge-01: edge proxy for the names outside k3s (homelab-iac terraform/stacks/edge, ADR-020). Rebuildable from Git; holds no data." &&
      module.edge["infra-edge-01"].container.started && module.edge["infra-edge-01"].container.vm_id == 372 &&
      module.edge["infra-edge-01"].container.cpu[0].cores == 2 &&
      module.edge["infra-edge-01"].container.memory[0].dedicated == 512 && module.edge["infra-edge-01"].container.memory[0].swap == 256 &&
      module.edge["infra-edge-01"].container.disk[0].size == 4 &&
      module.edge["infra-edge-01"].container.network_interface[0].name == "eth0" &&
      module.edge["infra-edge-01"].container.initialization[0].hostname == "infra-edge-01" &&
      module.edge["infra-edge-01"].container.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      startswith(module.edge["infra-edge-01"].container.initialization[0].user_account[0].keys[0], "ssh-ed25519 ") &&
      module.edge["infra-edge-01"].container.operating_system[0].template_file_id == "media:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst" &&
      module.edge["infra-edge-01"].container.operating_system[0].type == "debian"
    )
    error_message = "The module call must render every argument the former inline edge container set (no plan change on the move)."
  }
}

# #1101 review: pve-management's guests are on mgmt-vms, which exists there only.
run "pve_management_needs_its_guest_pool" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-compute", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "lab-vms" }
      infra-edge-02 = { node = "pve-management", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
    }
  }
  expect_failures = [var.containers]
}

run "mgmt_vms_only_on_pve_management" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-lab", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "mgmt-vms" }
    }
  }
  expect_failures = [var.containers]
}

# #1101: only a declared container can be adopted. The import itself cannot run under `tofu test`
# (OpenTofu: "Importing is not supported in testing context"); its form is checked by validate, its result by the plan.
run "rejects_adopting_an_undeclared_container" {
  command = plan
  variables {
    adopt = ["infra-edge-09"]
  }
  expect_failures = [var.adopt]
}
