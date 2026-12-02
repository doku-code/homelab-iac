# infra-observability-01 (ADR-020, TASK-046): the VM of metrics, logs, alerts and dashboards (VictoriaMetrics,
# vmalert, Alertmanager, Loki, Grafana under Docker Compose, ansible/roles/observability), outside k3s so that
# they answer while the cluster is repaired. Its disk holds the measurements and the logs, which are runtime
# data; Grafana's state is on the shared PostgreSQL (ADR-015), dashboards and alert rules are in Git.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# This root's own copy of the cloud image: two roots never own the same file on a node.
resource "proxmox_download_file" "debian" {
  node_name          = var.vm.node
  datastore_id       = var.image_datastore
  content_type       = "import"
  url                = var.image.url
  file_name          = "observability-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

resource "proxmox_virtual_environment_vm" "observability" {
  node_name           = var.vm.node
  vm_id               = var.vm.vm_id
  name                = var.vm.name
  description         = "Metrics, logs, alerts and dashboards (homelab-iac terraform/stacks/observability, ADR-020). Rebuildable from Git; the history of measurements and logs is on its disk."
  tags                = ["terraform", "observability"]
  started             = true
  on_boot             = true
  reboot_after_update = false
  machine             = "q35"
  scsi_hardware       = "virtio-scsi-single"
  boot_order          = ["scsi0"]

  agent {
    enabled = true
    timeout = "2m"
  }
  # A baseline every node of the cluster offers: the VM can move to any of them.
  cpu {
    cores = var.vm.cores
    type  = "x86-64-v2-AES"
  }
  memory {
    dedicated = var.vm.memory
  }
  disk {
    datastore_id = var.disk_datastore
    interface    = "scsi0"
    import_from  = proxmox_download_file.debian.id
    size         = var.vm.os_disk_gb
    discard      = "on"
    ssd          = true
    iothread     = true
  }
  # No Proxmox firewall bridge in the path (performance audit of 2026-12-01): the VM's nftables rules are the firewall.
  network_device {
    bridge   = var.bridge
    model    = "virtio"
    firewall = false
  }
  initialization {
    datastore_id = var.disk_datastore
    ip_config {
      ipv4 {
        address = var.vm.ipv4
        gateway = var.gateway
      }
    }
    dns {
      servers = var.dns_servers
    }
    user_account {
      username = var.admin_username
      keys     = [trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))]
    }
  }
  operating_system {
    type = "l26"
  }
  lifecycle {
    # The image is only read at creation.
    ignore_changes = [started, disk[0].import_from]
  }
}
