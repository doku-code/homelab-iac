mock_provider "proxmox" {}

override_resource {
  target = proxmox_download_file.template
  values = {
    id = "local:vztmpl/edge-debian-13-standard_13.6-1_amd64.tar.zst"
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  containers = {
    infra-edge-01 = { node = "pve-infra", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
    infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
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
      length(proxmox_virtual_environment_container.edge) == 2 &&
      length(proxmox_download_file.template) == 2 &&
      alltrue([for c in proxmox_virtual_environment_container.edge : c.unprivileged && c.start_on_boot && c.features[0].nesting && !c.network_interface[0].firewall]) &&
      proxmox_virtual_environment_container.edge["infra-edge-01"].node_name == "pve-infra" &&
      proxmox_virtual_environment_container.edge["infra-edge-02"].node_name == "pve-core" &&
      proxmox_virtual_environment_container.edge["infra-edge-02"].initialization[0].ip_config[0].ipv4[0].address == "192.168.0.73/24" &&
      proxmox_download_file.template["pve-core"].file_name == "edge-debian-13-standard_13.6-1_amd64.tar.zst"
    )
    error_message = "Two unprivileged containers on two nodes, without the Proxmox firewall bridge, each from this root's own copy of the template."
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
      infra-edge-01 = { node = "pve-infra", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
      infra-edge-02 = { node = "pve-infra", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
    }
  }
  expect_failures = [var.containers]
}

run "rejects_the_cluster_address_and_foreign_names" {
  command = plan
  variables {
    service_address = "192.168.0.45"
    containers = {
      proxy = { node = "pve-infra", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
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
      infra-edge-01 = { node = "pve-infra", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
      infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "core-vms" }
    }
  }
  assert {
    condition = (
      proxmox_virtual_environment_container.edge["infra-edge-02"].disk[0].datastore_id == "core-vms" &&
      proxmox_virtual_environment_container.edge["infra-edge-01"].disk[0].datastore_id == "local-lvm"
    )
    error_message = "A container's own disk_datastore holds its root filesystem; the other keeps var.disk_datastore."
  }
}

run "rejects_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    containers = {
      infra-edge-01 = { node = "pve-infra", vm_id = 372, ipv4 = "192.168.0.72/24", cores = 2, memory = 512, swap = 256, disk_gb = 4, disk_datastore = "lab-vms" }
      infra-edge-02 = { node = "pve-core", vm_id = 373, ipv4 = "192.168.0.73/24", cores = 2, memory = 512, swap = 256, disk_gb = 4 }
    }
  }
  expect_failures = [var.containers]
}
