# The edge proxy pair (ADR-020, TASK-042): two unprivileged containers on two Proxmox nodes, each running the
# same reverse proxy for the names whose backend is outside k3s. keepalived (Ansible, role edge_proxy) moves
# one shared address between them. Nothing is stored on them: routes come from Git, the certificate is
# obtained again by a rebuilt container.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  nodes = toset([for c in values(var.containers) : c.node])
}

# One copy of the template per node, under this root's own name: the media root holds the plain file name on
# pve-infra, and two roots never own the same object.
resource "proxmox_download_file" "template" {
  for_each = local.nodes

  node_name          = each.key
  datastore_id       = var.image_datastore
  content_type       = "vztmpl"
  url                = var.template.url
  file_name          = "edge-${basename(var.template.url)}"
  checksum           = var.template.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

resource "proxmox_virtual_environment_container" "edge" {
  for_each = var.containers

  node_name     = each.value.node
  vm_id         = each.value.vm_id
  description   = "${each.key}: edge proxy for the names outside k3s (homelab-iac terraform/stacks/edge, ADR-020). Rebuildable from Git; holds no data."
  tags          = ["terraform", "edge"]
  unprivileged  = true
  started       = true
  start_on_boot = true

  # systemd in an unprivileged Debian 13 container needs nesting.
  features {
    nesting = true
  }
  cpu {
    cores = each.value.cores
  }
  memory {
    dedicated = each.value.memory
    swap      = each.value.swap
  }
  disk {
    datastore_id = coalesce(each.value.disk_datastore, var.disk_datastore)
    size         = each.value.disk_gb
  }
  # No Proxmox firewall bridge in the path (performance audit of 2026-12-01): the container's own nftables
  # rules are the firewall, and the shared address must be free to move between the two containers.
  network_interface {
    name     = "eth0"
    bridge   = var.bridge
    firewall = false
  }
  initialization {
    hostname = each.key
    dns {
      servers = var.dns_servers
    }
    ip_config {
      ipv4 {
        address = each.value.ipv4
        gateway = var.gateway
      }
    }
    user_account {
      keys = [trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))]
    }
  }
  operating_system {
    template_file_id = proxmox_download_file.template[each.value.node].id
    type             = "debian"
  }
  lifecycle {
    # The template is only read at creation.
    ignore_changes = [started, operating_system[0].template_file_id]
  }
}
