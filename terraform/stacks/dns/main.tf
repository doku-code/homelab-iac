# DNS VM (TASK-022): AdGuard Home for the LAN, rebuilt from code. Outside k3s on purpose: the k3s nodes resolve
# through it (image pulls), so it must start without the cluster, and it needs port 53 on a fixed address.
# The VM is rebuildable (its configuration is in Git, its query log is not kept): no prevent_destroy.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# One or two VMs: the primary, and a standby on another host that takes the LAN's DNS address over when the
# primary or its host is away (keepalived, role adguard_home).
locals {
  instances = merge({ (var.profile.name) = var.profile }, var.standby == null ? {} : { (var.standby.name) = var.standby })
}

moved {
  from = proxmox_download_file.debian
  to   = proxmox_download_file.debian["pve-core"]
}

moved {
  from = proxmox_virtual_environment_vm.dns
  to   = proxmox_virtual_environment_vm.dns["dns-01"]
}

resource "proxmox_download_file" "debian" {
  for_each     = toset([for instance in values(local.instances) : instance.node])
  node_name    = each.value
  datastore_id = var.image_datastore
  content_type = "import"
  url          = var.image.url
  # Own copy: a file on a node has one owner (the postgresql root has its copy on the same node).
  file_name          = "dns-${basename(var.image.url)}"
  checksum           = var.image.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

resource "proxmox_virtual_environment_vm" "dns" {
  for_each            = local.instances
  node_name           = each.value.node
  vm_id               = each.value.vm_id
  name                = each.key
  description         = "AdGuard Home, LAN DNS (homelab-iac terraform/stacks/dns, TASK-022). Rebuildable from Git."
  tags                = ["terraform", "dns"]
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
  cpu {
    cores = each.value.cores
    type  = "x86-64-v2-AES"
  }
  memory {
    dedicated = each.value.memory
  }
  # OS disk from the cloud image.
  disk {
    datastore_id = coalesce(each.value.disk_datastore, var.disk_datastore)
    interface    = "scsi0"
    import_from  = proxmox_download_file.debian[each.value.node].id
    size         = each.value.os_disk_gb
    discard      = "on"
    ssd          = true
    iothread     = true
  }
  network_device {
    bridge   = var.bridge
    model    = "virtio"
    firewall = true
  }
  initialization {
    datastore_id = coalesce(each.value.disk_datastore, var.disk_datastore)
    ip_config {
      ipv4 {
        address = each.value.ipv4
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
    # The image is only read when the VM is created. A VM moved to another node (live migration) must not be
    # touched because its image copy now comes from that node.
    ignore_changes = [started, disk[0].import_from]
  }
}
