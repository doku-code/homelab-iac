# Shared PostgreSQL platform (M007, ADR-015): three Patroni VMs outside the k3s cluster, one per Proxmox
# host, each with its own data disk. Every application database lives here. The VMs hold data:
# prevent_destroy; a broken replica is re-initialised by Patroni, not recreated.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  proxmox_nodes = toset([for n in values(var.nodes) : n.node])
}

resource "proxmox_download_file" "debian" {
  for_each     = local.proxmox_nodes
  node_name    = each.key
  datastore_id = var.image_datastore
  content_type = "import"
  url          = var.image.url
  # Own copy: the same image on these hosts belongs to other roots; two states must not own one file.
  file_name          = "postgresql-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules (WP #353; the release is the comment on the source line). headless-vm: the module keeps prevent_destroy (the members hold data; a broken
# replica is re-initialised by Patroni, not recreated). Every input below renders what the former inline resource set,
# per member (CPU type, NIC queues and firewall, datastore of both disks), so the plan shows only the moves.
module "node" {
  source   = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
  for_each = var.nodes

  profile = {
    node           = each.value.node
    vm_id          = each.value.vm_id
    name           = each.key
    disk_datastore = coalesce(each.value.disk_datastore, var.disk_datastore)
    bridge         = var.bridge
    ipv4           = each.value.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = each.value.cores
    memory         = each.value.memory
    disk_gb        = each.value.os_disk_gb # OS disk from the cloud image (etcd lives here)
  }
  image_id         = proxmox_download_file.debian[each.value.node].id
  ssh_public_key   = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  username         = var.admin_username
  tags             = ["postgresql"]
  description      = "PostgreSQL/Patroni member (homelab-iac terraform/stacks/postgresql, M007). Holds data: never recreate."
  started          = true
  on_boot          = true
  agent_timeout    = "2m"
  cpu_type         = each.value.cpu_type
  disk_discard     = "on"
  disk_ssd         = true
  disk_iothread    = true
  network_firewall = each.value.nic_firewall
  network_queues   = each.value.nic_queues
  # PostgreSQL data disk (thin, raw, on the member's datastore): grows by raising data_disk_gb; Ansible grows the
  # filesystem.
  data_disks = [{
    interface = "scsi1"
    size      = each.value.data_disk_gb
    discard   = "on"
    ssd       = true
    iothread  = true
  }]
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

# One block per member of terraform.tfvars (moved cannot iterate). A block whose address is not in the state is
# ignored. A member missing here leaves its old address an orphan: the plan deletes it and creates the module's address,
# and prevent_destroy is never consulted (it guards only the new address). The only guard is the no-change proof before
# the merge (scripts/tofu-plan-policy.py --no-change), which refuses any create or delete.
moved {
  from = proxmox_virtual_environment_vm.node["pg-01"]
  to   = module.node["pg-01"].proxmox_virtual_environment_vm.this
}

moved {
  from = proxmox_virtual_environment_vm.node["pg-02"]
  to   = module.node["pg-02"].proxmox_virtual_environment_vm.this
}

moved {
  from = proxmox_virtual_environment_vm.node["pg-03"]
  to   = module.node["pg-03"].proxmox_virtual_environment_vm.this
}
