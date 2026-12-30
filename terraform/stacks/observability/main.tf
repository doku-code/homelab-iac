# infra-observability-01 (ADR-020, TASK-046): the VM of metrics, logs, alerts and dashboards (VictoriaMetrics,
# vmalert, Alertmanager, Loki, Grafana under Docker Compose, ansible/roles/observability), outside k3s so that
# they answer while the cluster is repaired. Its disk holds the measurements and the logs, which are runtime
# data; Grafana's state is on the shared PostgreSQL (ADR-015), dashboards and alert rules are in Git.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# The cloud image comes from the shared media storage (terraform/stacks/pve-media owns the file there). This root's
# former copy on the VM's first node is only forgotten (#1101): the VM moved to another node, a copy keyed to the VM's
# node would be replaced, and the automation's token may not delete files (Datastore.Allocate is not in its role, on
# purpose). The disk ignores the image once the VM exists, so the switch plans no change of the guest; the file stays
# on its node without an owner (`make media-audit`, guides/proxmox-installation-media.md).
removed {
  from = proxmox_download_file.debian
  lifecycle {
    destroy = false
  }
}

# doku-tofu-modules since v1.3.0 (WP #353). headless-vm: the VM holds the measurement and log history, so it gains the
# module's prevent_destroy with this move (the lead's review of WP #353). Every input below renders what the former
# inline resource set (the NIC firewall stays off), so the plan shows only the move.
module "observability" {
  source = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0

  profile = {
    node           = var.vm.node
    vm_id          = var.vm.vm_id
    name           = var.vm.name
    disk_datastore = coalesce(var.disk_datastore, lookup({ pve-management = "mgmt-vms", pve-core = "core-vms", pve-compute = "lab-vms" }, var.vm.node, "local-lvm"))
    bridge         = var.bridge
    ipv4           = var.vm.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = var.vm.cores
    memory         = var.vm.memory
    disk_gb        = var.vm.os_disk_gb
  }
  image_id         = "${var.media_datastore}:import/${basename(var.image.url)}"
  ssh_public_key   = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
  username         = var.admin_username
  tags             = ["observability"]
  description      = "Metrics, logs, alerts and dashboards (homelab-iac terraform/stacks/observability, ADR-020). Rebuildable from Git; the history of measurements and logs is on its disk."
  started          = true
  on_boot          = true
  agent_timeout    = "2m"
  disk_discard     = "on"
  disk_ssd         = true
  disk_iothread    = true
  network_firewall = false # no Proxmox firewall bridge in the path: nftables on the VM is the firewall
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}

moved {
  from = proxmox_virtual_environment_vm.observability
  to   = module.observability.proxmox_virtual_environment_vm.this
}
