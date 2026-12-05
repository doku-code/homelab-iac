# OpenTofu root (ADR-003): run it with `tofu`, through the pve-media-storage-* Make targets.
# Local state on the operator workstation only (ADR-008), like the other roots.
terraform {
  required_version = ">= 1.13.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.112.0"
    }
  }
}
