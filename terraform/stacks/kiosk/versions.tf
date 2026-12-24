# OpenTofu root (ADR-003, #465): the rack display's kiosk VM on pve-lab, through the kiosk-* Make targets. Local state
# on the operator workstation only (ADR-008), like validation-guest.
terraform {
  required_version = ">= 1.13.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.112.0" # the exact pin of the doku-tofu-modules release on main.tf's source line
    }
  }
}
