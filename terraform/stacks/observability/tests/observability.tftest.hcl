mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  vm               = { node = "pve-management", vm_id = 355, name = "infra-observability-01", ipv4 = "192.168.0.55/24", cores = 2, memory = 6144, os_disk_gb = 48 }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_vm_for_observability" {
  command = plan
  assert {
    condition = (
      module.observability.vm.name == "infra-observability-01" &&
      module.observability.vm.vm_id == 355 &&
      module.observability.vm.node_name == "pve-management" &&
      module.observability.vm.disk[0].datastore_id == "mgmt-vms" &&
      module.observability.vm.on_boot &&
      !module.observability.vm.network_device[0].firewall &&
      module.observability.vm.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.55/24" &&
      module.observability.vm.disk[0].import_from == "media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.ansible_inventory.all.children.observability.hosts["infra-observability-01"].ansible_host == "192.168.0.55" &&
      output.ansible_inventory.all.children.observability.hosts["infra-observability-01"].ansible_user == "debian"
    )
    error_message = "infra-observability-01 is VM 355 at .55 on pve-management (mgmt-vms), started at boot, without the Proxmox firewall bridge, its image from the shared media storage."
  }
}

# #1100: pve-infra leaves the cluster; a node-local storage is never the image's source.
run "rejects_pve_infra_and_a_node_local_image_source" {
  command = plan
  variables {
    vm              = { node = "pve-infra", vm_id = 355, name = "infra-observability-01", ipv4 = "192.168.0.55/24", cores = 2, memory = 6144, os_disk_gb = 48 }
    media_datastore = "local"
  }
  expect_failures = [var.vm, var.media_datastore]
}

run "rejects_another_address_or_a_small_vm" {
  command = plan
  variables {
    vm = { node = "pve-lab", vm_id = 356, name = "grafana", ipv4 = "192.168.0.45/24", cores = 1, memory = 1024, os_disk_gb = 8 }
  }
  expect_failures = [var.vm]
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

# WP #353: the module renders what the former inline resource set, so the move plans no change of the guest.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      toset(module.observability.vm.tags) == toset(["observability", "terraform"]) &&
      module.observability.vm.description == "Metrics, logs, alerts and dashboards (homelab-iac terraform/stacks/observability, ADR-020). Rebuildable from Git; the history of measurements and logs is on its disk." &&
      module.observability.vm.started && module.observability.vm.on_boot &&
      module.observability.vm.agent[0].timeout == "2m" &&
      module.observability.vm.cpu[0].type == "x86-64-v2-AES" &&
      length(module.observability.vm.disk) == 1 && module.observability.vm.disk[0].discard == "on" && module.observability.vm.disk[0].ssd && module.observability.vm.disk[0].iothread &&
      !module.observability.vm.network_device[0].firewall && module.observability.vm.network_device[0].queues == 0
    )
    error_message = "The module call must render every argument the former inline VM set (no plan change on the move)."
  }
}

# #1101 review: without a disk_datastore line the disk stays on the node's guest pool; a value off that pool, which
# would plan a move of the disk, is refused.
run "disk_on_the_guest_pool_of_its_node" {
  command = plan
  variables {
    vm = { node = "pve-core", vm_id = 355, name = "infra-observability-01", ipv4 = "192.168.0.55/24", cores = 2, memory = 6144, os_disk_gb = 48 }
  }
  assert {
    condition     = module.observability.vm.disk[0].datastore_id == "core-vms"
    error_message = "On pve-core the disk is on core-vms without a disk_datastore line."
  }
}

run "the_named_pool_is_accepted" {
  command = plan
  variables {
    disk_datastore = "mgmt-vms"
  }
  assert {
    condition     = module.observability.vm.disk[0].datastore_id == "mgmt-vms"
    error_message = "mgmt-vms on pve-management is accepted."
  }
}

run "rejects_a_pool_off_the_node" {
  command = plan
  variables {
    disk_datastore = "local-lvm"
  }
  expect_failures = [var.disk_datastore]
}
