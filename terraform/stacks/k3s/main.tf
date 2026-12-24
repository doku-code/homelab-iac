# k3s cluster VMs (ADR-011, M004). One VM per k3s node from var.nodes; adding a server is a tfvars entry.
# Unlike the headless-vm module, these VMs are cattle: no prevent_destroy, so a node can be rebuilt from
# IaC (`-replace`). Cluster data never lives on these disks (ADR-012); etcd is rebuilt or rejoined.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  proxmox_nodes = toset([for n in values(var.nodes) : n.node])
}

# Dated Debian 13 generic cloud image on every Proxmox node that hosts a k3s VM, verified by SHA512.
resource "proxmox_download_file" "debian" {
  for_each     = local.proxmox_nodes
  node_name    = each.key
  datastore_id = var.image_datastore
  content_type = "import"
  url          = var.image.url
  # A file on a node has one owner. pve-lab keeps the bare name this root created first (renaming it would
  # touch the disk source of the running first server); elsewhere the bare name belongs to another root
  # (deploy-runner on pve-core), so this root's copy is prefixed like the storage and postgresql ones.
  file_name          = each.key == "pve-lab" ? basename(var.image.url) : "k3s-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

# doku-tofu-modules (WP #353; the release is the comment on the source line). headless-vm-disposable: like before, no prevent_destroy (the nodes are cattle,
# rebuilt with `make k3s-cluster-plan K3S_CLUSTER_REPLACE=<name>`). Every input below renders what the former inline
# resource set, per node (CPU type, NIC queues and firewall, datastore), so the plan shows only the moves.
module "node" {
  source   = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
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
    disk_gb        = each.value.disk_gb
  }
  image_id       = proxmox_download_file.debian[each.value.node].id
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  username       = var.admin_username
  tags           = ["k3s", "k3s-${each.value.role}"]
  description    = "k3s ${each.value.role} (homelab-iac terraform/stacks/k3s, M004). Rebuildable: no data on this disk."
  started        = true
  on_boot        = true
  # The Debian generic cloud image has no guest agent until Ansible installs it: wait briefly, not 15 min.
  agent_timeout    = "2m"
  cpu_type         = each.value.cpu_type
  disk_discard     = "on"
  disk_ssd         = true
  disk_iothread    = true
  network_firewall = each.value.nic_firewall
  network_queues   = each.value.nic_queues
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

# One block per node of terraform.tfvars (moved cannot iterate). A block whose address is not in the state is
# ignored. A node missing here leaves its old address an orphan: the plan deletes it and creates the module's address.
# The guard is the no-change proof before the merge (scripts/tofu-plan-policy.py --no-change), which refuses any create
# or delete.
moved {
  from = proxmox_virtual_environment_vm.node["k3s-server-01"]
  to   = module.node["k3s-server-01"].proxmox_virtual_environment_vm.this
}

moved {
  from = proxmox_virtual_environment_vm.node["k3s-server-02"]
  to   = module.node["k3s-server-02"].proxmox_virtual_environment_vm.this
}

moved {
  from = proxmox_virtual_environment_vm.node["k3s-server-03"]
  to   = module.node["k3s-server-03"].proxmox_virtual_environment_vm.this
}
