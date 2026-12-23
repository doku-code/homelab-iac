# OpenTofu root (ADR-003, work package #595): agent-compute-01, the headless orchestration VM on pve-compute, through
# the agent-compute-* Make targets. Local state on the operator workstation only (ADR-008), like validation-guest.
terraform {
  required_version = ">= 1.13.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.112.0" # the exact pin of the doku-tofu-modules release on main.tf's source line
    }
  }
}
