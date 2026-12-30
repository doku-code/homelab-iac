# The media services, one unprivileged container each (TASK-036, operator's choice of 2026-11-26: separate guests in
# the Proxmox tree instead of one Compose VM). Parked since 2026-12-30 (#1101): stopped, not started at boot, on
# pve-core's guest pool, after their node pve-infra was emptied (#1100); var.parked. What only root@pam may set (the
# mounts of the host's directories and the graphics device of Jellyfin) is added by scripts/pve-media-mounts.sh
# (`make media-mounts`), which is why those two blocks are ignored here; on pve-core neither exists.

# The template comes from the shared media storage (terraform/stacks/pve-media owns the file there). The root's former
# copy on pve-infra is only forgotten (#1101): the containers left that node, a copy keyed to their node would be
# replaced, and the automation's token may not delete files. The containers ignore their template once they exist.
# The six containers were moved by hand (2026-12-30): the provider looks for them on the node the state names. While
# that node answered it planned six creates, which `make media-plan` refuses (scripts/tofu-plan-policy.py
# --forbid-create); since pve-infra left the cluster the plan fails (HTTP 595). Their state is repaired by the drop and
# the adoption at the end of this file, a step of its own the operator approves (guides/proxmox-hosts.md).
removed {
  from = proxmox_download_file.template
  lifecycle {
    destroy = false
  }
}

# doku-tofu-modules since v1.3.0 (WP #354). lxc-container-host-mounts: like before, it ignores started, the template, and the
# mount points and devices `make media-mounts` adds on the host; no prevent_destroy, as before. Every input below
# renders what the former inline resource set, so the plan shows only the moves.
module "service" {
  source   = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/lxc-container-host-mounts?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
  for_each = var.containers

  profile = {
    node           = var.node
    vm_id          = each.value.vm_id
    name           = each.key
    disk_datastore = var.disk_datastore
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
  tags             = ["media"]
  description      = "${each.key}: media stack (homelab-iac terraform/stacks/media, TASK-036). Rebuildable from Git; its application data is on its own disk."
  # Parked: not started when created, not started with the node. The module ignores `started` once the container
  # exists (whether it runs is the operator's); `on_boot` is planned, so a parked container's live onboot 0 matches.
  started          = !var.parked
  on_boot          = !var.parked
  nesting          = true # systemd in an unprivileged Debian 13 container needs nesting.
  network_firewall = true
  os_type          = "debian"
}

# One block per service of terraform.tfvars (moved cannot iterate). A block whose address is not in the state is
# ignored. A service missing here leaves its old address an orphan: the plan deletes it and creates the module's
# address. The guard is the no-change proof before the merge (scripts/tofu-plan-policy.py --no-change), which refuses
# any create or delete.
moved {
  from = proxmox_virtual_environment_container.service["jellyfin"]
  to   = module.service["jellyfin"].proxmox_virtual_environment_container.this
}

moved {
  from = proxmox_virtual_environment_container.service["seerr"]
  to   = module.service["seerr"].proxmox_virtual_environment_container.this
}

moved {
  from = proxmox_virtual_environment_container.service["radarr"]
  to   = module.service["radarr"].proxmox_virtual_environment_container.this
}

moved {
  from = proxmox_virtual_environment_container.service["sonarr"]
  to   = module.service["sonarr"].proxmox_virtual_environment_container.this
}

moved {
  from = proxmox_virtual_environment_container.service["prowlarr"]
  to   = module.service["prowlarr"].proxmox_virtual_environment_container.this
}

# Adopting a container moved by hand (#1101; guides/proxmox-hosts.md, "A container moved by hand"): the provider looks
# for a container on the node its state names. Once `make media-state-drop MEDIA_DROP_NODE=<gone node>` has dropped
# the stale entries, `make media-plan MEDIA_ADOPT="<names>"` imports the containers at var.node. Empty otherwise.
import {
  for_each = var.adopt
  to       = module.service[each.key].proxmox_virtual_environment_container.this
  id       = "${var.node}/${var.containers[each.key].vm_id}"
}
