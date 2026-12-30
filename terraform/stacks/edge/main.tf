# The edge proxy pair (ADR-020, TASK-042): two unprivileged containers on two Proxmox nodes, each running the
# same reverse proxy for the names whose backend is outside k3s. keepalived (Ansible, role edge_proxy) moves
# one shared address between them. Nothing is stored on them: routes come from Git, the certificate is
# obtained again by a rebuilt container.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# The template comes from the shared media storage (terraform/stacks/pve-media owns the file there). The root's former
# copies, one per node, are only forgotten (#1101): infra-edge-01 moved to another node, a copy keyed to a container's
# node would be replaced, and the automation's token may not delete files (Datastore.Allocate is not in its role, on
# purpose). The containers ignore their template once they exist, so the switch itself changes no container; the
# files stay on their nodes without an owner (`make media-audit`, guides/proxmox-installation-media.md).
# A container moved by hand (infra-edge-01, 2026-12-30): the provider looks for it on the node the state names. While
# that node answered, it found none and planned a create, which `make edge-plan` refuses (scripts/tofu-plan-policy.py
# --forbid-create); since pve-infra left the cluster the plan fails (HTTP 595). Its state is repaired by the drop and
# the adoption below, a step of its own the operator approves (guides/proxmox-hosts.md).
removed {
  from = proxmox_download_file.template
  lifecycle {
    destroy = false
  }
}

# doku-tofu-modules since v1.3.0 (WP #354). lxc-container, the strict variant: like before, it ignores only started and the
# template, so a plan still shows a mount point or device added on the host; no prevent_destroy, as before (the
# containers hold no data). Every input below renders what the former inline resource set, so the plan shows only the
# moves.
module "edge" {
  source   = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/lxc-container?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
  for_each = var.containers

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
    swap           = each.value.swap
    disk_gb        = each.value.disk_gb
  }
  template_file_id = "${var.media_datastore}:vztmpl/${basename(var.template.url)}"
  ssh_public_key   = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  tags             = ["edge"]
  description      = "${each.key}: edge proxy for the names outside k3s (homelab-iac terraform/stacks/edge, ADR-020). Rebuildable from Git; holds no data."
  started          = true
  on_boot          = true
  nesting          = true # systemd in an unprivileged Debian 13 container needs nesting.
  # No Proxmox firewall bridge in the path (performance audit of 2026-12-01): the container's own nftables rules are
  # the firewall, and the shared address must be free to move between the two containers.
  network_firewall = false
  os_type          = "debian"
}

# One block per container of terraform.tfvars (moved cannot iterate). A block whose address is not in the state is
# ignored. A container missing here leaves its old address an orphan: the plan deletes it and creates the module's
# address. The guard is the no-change proof before the merge (scripts/tofu-plan-policy.py --no-change), which refuses
# any create or delete.
moved {
  from = proxmox_virtual_environment_container.edge["infra-edge-01"]
  to   = module.edge["infra-edge-01"].proxmox_virtual_environment_container.this
}

moved {
  from = proxmox_virtual_environment_container.edge["infra-edge-02"]
  to   = module.edge["infra-edge-02"].proxmox_virtual_environment_container.this
}

# Adopting a container moved by hand (#1101; guides/proxmox-hosts.md, "A container moved by hand"): the provider looks
# for a container on the node its state names. Once `make edge-state-drop EDGE_DROP_NODE=<gone node>` has dropped the
# stale entries, `make edge-plan EDGE_ADOPT=<name>` imports the running container at its node. Empty otherwise: the
# block is then no import at all, and once a container is in the state OpenTofu ignores its import.
import {
  for_each = var.adopt
  to       = module.edge[each.key].proxmox_virtual_environment_container.this
  id       = "${var.containers[each.key].node}/${var.containers[each.key].vm_id}"
}
