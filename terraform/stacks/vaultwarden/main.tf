# mgmt-vault-01 (ADR-020, TASK-044): the password manager's container, Vaultwarden outside k3s. The vault is
# in the shared PostgreSQL (ADR-015); the container's disk holds only the signing key of the sessions and the
# attachments.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

# This root's own copy of the template: two roots never own the same file on a node.
resource "proxmox_download_file" "template" {
  node_name          = var.container.node
  datastore_id       = var.image_datastore
  content_type       = "vztmpl"
  url                = var.template.url
  file_name          = "vault-${basename(var.template.url)}"
  checksum           = var.template.sha512
  checksum_algorithm = "sha512"
  overwrite          = false
}

resource "proxmox_virtual_environment_container" "vault" {
  node_name     = var.container.node
  vm_id         = var.container.vm_id
  description   = "${var.container.name}: Vaultwarden, the password manager (homelab-iac terraform/stacks/vaultwarden, ADR-020). The vault is in the shared PostgreSQL; signing key and attachments on its disk."
  tags          = ["terraform", "vault"]
  unprivileged  = true
  started       = true
  start_on_boot = true

  # systemd and a container runtime in an unprivileged Debian 13 container need nesting.
  features {
    nesting = true
  }
  cpu {
    cores = var.container.cores
  }
  memory {
    dedicated = var.container.memory
    swap      = var.container.swap
  }
  disk {
    datastore_id = var.disk_datastore
    size         = var.container.disk_gb
  }
  # No Proxmox firewall bridge in the path (performance audit of 2026-12-01): the container's nftables rules are the firewall.
  network_interface {
    name     = "eth0"
    bridge   = var.bridge
    firewall = false
  }
  initialization {
    hostname = var.container.name
    dns {
      servers = var.dns_servers
    }
    ip_config {
      ipv4 {
        address = var.container.ipv4
        gateway = var.gateway
      }
    }
    user_account {
      keys = [trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))]
    }
  }
  operating_system {
    template_file_id = proxmox_download_file.template.id
    type             = "debian"
  }
  lifecycle {
    # The template is only read at creation.
    ignore_changes = [started, operating_system[0].template_file_id]
  }
}
