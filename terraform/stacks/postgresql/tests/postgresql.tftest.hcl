mock_provider "proxmox" {
  mock_resource "proxmox_download_file" {
    defaults = {
      id = "mock-images:import/debian.qcow2"
    }
  }
}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  nodes = {
    pg-01 = { node = "pve-core", vm_id = 361, ipv4 = "192.168.0.61/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40, failover_priority = 2 }
    pg-02 = { node = "pve-lab", vm_id = 362, ipv4 = "192.168.0.62/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40, failover_priority = 2 }
    pg-03 = { node = "pve-compute", vm_id = 363, ipv4 = "192.168.0.63/24", cores = 2, memory = 2048, os_disk_gb = 16, data_disk_gb = 40 }
  }
  image = {
    url    = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
    sha512 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  ssh_public_key = null
}

run "three_members_on_three_hosts" {
  command = plan
  assert {
    condition = (
      length(module.node) == 3 && length(proxmox_download_file.debian) == 3 &&
      module.node["pg-03"].vm.node_name == "pve-compute" &&
      module.node["pg-01"].vm.vm_id == 361 &&
      length(module.node["pg-01"].vm.disk) == 2 &&
      module.node["pg-01"].vm.disk[1].interface == "scsi1" &&
      module.node["pg-01"].vm.disk[1].size == 40 &&
      proxmox_download_file.debian["pve-lab"].file_name == "postgresql-debian-13-genericcloud-amd64-20261116-2664.qcow2"
    )
    error_message = "Three members, one per Proxmox host, each with a separate data disk and its own image copy."
  }
  assert {
    condition = (
      output.virtual_ip == "192.168.0.60" && output.addresses["pg-02"] == "192.168.0.62" &&
      output.ansible_inventory.all.children.postgresql.vars.patroni_virtual_ip == "192.168.0.60" &&
      output.ansible_inventory.all.children.postgresql.hosts["pg-03"].patroni_failover_priority == 1 &&
      output.ansible_inventory.all.children.postgresql.hosts["pg-01"].patroni_failover_priority == 2
    )
    error_message = "The inventory carries the virtual IP and each member's failover priority (default 1)."
  }
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_two_members_on_one_host" {
  command = plan
  variables {
    nodes = {
      pg-01 = { node = "pve-core", vm_id = 361, ipv4 = "192.168.0.61/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-02 = { node = "pve-core", vm_id = 362, ipv4 = "192.168.0.62/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-03 = { node = "pve-compute", vm_id = 363, ipv4 = "192.168.0.63/24", cores = 2, memory = 2048, os_disk_gb = 16, data_disk_gb = 40 }
    }
  }
  expect_failures = [var.nodes]
}

run "rejects_foreign_ranges_and_the_virtual_ip" {
  command = plan
  variables {
    nodes = {
      pg-01 = { node = "pve-core", vm_id = 361, ipv4 = "192.168.0.60/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-02 = { node = "pve-lab", vm_id = 310, ipv4 = "192.168.0.40/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-03 = { node = "pve-management", vm_id = 363, ipv4 = "192.168.0.63/24", cores = 2, memory = 2048, os_disk_gb = 16, data_disk_gb = 400 }
    }
  }
  expect_failures = [var.nodes]
}

run "a_member_names_its_own_disk_datastore" {
  command = plan
  variables {
    nodes = {
      pg-01 = { node = "pve-core", vm_id = 361, ipv4 = "192.168.0.61/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40, disk_datastore = "core-vms" }
      pg-02 = { node = "pve-lab", vm_id = 362, ipv4 = "192.168.0.62/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-03 = { node = "pve-compute", vm_id = 363, ipv4 = "192.168.0.63/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40, disk_datastore = "lab-vms" }
    }
  }
  assert {
    condition = (
      alltrue([for d in module.node["pg-03"].vm.disk : d.datastore_id == "lab-vms"]) &&
      module.node["pg-03"].vm.initialization[0].datastore_id == "lab-vms" &&
      alltrue([for d in module.node["pg-01"].vm.disk : d.datastore_id == "core-vms"]) &&
      module.node["pg-01"].vm.initialization[0].datastore_id == "core-vms" &&
      alltrue([for d in module.node["pg-02"].vm.disk : d.datastore_id == "local-lvm"]) &&
      module.node["pg-02"].vm.initialization[0].datastore_id == "local-lvm"
    )
    error_message = "A member's own disk_datastore holds both disks and the cloud-init drive; the others keep var.disk_datastore."
  }
}

run "rejects_lab_vms_outside_pve_compute" {
  command = plan
  variables {
    nodes = {
      pg-01 = { node = "pve-core", vm_id = 361, ipv4 = "192.168.0.61/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40, disk_datastore = "lab-vms" }
      pg-02 = { node = "pve-lab", vm_id = 362, ipv4 = "192.168.0.62/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-03 = { node = "pve-compute", vm_id = 363, ipv4 = "192.168.0.63/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
    }
  }
  expect_failures = [var.nodes]
}

run "rejects_core_vms_outside_pve_core" {
  command = plan
  variables {
    nodes = {
      pg-01 = { node = "pve-core", vm_id = 361, ipv4 = "192.168.0.61/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-02 = { node = "pve-lab", vm_id = 362, ipv4 = "192.168.0.62/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40 }
      pg-03 = { node = "pve-compute", vm_id = 363, ipv4 = "192.168.0.63/24", cores = 2, memory = 4096, os_disk_gb = 16, data_disk_gb = 40, disk_datastore = "core-vms" }
    }
  }
  expect_failures = [var.nodes]
}

# WP #353: the module renders what the former inline resource set, so the move plans no change of the members.
run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      toset(module.node["pg-01"].vm.tags) == toset(["postgresql", "terraform"]) &&
      module.node["pg-01"].vm.description == "PostgreSQL/Patroni member (homelab-iac terraform/stacks/postgresql, M007). Holds data: never recreate." &&
      module.node["pg-01"].vm.agent[0].timeout == "2m" &&
      length(module.node["pg-01"].vm.disk) == 2 && module.node["pg-01"].vm.disk[0].discard == "on" && module.node["pg-01"].vm.disk[0].ssd && module.node["pg-01"].vm.disk[0].iothread &&
      module.node["pg-01"].vm.disk[1].interface == "scsi1" && module.node["pg-01"].vm.disk[1].file_format == "raw" && module.node["pg-01"].vm.disk[1].discard == "on" &&
      module.node["pg-01"].vm.disk[1].ssd && module.node["pg-01"].vm.disk[1].iothread && module.node["pg-01"].vm.disk[1].datastore_id == module.node["pg-01"].vm.disk[0].datastore_id
    )
    error_message = "The module call must render every argument the former inline PostgreSQL VM set (no plan change on the move)."
  }
}
