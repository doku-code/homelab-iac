# The media services, one unprivileged container each on pve-infra (TASK-036, operator's choice of 2026-11-26:
# separate guests in the Proxmox tree instead of one Compose VM). What only root@pam may set (the mounts of the
# host's directories and the graphics device of Jellyfin) is added by scripts/pve-media-mounts.sh
# (`make media-mounts`), which is why those two blocks are ignored here.
resource "proxmox_download_file" "template" {
  node_name          = var.node
  datastore_id       = var.image_datastore
  content_type       = "vztmpl"
  url                = var.template.url
  checksum           = var.template.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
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
  template_file_id = proxmox_download_file.template.id
  ssh_public_key   = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  tags             = ["media"]
  description      = "${each.key}: media stack (homelab-iac terraform/stacks/media, TASK-036). Rebuildable from Git; its application data is on its own disk."
  started          = true
  on_boot          = true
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
